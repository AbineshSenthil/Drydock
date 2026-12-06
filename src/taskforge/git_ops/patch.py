"""LF-normalized unified diff extraction, verification, and AST hunk mapping."""

from __future__ import annotations

import ast
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from .worktree import GitError, run_git

_HUNK_HEADER_RE = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")


@dataclass(frozen=True)
class ChangedHunk:
    file_path: str
    start_line: int
    end_line: int
    added_lines: tuple[int, ...]


def normalize_lf_bytes(data: bytes) -> bytes:
    return data.replace(b"\r\n", b"\n").replace(b"\r", b"\n")


def write_lf_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    path.write_bytes(normalized.encode("utf-8"))


def assert_lf_only(path: Path) -> bool:
    """Return True iff the file contains zero CR (``\\r``) bytes."""
    return b"\r" not in path.read_bytes()


def extract_unified_diff(
    worktree: Path,
    base_commit: str,
    allowed_prefixes: tuple[str, ...] = ("src/click/",),
) -> str:
    """Extract a clean LF-only unified diff relative to ``base_commit``.

    Stages untracked files inside ``allowed_prefixes`` via ``git add -N`` (intent-to-add)
    so newly created modules are captured in ``git diff`` cleanly.
    """
    status = run_git(worktree, "status", "--porcelain").stdout.splitlines()
    for line in status:
        if not line.strip():
            continue
        rel = line[3:].strip().strip('"').replace("\\", "/")
        if not any(rel.startswith(prefix) for prefix in allowed_prefixes):
            raise GitError(
                f"Disallowed file modification outside {allowed_prefixes}: {rel!r}"
            )
        if line.startswith("??"):
            run_git(worktree, "add", "-N", rel)

    diff = run_git(worktree, "diff", "--no-color", "--binary", base_commit, "--", *allowed_prefixes)
    patch_text = diff.stdout.replace("\r\n", "\n")
    if patch_text and not patch_text.endswith("\n"):
        patch_text += "\n"
    return patch_text


def check_patch_applies(
    worktree: Path,
    patch_text: str,
    strict_whitespace: bool = False,
) -> tuple[bool, str]:
    """Verify via ``git apply --check`` that ``patch_text`` applies cleanly to ``worktree``."""
    ws_flag = "--whitespace=error-all" if strict_whitespace else "--whitespace=nowarn"
    payload = normalize_lf_bytes(patch_text.encode("utf-8"))
    proc = subprocess.run(
        ["git", "-C", str(worktree), "apply", "--check", ws_flag, "-"],
        input=payload,
        capture_output=True,
        check=False,
    )
    return proc.returncode == 0, proc.stderr.decode("utf-8", errors="replace").strip()


def apply_patch(worktree: Path, patch_text: str) -> None:
    payload = normalize_lf_bytes(patch_text.encode("utf-8"))
    proc = subprocess.run(
        ["git", "-C", str(worktree), "apply", "--whitespace=nowarn", "-"],
        input=payload,
        capture_output=True,
        check=False,
    )
    if proc.returncode != 0:
        raise GitError(
            f"git apply failed: {proc.stderr.decode('utf-8', errors='replace').strip()}"
        )


def extract_changed_hunks(patch_text: str) -> list[ChangedHunk]:
    """Parse a unified diff into per-hunk added/modified new-file line numbers."""
    hunks: list[ChangedHunk] = []
    current_file: str | None = None
    in_hunk = False
    new_line = 0
    hunk_start = 0
    added: list[int] = []

    def _flush() -> None:
        nonlocal added
        if current_file and added:
            hunks.append(
                ChangedHunk(
                    file_path=current_file,
                    start_line=hunk_start,
                    end_line=max(added),
                    added_lines=tuple(sorted(set(added))),
                )
            )
        added = []

    for raw_line in patch_text.splitlines():
        if raw_line.startswith("+++ "):
            _flush()
            in_hunk = False
            target = raw_line[4:].strip()
            if target == "/dev/null":
                current_file = None
            elif target.startswith("b/"):
                current_file = target[2:]
            else:
                current_file = target
        elif raw_line.startswith("@@ "):
            _flush()
            match = _HUNK_HEADER_RE.match(raw_line)
            if match and current_file:
                new_line = int(match.group(1))
                hunk_start = new_line
                in_hunk = True
            else:
                in_hunk = False
        elif in_hunk and current_file:
            if raw_line.startswith("+") and not raw_line.startswith("+++"):
                added.append(new_line)
                new_line += 1
            elif raw_line.startswith("-") and not raw_line.startswith("---"):
                continue
            elif raw_line.startswith("\\"):
                continue
            else:
                new_line += 1

    _flush()
    return hunks


def extract_changed_symbols(worktree: Path, patch_text: str) -> list[str]:
    """Map unified diff hunks in Python files to exact enclosing AST qualified symbol names."""
    hunks = extract_changed_hunks(patch_text)
    by_file: dict[str, set[int]] = {}
    for hunk in hunks:
        if hunk.file_path.endswith(".py"):
            by_file.setdefault(hunk.file_path, set()).update(hunk.added_lines)

    touched: set[str] = set()
    for rel_path, lines in sorted(by_file.items()):
        full = worktree / rel_path
        if not full.exists():
            continue
        try:
            tree = ast.parse(full.read_text(encoding="utf-8"))
        except SyntaxError:
            touched.add(f"{rel_path}::<syntax_error>")
            continue

        file_hit = False
        for node in tree.body:
            if isinstance(node, ast.ClassDef):
                c_start = node.lineno
                c_end = node.end_lineno or node.lineno
                if any(c_start <= ln <= c_end for ln in lines):
                    method_hit = False
                    for child in node.body:
                        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                            m_start = child.lineno
                            m_end = child.end_lineno or child.lineno
                            if any(m_start <= ln <= m_end for ln in lines):
                                touched.add(f"{rel_path}::{node.name}.{child.name}")
                                method_hit = True
                                file_hit = True
                    if not method_hit:
                        touched.add(f"{rel_path}::{node.name}")
                        file_hit = True
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                f_start = node.lineno
                f_end = node.end_lineno or node.lineno
                if any(f_start <= ln <= f_end for ln in lines):
                    touched.add(f"{rel_path}::{node.name}")
                    file_hit = True

        if not file_hit:
            touched.add(f"{rel_path}::<module>")

    return sorted(touched)
