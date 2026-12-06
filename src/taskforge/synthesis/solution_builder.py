"""Reference solution synthesizer producing LF-normalized, source-only unified diffs."""

from __future__ import annotations

import ast
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from pydantic import BaseModel, Field

from ..config import FactoryConfig
from ..git_ops.patch import (
    apply_patch,
    extract_changed_symbols,
    extract_unified_diff,
    write_lf_text,
)
from ..git_ops.worktree import GitError, LFWorktree
from ..llm.client import LLMGateway
from ..llm.prompts import build_alt_solution_prompts, build_solution_prompts
from ..models.knowledge import RepoKnowledgeGraph
from ..models.task_spec import TaskSpec


class FileSearchReplace(BaseModel):
    file_path: str
    search: str
    replace: str


class NewFileSpec(BaseModel):
    file_path: str
    content: str


class SolutionEditPlan(BaseModel):
    rationale: str = ""
    edits: list[FileSearchReplace] = Field(default_factory=list)
    new_files: list[NewFileSpec] = Field(default_factory=list)


@dataclass(frozen=True)
class SynthesizedSolution:
    patch_text: str
    changed_files: list[str]
    changed_symbols: list[str]
    rationale: str


def _collect_source_excerpts(
    worktree: Path, target_files: list[str], max_chars_per_file: int = 180000
) -> dict[str, str]:
    excerpts: dict[str, str] = {}
    for rel in target_files:
        full = worktree / rel
        if full.exists() and full.is_file():
            content = full.read_text(encoding="utf-8")
            if len(content) > max_chars_per_file:
                head = content[: max_chars_per_file // 2]
                tail = content[-(max_chars_per_file // 2) :]
                excerpts[rel] = head + "\n# ... [middle truncated for context budget] ...\n" + tail
            else:
                excerpts[rel] = content
    return excerpts


def _fuzzy_line_replace(original: str, search: str, replace: str) -> str | None:
    """Fallback matcher tolerating trailing whitespace or JSON-dropped trailing backslash differences."""
    orig_lines = original.splitlines(keepends=True)
    search_lines = [ln.rstrip() for ln in search.splitlines()]
    while search_lines and not search_lines[0].strip():
        search_lines.pop(0)
    while search_lines and not search_lines[-1].strip():
        search_lines.pop()
    if not search_lines:
        return None
    n = len(search_lines)
    orig_rstripped = [ln.rstrip() for ln in orig_lines]
    for i in range(len(orig_lines) - n + 1):
        if orig_rstripped[i : i + n] == search_lines:
            rep_text = replace if replace.endswith("\n") else replace + "\n"
            return "".join(orig_lines[:i]) + rep_text + "".join(orig_lines[i + n :])
    # Second pass: tolerate missing trailing line-continuation backslash (e.g. `"""\` vs `"""`)
    search_noback = [ln.rstrip("\\") for ln in search_lines]
    orig_noback = [ln.rstrip("\\") for ln in orig_rstripped]
    for i in range(len(orig_lines) - n + 1):
        if orig_noback[i : i + n] == search_noback:
            rep_text = replace if replace.endswith("\n") else replace + "\n"
            return "".join(orig_lines[:i]) + rep_text + "".join(orig_lines[i + n :])
    return None


def _defined_symbols(tree: ast.Module) -> set[str]:
    """Collect all top-level functions, classes, and class methods defined in a Python module."""
    syms: set[str] = set()
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            syms.add(node.name)
        elif isinstance(node, ast.ClassDef):
            syms.add(node.name)
            for child in node.body:
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    syms.add(f"{node.name}.{child.name}")
    return syms


def apply_edit_plan_to_worktree(
    worktree: Path,
    plan: SolutionEditPlan,
    allowed_prefixes: tuple[str, ...] = ("src/click/",),
) -> list[str]:
    """Apply structured edits strictly within `allowed_prefixes` on a clean LF worktree."""
    changed: list[str] = []

    for edit in plan.edits:
        rel = edit.file_path.replace("\\", "/").lstrip("/")
        if not any(rel.startswith(p) for p in allowed_prefixes):
            raise GitError(f"Solution edit attempted outside allowed prefixes {allowed_prefixes}: {rel!r}")
        full = worktree / rel
        if not full.exists():
            raise GitError(f"Target file for search/replace does not exist: {rel!r}")
        original = full.read_text(encoding="utf-8").replace("\r\n", "\n")
        search_norm = edit.search.replace("\r\n", "\n")
        replace_norm = edit.replace.replace("\r\n", "\n")
        if search_norm in original:
            updated = original.replace(search_norm, replace_norm, 1)
        else:
            fuzzy = _fuzzy_line_replace(original, search_norm, replace_norm)
            if fuzzy is None:
                raise GitError(f"Search block not found in {rel!r} (first 80 chars: {search_norm[:80]!r})")
            updated = fuzzy
        if rel.endswith(".py"):
            try:
                old_tree = ast.parse(original, filename=rel)
                new_tree = ast.parse(updated, filename=rel)
            except SyntaxError as exc:
                raise GitError(
                    f"Edit to {rel!r} produced a Python SyntaxError at line {exc.lineno}: {exc.msg}. "
                    "Do NOT truncate existing docstrings or class bodies in your search/replace block!"
                ) from exc
            deleted_syms = sorted(_defined_symbols(old_tree) - _defined_symbols(new_tree))
            if deleted_syms:
                raise GitError(
                    f"Edit to {rel!r} accidentally DELETED existing Click symbol(s): {deleted_syms}. "
                    "NEVER delete or overwrite existing classes, methods, or functions!"
                )
        write_lf_text(full, updated)
        if rel not in changed:
            changed.append(rel)

    for nf in plan.new_files:
        rel = nf.file_path.replace("\\", "/").lstrip("/")
        if not any(rel.startswith(p) for p in allowed_prefixes):
            raise GitError(f"New file attempted outside allowed prefixes {allowed_prefixes}: {rel!r}")
        write_lf_text(worktree / rel, nf.content)
        if rel not in changed:
            changed.append(rel)

    return changed


def synthesize_solution(
    *,
    task_spec: TaskSpec,
    instruction_md: str,
    knowledge_graph: RepoKnowledgeGraph,
    repo_path: Path,
    base_commit: str,
    gateway: LLMGateway,
    config: FactoryConfig,
    allowed_prefixes: tuple[str, ...] = ("src/click/",),
    repair_feedback: str | None = None,
    base_patch: str | None = None,
) -> SynthesizedSolution:
    """Synthesize (or incrementally repair) a reference oracle patch inside an isolated LFWorktree."""
    with LFWorktree(repo_path, base_commit) as wt:
        prior_files: list[str] = []
        if base_patch and base_patch.strip():
            apply_patch(wt, base_patch)
            from ..git_ops.patch import extract_changed_hunks

            prior_files = sorted({h.file_path for h in extract_changed_hunks(base_patch)})

        files_to_read = list(
            dict.fromkeys([*(task_spec.target_files or []), *prior_files, "src/click/__init__.py"])
        )
        excerpts = _collect_source_excerpts(wt, files_to_read)
        effective_feedback = repair_feedback
        if base_patch and repair_feedback:
            effective_feedback = (
                "IMPORTANT: The source files shown above ALREADY contain your previous implementation patch. "
                "Output ONLY the minimal surgical `edits` needed on top of the current code to fix these failures:\n"
                + repair_feedback
            )
        system, user = build_solution_prompts(
            task_spec=task_spec,
            instruction_md=instruction_md,
            knowledge_graph=knowledge_graph,
            source_excerpts=excerpts,
            repair_feedback=effective_feedback,
        )
        plan = gateway.complete_structured(
            schema=SolutionEditPlan,
            system=system,
            user=user,
            stage="solution_synth" if not repair_feedback else "solution_repair",
            task_slug=task_spec.slug,
            model=config.llm.repair_model if repair_feedback else config.llm.solution_model,
            use_cache=(repair_feedback is None),
        )
        newly_changed = apply_edit_plan_to_worktree(wt, plan, allowed_prefixes=allowed_prefixes)
        changed_files = sorted(set(prior_files) | set(newly_changed))
        # Auto-fix imports (I001, F401), typing modernization (UP), and whitespace (W291-W293)
        py_changed = [f for f in changed_files if f.endswith(".py") and (wt / f).exists()]
        ruff_bin = Path(sys.executable).parent / ("ruff.exe" if sys.platform == "win32" else "ruff")
        ruff_exe = str(ruff_bin) if ruff_bin.exists() else shutil.which("ruff")
        if ruff_exe and py_changed:
            subprocess.run(
                [ruff_exe, "check", "--fix", "--select", "I,UP,W291,W292,W293,F401", *py_changed],
                cwd=str(wt),
                capture_output=True,
                check=False,
            )
        # Strip trailing line whitespace even inside multiline string templates (eliminates ruff W291/W293)
        for rel_py in py_changed:
            fp = wt / rel_py
            raw_py = fp.read_text(encoding="utf-8")
            cleaned_py = "\n".join(ln.rstrip(" \t") for ln in raw_py.splitlines()) + "\n"
            if cleaned_py != raw_py:
                write_lf_text(fp, cleaned_py)
        patch_text = extract_unified_diff(wt, base_commit, allowed_prefixes=allowed_prefixes)
        if not patch_text.strip():
            raise GitError("Synthesized solution produced an empty git diff.")
        changed_symbols = extract_changed_symbols(wt, patch_text)

    return SynthesizedSolution(
        patch_text=patch_text,
        changed_files=changed_files,
        changed_symbols=changed_symbols,
        rationale=plan.rationale,
    )


def _extract_patch_ast_features(worktree: Path, patch_text: str) -> set[str]:
    """Build a structural AST fingerprint set over the diff-modified lines/functions of a patch."""
    from ..git_ops.patch import extract_changed_hunks

    hunks = extract_changed_hunks(patch_text)
    lines_by_file: dict[str, set[int]] = {}
    for h in hunks:
        if h.file_path.endswith(".py"):
            lines_by_file.setdefault(h.file_path, set()).update(h.added_lines)

    features: set[str] = set()
    for rel, target_lines in sorted(lines_by_file.items()):
        fp = worktree / rel
        if not fp.exists():
            continue
        try:
            tree = ast.parse(fp.read_text(encoding="utf-8"), filename=rel)
        except SyntaxError:
            continue
        parent_map: dict[ast.AST, ast.AST] = {}
        for parent in ast.walk(tree):
            for child in ast.iter_child_nodes(parent):
                parent_map[child] = parent
        for node in ast.walk(tree):
            lineno = getattr(node, "lineno", None)
            if not isinstance(lineno, int) or lineno not in target_lines:
                continue
            scope_parts: list[str] = []
            cur: ast.AST | None = node
            while cur is not None:
                if isinstance(cur, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    scope_parts.append(cur.name)
                cur = parent_map.get(cur)
            scope = ".".join(reversed(scope_parts)) or "<module>"
            tag = type(node).__name__
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                features.add(f"{rel}:{scope}:DEF:{node.name}")
            elif isinstance(node, ast.Call):
                cname = (
                    node.func.id
                    if isinstance(node.func, ast.Name)
                    else (node.func.attr if isinstance(node.func, ast.Attribute) else "call")
                )
                features.add(f"{rel}:{scope}:CALL:{cname}")
            elif isinstance(node, (ast.If, ast.For, ast.While, ast.Try, ast.With, ast.ListComp, ast.DictComp, ast.Return, ast.Raise)):
                features.add(f"{rel}:{scope}:STMT:{tag}")
    return features


def compute_patch_ast_divergence(
    *,
    repo_path: Path,
    base_commit: str,
    patch1: str,
    patch2: str,
) -> tuple[float, list[str], list[str]]:
    """Compute Jaccard AST structural divergence between two patches (`0.0` identical .. `1.0` completely distinct)."""
    with LFWorktree(repo_path, base_commit) as wt1:
        apply_patch(wt1, patch1)
        feats1 = _extract_patch_ast_features(wt1, patch1)
        syms1 = extract_changed_symbols(wt1, patch1)

    with LFWorktree(repo_path, base_commit) as wt2:
        apply_patch(wt2, patch2)
        feats2 = _extract_patch_ast_features(wt2, patch2)
        syms2 = extract_changed_symbols(wt2, patch2)

    union = feats1 | feats2
    if not union:
        return 0.0, syms1, syms2
    inter = feats1 & feats2
    div = round(1.0 - (len(inter) / len(union)), 4)
    return div, syms1, syms2


def synthesize_alt_solution(
    *,
    task_slug: str,
    instruction_md: str,
    target_files: list[str],
    knowledge_graph: RepoKnowledgeGraph,
    repo_path: Path,
    base_commit: str,
    gateway: LLMGateway,
    model_name: str,
    allowed_prefixes: tuple[str, ...] = ("src/click/",),
    primary_style_hint: str = "",
    repair_feedback: str | None = None,
    base_patch: str | None = None,
) -> SynthesizedSolution:
    """Synthesize a structurally distinct Dual-Oracle (`solution_alt.patch`) blind to `solution.patch`."""
    with LFWorktree(repo_path, base_commit) as wt:
        prior_files: list[str] = []
        if base_patch and base_patch.strip():
            apply_patch(wt, base_patch)
            from ..git_ops.patch import extract_changed_hunks

            prior_files = sorted({h.file_path for h in extract_changed_hunks(base_patch)})

        files_to_read = list(
            dict.fromkeys([*target_files, *prior_files, "src/click/__init__.py"])
        )
        excerpts = _collect_source_excerpts(wt, files_to_read)
        effective_feedback = repair_feedback
        if base_patch and repair_feedback:
            effective_feedback = (
                "IMPORTANT: The source files shown above ALREADY contain your previous alternative patch. "
                "Output ONLY the minimal surgical `edits` needed on top of the current code to fix these failures:\n"
                + repair_feedback
            )
        system, user = build_alt_solution_prompts(
            instruction_md=instruction_md,
            knowledge_graph=knowledge_graph,
            source_excerpts=excerpts,
            primary_style_hint=primary_style_hint,
            repair_feedback=effective_feedback,
        )
        plan = gateway.complete_structured(
            schema=SolutionEditPlan,
            system=system,
            user=user,
            stage="alt_solution_synth" if not repair_feedback else "alt_solution_repair",
            task_slug=task_slug,
            model=model_name,
            use_cache=(repair_feedback is None),
        )
        newly_changed = apply_edit_plan_to_worktree(wt, plan, allowed_prefixes=allowed_prefixes)
        changed_files = sorted(set(prior_files) | set(newly_changed))
        py_changed = [f for f in changed_files if f.endswith(".py") and (wt / f).exists()]
        ruff_bin = Path(sys.executable).parent / ("ruff.exe" if sys.platform == "win32" else "ruff")
        ruff_exe = str(ruff_bin) if ruff_bin.exists() else shutil.which("ruff")
        if ruff_exe and py_changed:
            subprocess.run(
                [ruff_exe, "check", "--fix", "--select", "I,UP,W291,W292,W293,F401", *py_changed],
                cwd=str(wt),
                capture_output=True,
                check=False,
            )
        # Strip trailing line whitespace even inside multiline string templates (eliminates ruff W291/W293)
        for rel_py in py_changed:
            fp = wt / rel_py
            raw_py = fp.read_text(encoding="utf-8")
            cleaned_py = "\n".join(ln.rstrip(" \t") for ln in raw_py.splitlines()) + "\n"
            if cleaned_py != raw_py:
                write_lf_text(fp, cleaned_py)
        patch_text = extract_unified_diff(wt, base_commit, allowed_prefixes=allowed_prefixes)
        if not patch_text.strip():
            raise GitError("Synthesized alternative solution produced an empty git diff.")
        changed_symbols = extract_changed_symbols(wt, patch_text)

    return SynthesizedSolution(
        patch_text=patch_text,
        changed_files=changed_files,
        changed_symbols=changed_symbols,
        rationale=plan.rationale,
    )
