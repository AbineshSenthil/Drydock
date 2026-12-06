"""N×N Cross-Task Execution Orthogonality Matrix verifier.

Runs every Task i's fail_to_pass acceptance suite against every Task j's solution.patch
on a clean base_commit checkout. Proves behavioral variation by EXECUTION:
  - Diagonal (i == j): reward == 1.0 (every solution satisfies its own acceptance suite)
  - Off-diagonal (i != j): reward == 0.0 (no solution accidentally satisfies another task's suite)
"""

from __future__ import annotations

import json
import time
from datetime import UTC, datetime
from pathlib import Path

from ..git_ops.patch import apply_patch, write_lf_text
from ..git_ops.worktree import LFWorktree
from ..models.validation import CrossTaskCell, CrossTaskExecutionMatrix
from .p2p_baseline import capture_pytest_nodeids_local


def _discover_task_packages(tasks_root: Path) -> list[Path]:
    packages: list[Path] = []
    if not tasks_root.exists():
        return packages
    for child in sorted(tasks_root.iterdir()):
        if not child.is_dir():
            continue
        patch = child / "solution" / "solution.patch"
        tests = list((child / "tests").glob("test_feature_*.py"))
        f2p = child / "tests" / "fail_to_pass.json"
        if patch.exists() and tests and f2p.exists():
            packages.append(child)
    return packages


def run_cross_task_execution_matrix(
    *,
    tasks_root: Path,
    repo_path: Path,
    base_commit: str,
    task_dirs: list[Path] | None = None,
    timeout_per_cell_sec: float = 60.0,
) -> CrossTaskExecutionMatrix:
    """Execute the complete N×N matrix of (Task i F2P tests × Task j solution.patch)."""
    packages = list(task_dirs) if task_dirs is not None else _discover_task_packages(tasks_root)
    slugs = [p.name for p in packages]
    matrix: dict[str, dict[str, float]] = {s: {} for s in slugs}
    cells: list[CrossTaskCell] = []

    if not packages:
        return CrossTaskExecutionMatrix(
            generated_at_utc=datetime.now(UTC).isoformat(),
            base_commit=base_commit,
            task_slugs=[],
            matrix={},
            cells=[],
            diagonal_all_one=False,
            off_diagonal_all_zero=False,
            passed=False,
        )

    # Pre-load each task's F2P test code & expected nodeids
    test_specs: dict[str, tuple[str, str, list[str]]] = {}
    for pkg in packages:
        test_file = sorted((pkg / "tests").glob("test_feature_*.py"))[0]
        f2p_expected = [
            str(x) for x in json.loads((pkg / "tests" / "fail_to_pass.json").read_text(encoding="utf-8"))
        ]
        test_specs[pkg.name] = (
            test_file.name,
            test_file.read_text(encoding="utf-8"),
            f2p_expected,
        )

    # Outer loop by solution j: create ONE clean LF worktree per solution j and apply patch j once
    for sol_pkg in packages:
        sol_slug = sol_pkg.name
        patch_text = (sol_pkg / "solution" / "solution.patch").read_text(encoding="utf-8")

        with LFWorktree(repo_path, base_commit) as wt:
            apply_patch(wt, patch_text)

            for test_slug in slugs:
                t0 = time.perf_counter()
                test_filename, test_code, expected_f2p = test_specs[test_slug]
                dest = wt / "tests" / test_filename
                write_lf_text(dest, test_code)
                try:
                    _, outcomes, col_errors = capture_pytest_nodeids_local(
                        wt,
                        targets=[f"tests/{test_filename}"],
                        timeout_sec=timeout_per_cell_sec,
                    )
                finally:
                    if dest.exists():
                        dest.unlink()

                total = len(expected_f2p)
                if col_errors or total == 0:
                    passed_cnt = 0
                    reward = 0.0
                else:
                    passed_cnt = sum(1 for nid in expected_f2p if outcomes.get(nid) == "passed")
                    reward = 1.0 if passed_cnt == total else round(passed_cnt / total, 6)

                is_diag = test_slug == sol_slug
                expected = 1.0 if is_diag else 0.0
                cell_ok = abs(reward - expected) < 1e-6

                matrix[test_slug][sol_slug] = reward
                cells.append(
                    CrossTaskCell(
                        test_task_slug=test_slug,
                        solution_task_slug=sol_slug,
                        is_diagonal=is_diag,
                        reward=reward,
                        passed_count=passed_cnt,
                        total_count=total,
                        expected_reward=expected,
                        passed=cell_ok,
                        duration_sec=round(time.perf_counter() - t0, 3),
                    )
                )

    diag_cells = [c for c in cells if c.is_diagonal]
    off_cells = [c for c in cells if not c.is_diagonal]
    diag_ok = bool(diag_cells) and all(c.passed for c in diag_cells)
    off_ok = all(c.passed for c in off_cells)

    return CrossTaskExecutionMatrix(
        generated_at_utc=datetime.now(UTC).isoformat(),
        base_commit=base_commit,
        task_slugs=slugs,
        matrix=matrix,
        cells=cells,
        diagonal_all_one=diag_ok,
        off_diagonal_all_zero=off_ok,
        passed=diag_ok and off_ok,
    )
