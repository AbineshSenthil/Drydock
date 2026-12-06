"""Multi-seed pytest-randomly order-independence verification gate."""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

from ..git_ops.patch import write_lf_text
from ..models.validation import GateResult


def run_random_order_gate_local(
    *,
    patched_worktree: Path,
    feature_test_code: str,
    feature_test_filename: str,
    seeds: list[int] | None = None,
    timeout_sec: float = 90.0,
) -> tuple[list[int], GateResult]:
    """Run the feature test suite under multiple `pytest-randomly` seeds to prove order independence."""
    seed_list = list(seeds or [42, 1337, 9001])
    t0 = time.perf_counter()
    passed_seeds: list[int] = []
    diags: list[str] = []

    test_dest = patched_worktree / "tests" / feature_test_filename
    write_lf_text(test_dest, feature_test_code)
    try:
        env = dict(os.environ)
        env["PYTHONPATH"] = str(patched_worktree / "src")
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        for seed in seed_list:
            cmd = [
                sys.executable,
                "-m",
                "pytest",
                "-p",
                "randomly",
                f"--randomly-seed={seed}",
                "-o",
                "filterwarnings=error",
                "-q",
                f"tests/{feature_test_filename}",
            ]
            proc = subprocess.run(
                cmd,
                cwd=str(patched_worktree),
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout_sec,
                check=False,
            )
            if proc.returncode == 0:
                passed_seeds.append(seed)
            else:
                tail = "\n".join((proc.stdout + "\n" + proc.stderr).splitlines()[-20:])
                diags.append(f"seed={seed} failed (rc={proc.returncode}): {tail}")
    finally:
        if test_dest.exists():
            test_dest.unlink()

    all_ok = len(passed_seeds) == len(seed_list)
    return passed_seeds, GateResult(
        gate_name="random_order_independence",
        passed=all_ok,
        duration_sec=round(time.perf_counter() - t0, 3),
        summary=f"Passed {len(passed_seeds)}/{len(seed_list)} pytest-randomly seeds ({passed_seeds})",
        diagnostics=diags,
    )
