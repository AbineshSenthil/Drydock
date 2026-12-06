"""Cross-Model Per-REQ-XX Semantic Wrong-Twin Validator (TaskForge v2 Pillar 3).

For every requirement ID (`REQ-01..REQ-NN`) in a certified task package, synthesizes a minimal
targeted fault patch violating ONLY that requirement on top of `solution.patch`, runs P2P + F2P
in an isolated LF worktree, and proves diagonal requirement-to-test isolation.
"""

from __future__ import annotations

import ast
import json
import re
import time
from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel, Field

from ..git_ops.patch import apply_patch, extract_changed_hunks, write_lf_text
from ..git_ops.worktree import LFWorktree
from ..llm.client import LLMGateway
from ..models.validation import SemanticWrongTwinCell, SemanticWrongTwinReport
from ..synthesis.solution_builder import (
    FileSearchReplace,
    SolutionEditPlan,
    apply_edit_plan_to_worktree,
)
from .p2p_baseline import capture_pytest_nodeids_local
from .sabotage_probes import _load_task_grade_module

_REQ_RE = re.compile(r"\bREQ-\d{2}\b")


class WrongTwinMutationSpec(BaseModel):
    req_id: str
    fault_summary: str
    edits: list[FileSearchReplace] = Field(default_factory=list)


class WrongTwinBatchPlan(BaseModel):
    twins: list[WrongTwinMutationSpec] = Field(default_factory=list)


def extract_req_test_mapping(feature_test_path: Path) -> dict[str, list[str]]:
    """Parse `tests/test_feature_*.py` docstrings to map each `REQ-XX` -> list of pytest nodeids."""
    src = feature_test_path.read_text(encoding="utf-8")
    tree = ast.parse(src, filename=feature_test_path.name)
    mapping: dict[str, list[str]] = {}
    prefix = f"tests/{feature_test_path.name}"

    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test_"):
            doc = ast.get_docstring(node) or ""
            reqs = sorted(set(_REQ_RE.findall(doc)))
            nodeid = f"{prefix}::{node.name}"
            for r in reqs:
                mapping.setdefault(r, []).append(nodeid)
        elif isinstance(node, ast.ClassDef) and node.name.startswith("Test"):
            class_doc = ast.get_docstring(node) or ""
            class_reqs = set(_REQ_RE.findall(class_doc))
            for child in node.body:
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) and child.name.startswith("test_"):
                    doc = ast.get_docstring(child) or ""
                    reqs = sorted(class_reqs | set(_REQ_RE.findall(doc)))
                    nodeid = f"{prefix}::{node.name}::{child.name}"
                    for r in reqs:
                        mapping.setdefault(r, []).append(nodeid)
    return dict(sorted(mapping.items()))


def _build_wrong_twin_prompts(
    *,
    instruction_md: str,
    solution_patch: str,
    req_ids: list[str],
    patched_excerpts: dict[str, str],
) -> tuple[str, str]:
    system = (
        "You are a Verification Red-Team Engineer constructing per-requirement Semantic Wrong Twins.\n"
        "Given `instruction.md` and the patched source files (`solution.patch` already applied), design "
        "EXACTLY ONE minimal, syntactically valid Python fault edit per requirement ID (`REQ-01..REQ-NN`) "
        "that surgically BREAKS ONLY that single requirement while preserving valid Python syntax and "
        "leaving existing unmodified Click behavior (P2P regression tests) intact.\n\n"
        "RULES:\n"
        "1. Every `edit.file_path` must be under `src/click/`.\n"
        "2. Keep each `search` block 3-10 verbatim lines from the patched source files shown below, "
        "including enough enclosing class/def context so the search block is 100% UNIQUE in the file "
        "(never matching an earlier sibling class like BashComplete when targeting NushellComplete!).\n"
        "3. Do NOT delete any existing class/method/function definition or introduce SyntaxError/ImportError.\n"
        "4. Each twin MUST sabotage a concrete observable runtime behavior of its target `REQ-XX` "
        "(e.g. flip a guard, omit an option/validation check, return wrong value/format, skip an error raise, "
        "invert precedence). NEVER emit a behavioral no-op such as `if ...: pass`!\n"
        "5. Output a JSON object matching `WrongTwinBatchPlan` with one entry for every requested `req_id`."
    )
    excerpts_text = "\n\n".join(
        f"=== PATCHED FILE: {rel} ===\n```python\n{src}\n```"
        for rel, src in patched_excerpts.items()
    )
    user = (
        f"TARGET REQUIREMENT IDS: {req_ids}\n\n"
        f"SPECIFICATION (`instruction.md`):\n{instruction_md}\n\n"
        f"ORACLE PATCH (`solution.patch`):\n```diff\n{solution_patch[:24000]}\n```\n\n"
        f"PATCHED SOURCE FILES:\n{excerpts_text}\n\n"
        f"Return `WrongTwinBatchPlan` containing one minimal fault per REQ ID in {req_ids}."
    )
    return system, user


