"""Diff-scoped 8-operator Python AST mutation engine with equivalent-mutant pruning & parallel execution."""

from __future__ import annotations

import ast
import copy
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import time
import typing as t
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path

from ..git_ops.patch import extract_changed_hunks, write_lf_text
from ..llm.client import LLMGateway
from ..models.validation import (
    EquivalentMutantClassification,
    MutantOperator,
    MutantResult,
    MutationReport,
)
from .docker_pool import ContainerPool

_COMP_FLIPS: dict[type[ast.cmpop], type[ast.cmpop]] = {
    ast.Eq: ast.NotEq,
    ast.NotEq: ast.Eq,
    ast.Lt: ast.LtE,
    ast.LtE: ast.Lt,
    ast.Gt: ast.GtE,
    ast.GtE: ast.Gt,
    ast.Is: ast.IsNot,
    ast.IsNot: ast.Is,
    ast.In: ast.NotIn,
    ast.NotIn: ast.In,
}

_SKIP_METHOD_NAMES = {"__repr__", "__str__"}


@dataclass(frozen=True)
class MutantCandidate:
    mutant_id: str
    operator: MutantOperator
    file_path: str
    line_number: int
    original_snippet: str
    mutated_snippet: str
    mutated_source: str


def _collect_skip_lines(tree: ast.Module) -> set[int]:
    """Heuristics 1-5: collect lines belonging to TYPE_CHECKING, __repr__/__str__, docstrings,
    NotImplementedError raises, or pure annotation-only statements to avoid equivalent mutants.
    """
    skip: set[int] = set()

    def _mark_span(node: ast.AST) -> None:
        start = getattr(node, "lineno", None)
        end = getattr(node, "end_lineno", start)
        if isinstance(start, int) and isinstance(end, int):
            skip.update(range(start, end + 1))

    for node in ast.walk(tree):
        if isinstance(node, ast.If) and "TYPE_CHECKING" in ast.unparse(node.test):
            _mark_span(node)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if node.name in _SKIP_METHOD_NAMES:
                _mark_span(node)
            # Mark docstring span
            if (
                node.body
                and isinstance(node.body[0], ast.Expr)
                and isinstance(node.body[0].value, ast.Constant)
                and isinstance(node.body[0].value.value, str)
            ):
                _mark_span(node.body[0])
        elif isinstance(node, ast.ClassDef):
            if (
                node.body
                and isinstance(node.body[0], ast.Expr)
                and isinstance(node.body[0].value, ast.Constant)
                and isinstance(node.body[0].value.value, str)
            ):
                _mark_span(node.body[0])
        elif isinstance(node, ast.Raise) and node.exc is not None:
            exc_src = ast.unparse(node.exc)
            if "NotImplementedError" in exc_src or "assert_never" in exc_src:
                _mark_span(node)

    # Module docstring
    if (
        tree.body
        and isinstance(tree.body[0], ast.Expr)
        and isinstance(tree.body[0].value, ast.Constant)
        and isinstance(tree.body[0].value.value, str)
    ):
        _mark_span(tree.body[0])

    return skip


def _is_inside_annotation(parent_map: dict[ast.AST, ast.AST], node: ast.AST) -> bool:
    cur: ast.AST | None = node
    while cur is not None:
        parent = parent_map.get(cur)
        if parent is None:
            return False
        if isinstance(parent, ast.arg) and parent.annotation is cur:
            return True
        if isinstance(parent, (ast.FunctionDef, ast.AsyncFunctionDef)) and parent.returns is cur:
            return True
        if isinstance(parent, ast.AnnAssign) and parent.annotation is cur:
            return True
        cur = parent
    return False


def _replace_node_at_path(root: ast.AST, path: list[tuple[str, int | None]], replacement: ast.AST) -> ast.AST:
    cloned = copy.deepcopy(root)
    cur: object = cloned
    for attr, idx in path[:-1]:
        val = getattr(cur, attr)
        cur = val[idx] if idx is not None else val
    last_attr, last_idx = path[-1]
    if last_idx is not None:
        getattr(cur, last_attr)[last_idx] = replacement
    else:
        setattr(cur, last_attr, replacement)
    ast.fix_missing_locations(cloned)
    return cloned


