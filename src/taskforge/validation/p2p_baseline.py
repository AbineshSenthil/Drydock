"""Baseline Pass-to-Pass (P2P) and Fail-to-Pass (F2P) exact pytest nodeid capture."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from ..git_ops.patch import write_lf_text
from ..packaging.harbor_builder import TEMPLATES_DIR


def _render_collector_source() -> str:
    return (TEMPLATES_DIR / "_taskforge_nodeid_collector.py.j2").read_text(encoding="utf-8")


def capture_pytest_with_output(
    worktree: Path,
    *,
    targets: list[str],
    extra_pytest_args: list[str] | None = None,
    timeout_sec: float = 120.0,
) -> tuple[int, dict[str, str], list[str], str]:
    """Run pytest inside a local worktree and return (rc, outcomes, collection_errors, combined_output)."""
    with tempfile.TemporaryDirectory(prefix="taskforge_collect_") as tmp:
        tmp_dir = Path(tmp)
        write_lf_text(tmp_dir / "_taskforge_nodeid_collector.py", _render_collector_source())
        out_json = tmp_dir / "results.json"

        env = dict(os.environ)
        py_entries = [str(tmp_dir), str(worktree / "src")]
        if env.get("PYTHONPATH"):
            py_entries.append(env["PYTHONPATH"])
        env["PYTHONPATH"] = os.pathsep.join(py_entries)
        env["PYTHONDONTWRITEBYTECODE"] = "1"

        cmd = [
            sys.executable,
            "-m",
            "pytest",
            "-p",
            "_taskforge_nodeid_collector",
            f"--tf-results={out_json}",
            "-p",
            "no:randomly",
            "-o",
            "filterwarnings=error",
            "--tb=short",
            "-l",
            "-q",
            *(extra_pytest_args or []),
            *targets,
        ]
        proc = subprocess.run(
            cmd,
            cwd=str(worktree),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_sec,
            check=False,
        )
        combined = (proc.stdout + "\n" + proc.stderr).strip()
        if not out_json.exists():
            return proc.returncode, {}, [combined[-2000:]], combined
        payload = json.loads(out_json.read_text(encoding="utf-8"))
        return (
            int(payload.get("exitstatus", proc.returncode)),
            dict(payload.get("outcomes", {})),
            list(payload.get("collection_errors", [])),
            combined,
        )


def capture_pytest_nodeids_local(
    worktree: Path,
    *,
    targets: list[str],
    extra_pytest_args: list[str] | None = None,
    timeout_sec: float = 120.0,
) -> tuple[int, dict[str, str], list[str]]:
    """Run pytest inside a local worktree with `_taskforge_nodeid_collector` and return outcomes."""
    rc, outcomes, col_errs, _ = capture_pytest_with_output(
        worktree,
        targets=targets,
        extra_pytest_args=extra_pytest_args,
        timeout_sec=timeout_sec,
    )
    return rc, outcomes, col_errs


def load_or_capture_p2p_baseline(
    worktree: Path,
    *,
    cache_path: Path,
    base_commit: str,
    use_docker_image: str | None = None,
) -> list[str]:
    """Load cached P2P passing nodeids for `base_commit`, or capture them cleanly.

    Strictly includes ONLY tests with outcome == ``"passed"`` (automatically excluding
    skipped, OS-specific, and xfailed tests such as ``test_group_chaining``).
    """
    if cache_path.exists():
        try:
            cached = json.loads(cache_path.read_text(encoding="utf-8"))
            if (
                isinstance(cached, dict)
                and cached.get("base_commit") == base_commit
                and isinstance(cached.get("passed_nodeids"), list)
                and cached["passed_nodeids"]
            ):
                return [str(x) for x in cached["passed_nodeids"]]
        except (OSError, json.JSONDecodeError):
            pass

    if use_docker_image:
        passed = capture_p2p_in_docker(use_docker_image)
    else:
        _, outcomes, _ = capture_pytest_nodeids_local(
            worktree,
            targets=["tests"],
            extra_pytest_args=["-m", "not stress"],
        )
        # Filter out Windows-only tests so local Windows captures stay Linux-compatible too
        passed = sorted(
            nid
            for nid, status in outcomes.items()
            if status == "passed" and "winconsole" not in nid.lower()
        )

    cache_path.parent.mkdir(parents=True, exist_ok=True)
    write_lf_text(
        cache_path,
        json.dumps(
            {
                "base_commit": base_commit,
                "source": f"docker:{use_docker_image}" if use_docker_image else f"local:{sys.platform}",
                "count": len(passed),
                "passed_nodeids": passed,
            },
            indent=2,
        )
        + "\n",
    )
    return passed


def capture_p2p_in_docker(image_tag: str, timeout_sec: float = 240.0) -> list[str]:
    """Run Click's unmodified baseline suite inside a built Linux Harbor image to capture exact Linux P2P."""
    with tempfile.TemporaryDirectory(prefix="taskforge_docker_p2p_") as tmp:
        tmp_dir = Path(tmp)
        write_lf_text(tmp_dir / "_taskforge_nodeid_collector.py", _render_collector_source())
        cmd = [
            "docker",
            "run",
            "--rm",
            "-v",
            f"{tmp_dir}:/tf_probe",
            "-e",
            "PYTHONPATH=/tf_probe:/app/src",
            image_tag,
            "python3",
            "-m",
            "pytest",
            "-p",
            "_taskforge_nodeid_collector",
            "--tf-results=/tf_probe/p2p.json",
            "-p",
            "no:randomly",
            "-o",
            "filterwarnings=error",
            "-m",
            "not stress",
            "-q",
            "tests",
        ]
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_sec,
            check=False,
        )
        out_path = tmp_dir / "p2p.json"
        if not out_path.exists():
            raise RuntimeError(f"Docker P2P capture failed (rc={proc.returncode}): {proc.stderr}")
        payload = json.loads(out_path.read_text(encoding="utf-8"))
        outcomes: dict[str, str] = payload.get("outcomes", {})
        return sorted(nid for nid, status in outcomes.items() if status == "passed")