def _build_single_wrong_twin_prompt(
    *,
    req_id: str,
    instruction_md: str,
    solution_patch: str,
    patched_excerpts: dict[str, str],
    prior_error: str,
) -> tuple[str, str]:
    system = (
        "You are a Verification Red-Team Engineer fixing a single per-requirement Semantic Wrong Twin.\n"
        "Produce ONE minimal, syntactically valid edit under `src/click/` on top of the patched source "
        "that cleanly violates ONLY the specified `req_id` without causing SyntaxError or breaking Click imports."
    )
    excerpts_text = "\n\n".join(
        f"=== PATCHED FILE: {rel} ===\n```python\n{src}\n```"
        for rel, src in patched_excerpts.items()
    )
    user = (
        f"TARGET REQ ID: {req_id}\n"
        f"PRIOR ATTEMPT ERROR: {prior_error}\n\n"
        f"SPECIFICATION:\n{instruction_md}\n\n"
        f"ORACLE PATCH:\n```diff\n{solution_patch[:16000]}\n```\n\n"
        f"PATCHED SOURCE FILES:\n{excerpts_text}\n\n"
        "Return a single `WrongTwinMutationSpec` JSON object."
    )
    return system, user


def run_semantic_wrong_twins(
    *,
    task_dir: Path,
    repo_path: Path,
    base_commit: str,
    gateway: LLMGateway,
    judge_model: str,
    p2p_sample_limit: int = 8,
) -> SemanticWrongTwinReport:
    """Synthesize and execute per-`REQ-XX` Semantic Wrong Twins against a certified Harbor task package."""
    slug = task_dir.name
    instruction_md = (task_dir / "instruction.md").read_text(encoding="utf-8")
    solution_patch = (task_dir / "solution" / "solution.patch").read_text(encoding="utf-8")
    feature_test = sorted((task_dir / "tests").glob("test_feature_*.py"))[0]
    feature_test_code = feature_test.read_text(encoding="utf-8")
    f2p_expected = [
        str(x)
        for x in json.loads((task_dir / "tests" / "fail_to_pass.json").read_text(encoding="utf-8"))
    ]
    p2p_all = [
        str(x)
        for x in json.loads((task_dir / "tests" / "pass_to_pass.json").read_text(encoding="utf-8"))
    ]
    p2p_subset = [nid for nid in p2p_all if "test_imports.py" in nid] + p2p_all[:p2p_sample_limit]
    p2p_subset = list(dict.fromkeys(p2p_subset))
    p2p_targets = sorted({nid.split("::")[0] for nid in p2p_subset}) or ["tests/test_imports.py"]

    req_map = extract_req_test_mapping(feature_test)
    req_ids = sorted(req_map.keys())
    if not req_ids:
        return SemanticWrongTwinReport(
            task_slug=slug,
            generated_at_utc=datetime.now(UTC).isoformat(),
            judge_model=judge_model,
            passed=False,
        )

    hunks = extract_changed_hunks(solution_patch)
    modified_files = sorted({h.file_path for h in hunks if h.file_path.endswith(".py")})

    # Collect patched source excerpts once
    patched_excerpts: dict[str, str] = {}
    with LFWorktree(repo_path, base_commit) as wt:
        apply_patch(wt, solution_patch)
        for rel in modified_files:
            fp = wt / rel
            if fp.exists():
                patched_excerpts[rel] = fp.read_text(encoding="utf-8")[:180000]

    sys_p, usr_p = _build_wrong_twin_prompts(
        instruction_md=instruction_md,
        solution_patch=solution_patch,
        req_ids=req_ids,
        patched_excerpts=patched_excerpts,
    )
    batch = gateway.complete_structured(
        schema=WrongTwinBatchPlan,
        system=sys_p,
        user=usr_p,
        stage="wrong_twins_batch",
        task_slug=slug,
        model=judge_model,
        use_cache=True,
    )
    spec_by_req: dict[str, WrongTwinMutationSpec] = {
        t.req_id.strip().upper(): t for t in batch.twins
    }

    grade = _load_task_grade_module(task_dir)
    cells: list[SemanticWrongTwinCell] = []

    def _evaluate_spec(
        spec: WrongTwinMutationSpec,
        cur_req_id: str,
        cur_target_tests: set[str],
        started_at: float,
    ) -> tuple[SemanticWrongTwinCell | None, str]:
        if not spec.edits:
            return None, "Empty edits list"
        try:
            with LFWorktree(repo_path, base_commit) as wt:
                apply_patch(wt, solution_patch)
                for ed in spec.edits:
                    fp = wt / ed.file_path
                    if fp.is_file() and ed.search:
                        content_now = fp.read_text(encoding="utf-8")
                        occ = content_now.count(ed.search)
                        if occ > 1:
                            return (
                                None,
                                f"Ambiguous search block in {ed.file_path} matched {occ} occurrences; "
                                "include enclosing class/method lines to target the exact symbol uniquely.",
                            )
                apply_edit_plan_to_worktree(
                    wt,
                    SolutionEditPlan(rationale=spec.fault_summary, edits=spec.edits),
                    allowed_prefixes=("src/click/",),
                )
                p2p_rc, p2p_out, p2p_err = capture_pytest_nodeids_local(wt, targets=p2p_targets)
                write_lf_text(wt / "tests" / feature_test.name, feature_test_code)
                f2p_rc, f2p_out, f2p_err = capture_pytest_nodeids_local(
                    wt, targets=[f"tests/{feature_test.name}"]
                )
                reward, _ = grade.compute_reward(
                    p2p_expected=p2p_subset,
                    f2p_expected=f2p_expected,
                    p2p_report={"outcomes": p2p_out, "collection_errors": p2p_err},
                    f2p_report={"outcomes": f2p_out, "collection_errors": f2p_err},
                    p2p_rc=p2p_rc,
                    f2p_rc=f2p_rc,
                )
            p2p_failed = sum(1 for nid in p2p_subset if p2p_out.get(nid) != "passed")
            failed_f2p = [nid for nid in f2p_expected if f2p_out.get(nid) != "passed"]
            target_failed = [nid for nid in failed_f2p if nid in cur_target_tests]
            unrelated_failed = [nid for nid in failed_f2p if nid not in cur_target_tests]
            eff_reward = float(reward) if reward is not None else 0.0
            cell = SemanticWrongTwinCell(
                req_id=cur_req_id,
                fault_summary=spec.fault_summary[:200],
                target_tests_total=len(cur_target_tests),
                target_tests_failed=len(target_failed),
                unrelated_f2p_failed=len(unrelated_failed),
                p2p_failed=p2p_failed,
                reward=round(eff_reward, 4),
                diagonal_isolated=(
                    len(target_failed) >= 1 and p2p_failed == 0 and eff_reward < 1.0
                ),
                killing_tests=failed_f2p[:10],
                duration_sec=round(time.perf_counter() - started_at, 3),
            )
            return cell, ""
        except Exception as exc:
            return None, str(exc)[:300]

    for req_id in req_ids:
        t0 = time.perf_counter()
        target_tests = set(req_map[req_id])
        twin_spec = spec_by_req.get(req_id)

        cell: SemanticWrongTwinCell | None = None
        err = "Missing from batch plan"
        if twin_spec is not None:
            cell, err = _evaluate_spec(twin_spec, req_id, target_tests, t0)

        # Single retry if search block missed or twin survived cleanly
        if cell is None or cell.target_tests_failed == 0:
            retry_reason = err if cell is None else (
                f"Twin survived target tests for {req_id} (reward={cell.reward}, failed={cell.killing_tests}). "
                "Inject a clearer behavioral violation of this requirement."
            )
            try:
                s1, u1 = _build_single_wrong_twin_prompt(
                    req_id=req_id,
                    instruction_md=instruction_md,
                    solution_patch=solution_patch,
                    patched_excerpts=patched_excerpts,
                    prior_error=retry_reason,
                )
                retry_spec = gateway.complete_structured(
                    schema=WrongTwinMutationSpec,
                    system=s1,
                    user=u1,
                    stage=f"wrong_twin_retry_{req_id}",
                    task_slug=slug,
                    model=judge_model,
                    use_cache=False,
                )
                retry_cell, _ = _evaluate_spec(retry_spec, req_id, target_tests, t0)
                if retry_cell is not None and (
                    cell is None or retry_cell.target_tests_failed > cell.target_tests_failed
                ):
                    cell = retry_cell
            except Exception:
                pass

        if cell is None:
            cell = SemanticWrongTwinCell(
                req_id=req_id,
                fault_summary=f"Failed to synthesize wrong twin: {err[:120]}",
                target_tests_total=len(target_tests),
                duration_sec=round(time.perf_counter() - t0, 3),
            )
        cells.append(cell)

    enforced_cnt = sum(1 for c in cells if c.reward < 1.0 and not c.fault_summary.startswith("Failed to synthesize"))
    isolated_cnt = sum(1 for c in cells if c.diagonal_isolated)
    req_cnt = len(cells)
    rate = round(enforced_cnt / req_cnt, 4) if req_cnt else 0.0
    return SemanticWrongTwinReport(
        task_slug=slug,
        generated_at_utc=datetime.now(UTC).isoformat(),
        judge_model=judge_model,
        cells=cells,
        req_count=req_cnt,
        enforced_count=enforced_cnt,
        isolated_count=isolated_cnt,
        enforcement_rate=rate,
        passed=(req_cnt > 0 and rate >= 0.75),
    )