def _walk_with_paths(
    node: ast.AST,
    path: list[tuple[str, int | None]],
    out: list[tuple[ast.AST, list[tuple[str, int | None]]]],
) -> None:
    out.append((node, path))
    for field_name, value in ast.iter_fields(node):
        if isinstance(value, ast.AST):
            _walk_with_paths(value, [*path, (field_name, None)], out)
        elif isinstance(value, list):
            for idx, item in enumerate(value):
                if isinstance(item, ast.AST):
                    _walk_with_paths(item, [*path, (field_name, idx)], out)


def generate_mutants_for_source(
    *,
    file_path: str,
    source_code: str,
    target_lines: set[int],
) -> tuple[list[MutantCandidate], int]:
    """Generate diff-scoped AST mutants across all 8 operators for one Python module.

    Returns ``(candidates, equivalent_skipped_count)``.
    """
    tree = ast.parse(source_code, filename=file_path)
    skip_lines = _collect_skip_lines(tree)
    parent_map: dict[ast.AST, ast.AST] = {}
    for parent in ast.walk(tree):
        for child in ast.iter_child_nodes(parent):
            parent_map[child] = parent

    nodes_with_paths: list[tuple[ast.AST, list[tuple[str, int | None]]]] = []
    _walk_with_paths(tree, [], nodes_with_paths)

    candidates: list[MutantCandidate] = []
    seen_hashes: set[str] = {hashlib.sha256(ast.unparse(tree).encode("utf-8")).hexdigest()}
    equivalent_skipped = 0

    def _enclosing_scope(node: ast.AST) -> str:
        parts: list[str] = []
        cur: ast.AST | None = parent_map.get(node)
        while cur is not None:
            if isinstance(cur, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                parts.append(cur.name)
            cur = parent_map.get(cur)
        return ".".join(reversed(parts))

    def _emit(
        operator: MutantOperator,
        node: ast.AST,
        path: list[tuple[str, int | None]],
        replacement: ast.AST,
    ) -> None:
        nonlocal equivalent_skipped
        if not path:
            return
        try:
            mutated_tree = _replace_node_at_path(tree, path, replacement)
            mutated_src = ast.unparse(mutated_tree) + "\n"
            # Verify syntactically valid Python
            ast.parse(mutated_src)
        except Exception:
            equivalent_skipped += 1
            return
        digest = hashlib.sha256(mutated_src.encode("utf-8")).hexdigest()
        if digest in seen_hashes:
            equivalent_skipped += 1
            return
        seen_hashes.add(digest)
        lineno = int(getattr(node, "lineno", 1))
        mid = f"{Path(file_path).stem}:L{lineno}:{operator}:{digest[:8]}"
        candidates.append(
            MutantCandidate(
                mutant_id=mid,
                operator=operator,
                file_path=file_path,
                line_number=lineno,
                original_snippet=(
                    f"[{_enclosing_scope(node)}] {ast.unparse(node)}"
                    if _enclosing_scope(node)
                    else ast.unparse(node)
                )[:140],
                mutated_snippet=ast.unparse(replacement)[:120],
                mutated_source=mutated_src,
            )
        )

    for node, path in nodes_with_paths:
        lineno = getattr(node, "lineno", None)
        if not isinstance(lineno, int) or lineno not in target_lines:
            continue
        if lineno in skip_lines or _is_inside_annotation(parent_map, node):
            equivalent_skipped += 1
            continue

        # 1. COMP_OP_FLIP
        if isinstance(node, ast.Compare) and len(node.ops) == 1:
            op_cls = type(node.ops[0])
            flipped_cls = _COMP_FLIPS.get(op_cls)
            if flipped_cls is not None:
                rep = copy.deepcopy(node)
                rep.ops = [flipped_cls()]
                _emit("COMP_OP_FLIP", node, path, rep)

        # 2. BOOL_OP_SWAP
        elif isinstance(node, ast.BoolOp):
            rep_bool = copy.deepcopy(node)
            rep_bool.op = ast.Or() if isinstance(node.op, ast.And) else ast.And()
            _emit("BOOL_OP_SWAP", node, path, rep_bool)

        # 3. BRANCH_NEGATE
        elif isinstance(node, ast.If):
            rep_if = copy.deepcopy(node)
            rep_if.test = ast.UnaryOp(op=ast.Not(), operand=copy.deepcopy(node.test))
            _emit("BRANCH_NEGATE", node, path, rep_if)

        # 4. RETURN_MUTATE
        elif isinstance(node, ast.Return) and node.value is not None:
            if isinstance(node.value, ast.Constant) and isinstance(node.value.value, bool):
                rep_ret = ast.Return(value=ast.Constant(value=not node.value.value))
            elif isinstance(node.value, ast.Constant) and node.value.value is None:
                rep_ret = ast.Return(value=ast.Constant(value=True))
            else:
                rep_ret = ast.Return(value=ast.Constant(value=None))
            _emit("RETURN_MUTATE", node, path, rep_ret)

        # 5. RAISE_SUPPRESS
        elif isinstance(node, ast.Raise):
            _emit("RAISE_SUPPRESS", node, path, ast.Pass())

        # 6. BOUNDARY_SHIFT (int constants inside Compare/Subscript/BinOp, skipping bool)
        elif (
            isinstance(node, ast.Constant)
            and isinstance(node.value, int)
            and not isinstance(node.value, bool)
        ):
            parent_node = parent_map.get(node)
            if isinstance(parent_node, (ast.Compare, ast.BinOp, ast.Subscript, ast.Slice)):
                _emit("BOUNDARY_SHIFT", node, path, ast.Constant(value=node.value + 1))

        # 7. DEFAULT_MUTATE (boolean defaults on function definitions)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for idx, default in enumerate(node.args.defaults):
                if isinstance(default, ast.Constant) and isinstance(default.value, bool):
                    rep_fn = copy.deepcopy(node)
                    rep_fn.args.defaults[idx] = ast.Constant(value=not default.value)
                    _emit("DEFAULT_MUTATE", node, path, rep_fn)
                    break

        # 8. CALL_ARG_DROP (drop one keyword arg on multi-kw calls; skip equivalent formatting kwargs on Click exceptions)
        elif isinstance(node, ast.Call) and len(node.keywords) >= 1:
            call_name = (
                node.func.id
                if isinstance(node.func, ast.Name)
                else (node.func.attr if isinstance(node.func, ast.Attribute) else "")
            )
            if call_name in {
                "super",
                "isinstance",
                "UsageError",
                "BadParameter",
                "ClickException",
                "MissingParameter",
                "BadOptionUsage",
            }:
                equivalent_skipped += 1
            else:
                rep_call = copy.deepcopy(node)
                rep_call.keywords = rep_call.keywords[:-1]
                _emit("CALL_ARG_DROP", node, path, rep_call)

    return candidates, equivalent_skipped


def stratified_cap_mutants(candidates: list[MutantCandidate], max_mutants: int) -> list[MutantCandidate]:
    """Deterministically cap mutants to `max_mutants` via round-robin across operator families."""
    if len(candidates) <= max_mutants:
        return candidates
    buckets: dict[str, list[MutantCandidate]] = {}
    for c in candidates:
        buckets.setdefault(c.operator, []).append(c)

    selected: list[MutantCandidate] = []
    keys = sorted(buckets.keys())
    idx = 0
    while len(selected) < max_mutants:
        added_any = False
        for k in keys:
            bucket = buckets[k]
            if idx < len(bucket):
                selected.append(bucket[idx])
                added_any = True
                if len(selected) >= max_mutants:
                    break
        if not added_any:
            break
        idx += 1
    return selected


def generate_diff_scoped_mutants(
    worktree: Path,
    patch_text: str,
    *,
    allowed_prefix: str = "src/click/",
    max_mutants: int = 40,
) -> tuple[list[MutantCandidate], int]:
    """Generate stratified AST mutants scoped strictly to added/modified lines in `patch_text`."""
    hunks = extract_changed_hunks(patch_text)
    lines_by_file: dict[str, set[int]] = {}
    for hunk in hunks:
        if hunk.file_path.startswith(allowed_prefix) and hunk.file_path.endswith(".py"):
            lines_by_file.setdefault(hunk.file_path, set()).update(hunk.added_lines)

    all_candidates: list[MutantCandidate] = []
    total_equiv = 0
    for rel_path, target_lines in sorted(lines_by_file.items()):
        full = worktree / rel_path
        if not full.exists():
            continue
        cands, eq = generate_mutants_for_source(
            file_path=rel_path,
            source_code=full.read_text(encoding="utf-8"),
            target_lines=target_lines,
        )
        all_candidates.extend(cands)
        total_equiv += eq

    return stratified_cap_mutants(all_candidates, max_mutants), total_equiv


def _parse_failed_nodeids(pytest_output: str) -> list[str]:
    failed: list[str] = []
    for line in pytest_output.splitlines():
        s = line.strip()
        if s.startswith("FAILED "):
            parts = s.split(" ", 2)
            if len(parts) >= 2:
                failed.append(parts[1])
    return failed[:10]


def _build_mutation_report(
    *,
    results: list[MutantResult],
    equivalent_skipped: int,
    min_mutation_score: float,
    max_timeout_ratio: float,
    strengthen_rounds_used: int = 0,
) -> MutationReport:
    killed = sum(1 for r in results if r.status == "KILLED")
    timeout_killed = sum(1 for r in results if r.status == "TIMEOUT_KILLED")
    survived = sum(1 for r in results if r.status == "SURVIVED")
    infra_errors = sum(1 for r in results if r.status == "INFRA_ERROR")
    evaluated = killed + timeout_killed + survived

    if evaluated > 0:
        score = round((killed + timeout_killed) / evaluated, 4)
        timeout_ratio = round(timeout_killed / evaluated, 4)
    else:
        score = 0.0
        timeout_ratio = 0.0

    passed = (
        evaluated > 0
        and infra_errors == 0
        and score >= min_mutation_score
        and timeout_ratio <= max_timeout_ratio
    )
    return MutationReport(
        total_generated=len(results) + equivalent_skipped,
        equivalent_skipped=equivalent_skipped,
        infra_errors=infra_errors,
        evaluated=evaluated,
        killed=killed,
        timeout_killed=timeout_killed,
        survived=survived,
        mutation_score=score,
        timeout_ratio=timeout_ratio,
        strengthen_rounds_used=strengthen_rounds_used,
        mutants=results,
        passed=passed,
    )


def run_mutation_suite_local(
    *,
    patched_worktree: Path,
    patch_text: str,
    feature_test_code: str,
    feature_test_filename: str,
    min_mutation_score: float = 0.85,
    max_timeout_ratio: float = 0.15,
    max_mutants: int = 40,
    workers: int = 4,
    per_mutant_timeout_sec: float = 15.0,
    strengthen_rounds_used: int = 0,
) -> MutationReport:
    """Evaluate diff-scoped AST mutants in parallel using isolated temp overlays of `src/click`."""
    candidates, equiv_skipped = generate_diff_scoped_mutants(
        patched_worktree, patch_text, max_mutants=max_mutants
    )
    if not candidates:
        return _build_mutation_report(
            results=[],
            equivalent_skipped=equiv_skipped,
            min_mutation_score=min_mutation_score,
            max_timeout_ratio=max_timeout_ratio,
            strengthen_rounds_used=strengthen_rounds_used,
        )

    def _eval_one(cand: MutantCandidate) -> MutantResult:
        t0 = time.perf_counter()
        with tempfile.TemporaryDirectory(prefix="tf_mut_") as tmp:
            tmp_dir = Path(tmp)
            # Lightweight isolated rootdir overlay: src/click + pyproject.toml + conftest + feature test
            shutil.copytree(patched_worktree / "src" / "click", tmp_dir / "src" / "click")
            if (patched_worktree / "pyproject.toml").exists():
                shutil.copy2(patched_worktree / "pyproject.toml", tmp_dir / "pyproject.toml")
            (tmp_dir / "tests").mkdir(parents=True, exist_ok=True)
            if (patched_worktree / "tests" / "conftest.py").exists():
                shutil.copy2(
                    patched_worktree / "tests" / "conftest.py",
                    tmp_dir / "tests" / "conftest.py",
                )
            test_path = tmp_dir / "tests" / feature_test_filename
            write_lf_text(test_path, feature_test_code)
            write_lf_text(tmp_dir / cand.file_path, cand.mutated_source)

            env = dict(os.environ)
            env["PYTHONPATH"] = str(tmp_dir / "src")
            env["PYTHONDONTWRITEBYTECODE"] = "1"
            cmd = [
                sys.executable,
                "-m",
                "pytest",
                "--rootdir",
                str(tmp_dir),
                "-p",
                "no:randomly",
                "-p",
                "no:cacheprovider",
                "-x",
                "--tb=no",
                "-q",
                f"tests/{feature_test_filename}",
            ]
            try:
                proc = subprocess.run(
                    cmd,
                    cwd=str(tmp_dir),
                    env=env,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=per_mutant_timeout_sec,
                    check=False,
                )
                dur = round(time.perf_counter() - t0, 3)
                if proc.returncode == 0:
                    return MutantResult(
                        mutant_id=cand.mutant_id,
                        operator=cand.operator,
                        file_path=cand.file_path,
                        line_number=cand.line_number,
                        original_snippet=cand.original_snippet,
                        mutated_snippet=cand.mutated_snippet,
                        status="SURVIVED",
                        duration_sec=dur,
                    )
                if proc.returncode in (1, 2):
                    return MutantResult(
                        mutant_id=cand.mutant_id,
                        operator=cand.operator,
                        file_path=cand.file_path,
                        line_number=cand.line_number,
                        original_snippet=cand.original_snippet,
                        mutated_snippet=cand.mutated_snippet,
                        status="KILLED",
                        killing_tests=_parse_failed_nodeids(proc.stdout + "\n" + proc.stderr),
                        duration_sec=dur,
                    )
                return MutantResult(
                    mutant_id=cand.mutant_id,
                    operator=cand.operator,
                    file_path=cand.file_path,
                    line_number=cand.line_number,
                    original_snippet=cand.original_snippet,
                    mutated_snippet=cand.mutated_snippet,
                    status="INFRA_ERROR",
                    duration_sec=dur,
                )
            except subprocess.TimeoutExpired:
                return MutantResult(
                    mutant_id=cand.mutant_id,
                    operator=cand.operator,
                    file_path=cand.file_path,
                    line_number=cand.line_number,
                    original_snippet=cand.original_snippet,
                    mutated_snippet=cand.mutated_snippet,
                    status="TIMEOUT_KILLED",
                    duration_sec=round(time.perf_counter() - t0, 3),
                )

    results: list[MutantResult] = []
    with ThreadPoolExecutor(max_workers=max(1, workers)) as executor:
        futures = [executor.submit(_eval_one, c) for c in candidates]
        for fut in as_completed(futures):
            results.append(fut.result())

    results.sort(key=lambda r: (r.file_path, r.line_number, r.mutant_id))
    return _build_mutation_report(
        results=results,
        equivalent_skipped=equiv_skipped,
        min_mutation_score=min_mutation_score,
        max_timeout_ratio=max_timeout_ratio,
        strengthen_rounds_used=strengthen_rounds_used,
    )


def run_mutation_suite_docker(
    *,
    image_tag: str,
    patched_worktree: Path,
    patch_text: str,
    feature_test_code: str,
    feature_test_filename: str,
    min_mutation_score: float = 0.85,
    max_timeout_ratio: float = 0.15,
    max_mutants: int = 40,
    workers: int = 4,
    per_mutant_timeout_sec: float = 15.0,
    strengthen_rounds_used: int = 0,
) -> MutationReport:
    """Evaluate diff-scoped AST mutants in parallel inside a pre-warmed Docker ContainerPool."""
    candidates, equiv_skipped = generate_diff_scoped_mutants(
        patched_worktree, patch_text, max_mutants=max_mutants
    )
    if not candidates:
        return _build_mutation_report(
            results=[],
            equivalent_skipped=equiv_skipped,
            min_mutation_score=min_mutation_score,
            max_timeout_ratio=max_timeout_ratio,
            strengthen_rounds_used=strengthen_rounds_used,
        )

    originals: dict[str, str] = {}
    for c in candidates:
        if c.file_path not in originals:
            originals[c.file_path] = (patched_worktree / c.file_path).read_text(encoding="utf-8")

    with ContainerPool(image_tag=image_tag, workers=workers) as pool:
        # Stage solution.patch and feature test into every worker container once
        staged_ids: list[str] = []
        for _ in range(pool.workers):
            cid = pool.acquire()
            staged_ids.append(cid)
            pool.copy_text_to_container(cid, patch_text, "/tmp/solution.patch")
            pool.copy_text_to_container(
                cid, feature_test_code, f"/app/tests/{feature_test_filename}"
            )
            res = pool.exec_in_container(
                cid, ["git", "apply", "--whitespace=nowarn", "/tmp/solution.patch"]
            )
            if res.return_code != 0:
                raise RuntimeError(f"Failed staging patch into worker container: {res.stderr}")
        for cid in staged_ids:
            pool.release(cid)

        def _eval_docker(cand: MutantCandidate) -> MutantResult:
            t0 = time.perf_counter()
            cid = pool.acquire()
            try:
                container_target = f"/app/{cand.file_path}"
                pool.copy_text_to_container(cid, cand.mutated_source, container_target)
                exec_res = pool.exec_in_container(
                    cid,
                    [
                        "python3",
                        "-m",
                        "pytest",
                        "-p",
                        "no:randomly",
                        "-x",
                        "--tb=no",
                        "-q",
                        f"tests/{feature_test_filename}",
                    ],
                    env={"PYTHONPATH": "/app/src", "PYTHONDONTWRITEBYTECODE": "1"},
                    timeout_sec=per_mutant_timeout_sec,
                )
                dur = round(time.perf_counter() - t0, 3)
                if exec_res.timed_out:
                    status = "TIMEOUT_KILLED"
                    killers: list[str] = []
                elif exec_res.return_code == 0:
                    status = "SURVIVED"
                    killers = []
                elif exec_res.return_code in (1, 2):
                    status = "KILLED"
                    killers = _parse_failed_nodeids(exec_res.stdout + "\n" + exec_res.stderr)
                else:
                    status = "INFRA_ERROR"
                    killers = []
                return MutantResult(
                    mutant_id=cand.mutant_id,
                    operator=cand.operator,
                    file_path=cand.file_path,
                    line_number=cand.line_number,
                    original_snippet=cand.original_snippet,
                    mutated_snippet=cand.mutated_snippet,
                    status=status,  # type: ignore[arg-type]
                    killing_tests=killers,
                    duration_sec=dur,
                )
            finally:
                # Always restore original patched file in the worker container
                pool.copy_text_to_container(cid, originals[cand.file_path], f"/app/{cand.file_path}")
                pool.release(cid)

        results: list[MutantResult] = []
        with ThreadPoolExecutor(max_workers=pool.workers) as executor:
            futures = [executor.submit(_eval_docker, c) for c in candidates]
            for fut in as_completed(futures):
                results.append(fut.result())

    results.sort(key=lambda r: (r.file_path, r.line_number, r.mutant_id))
    return _build_mutation_report(
        results=results,
        equivalent_skipped=equiv_skipped,
        min_mutation_score=min_mutation_score,
        max_timeout_ratio=max_timeout_ratio,
        strengthen_rounds_used=strengthen_rounds_used,
    )


def run_mutation_suite_docker_sequential(
    *,
    image_tag: str,
    patched_worktree: Path,
    patch_text: str,
    feature_test_code: str,
    feature_test_filename: str,
    min_mutation_score: float = 0.85,
    max_timeout_ratio: float = 0.15,
    max_mutants: int = 40,
    per_mutant_timeout_sec: float = 15.0,
    strengthen_rounds_used: int = 0,
) -> MutationReport:
    """Zero-concurrency single-container Docker mutation runner (fast ~1s/mutant, zero lock contention)."""
    return run_mutation_suite_docker(
        image_tag=image_tag,
        patched_worktree=patched_worktree,
        patch_text=patch_text,
        feature_test_code=feature_test_code,
        feature_test_filename=feature_test_filename,
        min_mutation_score=min_mutation_score,
        max_timeout_ratio=max_timeout_ratio,
        max_mutants=max_mutants,
        workers=1,
        per_mutant_timeout_sec=per_mutant_timeout_sec,
        strengthen_rounds_used=strengthen_rounds_used,
    )


def _deterministic_equivalence_check(m: MutantResult) -> EquivalentMutantClassification | None:
    """Identify provably behavior-equivalent mutants deterministically (Meta ACH rules)."""
    orig = m.original_snippet
    mut = m.mutated_snippet
    if m.operator == "CALL_ARG_DROP":
        # Dropping explicit `encoding='utf-8'` on open(...) is provably equivalent under Linux UTF-8 locale
        if "open(" in orig and "encoding=" in orig and "utf-8" in orig.lower() and "encoding=" not in mut:
            return EquivalentMutantClassification(
                mutant_id=m.mutant_id,
                operator=m.operator,
                file_path=m.file_path,
                line_number=m.line_number,
                original_snippet=orig,
                mutated_snippet=mut,
                classification="EQUIVALENT",
                rationale=(
                    "Dropping explicit `encoding='utf-8'` on `open()` is behavior-equivalent in standard "
                    "UTF-8 Linux verifier containers (LC_ALL/LANG UTF-8 default)."
                ),
                judge_model="deterministic-ach",
            )
        # Dropping default-valued kwargs like `errors='strict'`, `exist_ok=False`, `nl=True`
        if any(tok in orig for tok in ("errors='strict'", 'errors="strict"', "nl=True", "err=False")) and len(mut) < len(orig):
            return EquivalentMutantClassification(
                mutant_id=m.mutant_id,
                operator=m.operator,
                file_path=m.file_path,
                line_number=m.line_number,
                original_snippet=orig,
                mutated_snippet=mut,
                classification="EQUIVALENT",
                rationale="Dropped keyword argument matches Python/Click's built-in default value.",
                judge_model="deterministic-ach",
            )
    if m.operator == "COMP_OP_FLIP":
        # `len(x) <= 0` vs `len(x) < 0` or defensive `<=` when negative values are impossible
        if "len(" in orig and ("< 0" in mut or ">= 0" in orig):
            return EquivalentMutantClassification(
                mutant_id=m.mutant_id,
                operator=m.operator,
                file_path=m.file_path,
                line_number=m.line_number,
                original_snippet=orig,
                mutated_snippet=mut,
                classification="EQUIVALENT",
                rationale="Non-negative length comparison flip is semantically unreachable/equivalent.",
                judge_model="deterministic-ach",
            )
    return None


def audit_surviving_mutants(
    *,
    report: MutationReport,
    instruction_md: str,
    task_slug: str,
    gateway: LLMGateway | None = None,
    judge_model: str = "",
) -> MutationReport:
    """Meta ACH Equivalent-Mutant Auditor: classify surviving mutants and compute effective mutation score."""
    import json

    from pydantic import BaseModel, Field

    class _EquivItem(BaseModel):
        mutant_id: str
        classification: str
        rationale: str

    class _EquivBatch(BaseModel):
        items: list[_EquivItem] = Field(default_factory=list)

    survived = [m for m in report.mutants if m.status == "SURVIVED"]
    if not survived:
        return report.model_copy(
            update={
                "equivalent_audit": [],
                "effective_mutation_score": report.mutation_score,
            }
        )

    classifications: list[EquivalentMutantClassification] = []
    remaining: list[MutantResult] = []
    for m in survived:
        det = _deterministic_equivalence_check(m)
        if det is not None:
            classifications.append(det)
        else:
            remaining.append(m)

    if remaining and gateway is not None and judge_model:
        payload = [
            {
                "mutant_id": m.mutant_id,
                "operator": m.operator,
                "file_path": m.file_path,
                "line_number": m.line_number,
                "original_snippet": m.original_snippet,
                "mutated_snippet": m.mutated_snippet,
            }
            for m in remaining
        ]
        system = (
            "You are a Meta ACH Equivalent-Mutant Classifier for Python AST mutation testing.\n"
            "For each surviving mutant, classify it strictly as either:\n"
            "- `EQUIVALENT`: The mutation produces identical observable behavior under all spec-compliant inputs "
            "(e.g., redundant defensive guard, default-valued kwarg drop, locale-identical UTF-8 encoding kwarg, "
            "or dead branch guaranteed by earlier invariant).\n"
            "- `NON_EQUIVALENT`: A concrete spec-compliant input exists where the mutant behaves differently "
            "from the original code, meaning the test suite has a genuine coverage gap.\n"
            "Be conservative: only mark `EQUIVALENT` when truly behavior-preserving."
        )
        user = (
            f"SPECIFICATION:\n{instruction_md[:12000]}\n\n"
            f"SURVIVING MUTANTS:\n```json\n{json.dumps(payload, indent=2)}\n```\n\n"
            "Return `_EquivBatch` with one entry per `mutant_id`."
        )
        try:
            judged = gateway.complete_structured(
                schema=_EquivBatch,
                system=system,
                user=user,
                stage="equivalent_mutant_audit",
                task_slug=task_slug,
                model=judge_model,
                use_cache=True,
            )
            by_id = {item.mutant_id: item for item in judged.items}
            for m in remaining:
                j = by_id.get(m.mutant_id)
                cls_val: t.Literal["EQUIVALENT", "NON_EQUIVALENT"] = (
                    "EQUIVALENT"
                    if (j and j.classification.strip().upper() == "EQUIVALENT")
                    else "NON_EQUIVALENT"
                )
                classifications.append(
                    EquivalentMutantClassification(
                        mutant_id=m.mutant_id,
                        operator=m.operator,
                        file_path=m.file_path,
                        line_number=m.line_number,
                        original_snippet=m.original_snippet,
                        mutated_snippet=m.mutated_snippet,
                        classification=cls_val,
                        rationale=j.rationale[:240] if j else "Unclassified surviving mutant treated as non-equivalent.",
                        judge_model=judge_model,
                    )
                )
        except Exception:
            for m in remaining:
                classifications.append(
                    EquivalentMutantClassification(
                        mutant_id=m.mutant_id,
                        operator=m.operator,
                        file_path=m.file_path,
                        line_number=m.line_number,
                        original_snippet=m.original_snippet,
                        mutated_snippet=m.mutated_snippet,
                        classification="NON_EQUIVALENT",
                        rationale="Fallback conservative classification (judge unavailable).",
                        judge_model="fallback",
                    )
                )
    else:
        for m in remaining:
            classifications.append(
                EquivalentMutantClassification(
                    mutant_id=m.mutant_id,
                    operator=m.operator,
                    file_path=m.file_path,
                    line_number=m.line_number,
                    original_snippet=m.original_snippet,
                    mutated_snippet=m.mutated_snippet,
                    classification="NON_EQUIVALENT",
                    rationale="Non-equivalent surviving mutant (requires stronger assertion).",
                    judge_model="deterministic-ach",
                )
            )

    equiv_cnt = sum(1 for c in classifications if c.classification == "EQUIVALENT")
    denom = max(1, report.evaluated - equiv_cnt)
    eff_score = round((report.killed + report.timeout_killed) / denom, 4) if report.evaluated > 0 else 0.0
    return report.model_copy(
        update={
            "equivalent_audit": classifications,
            "effective_mutation_score": min(1.0, eff_score),
        }
    )
