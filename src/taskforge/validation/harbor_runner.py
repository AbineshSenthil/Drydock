"""Harbor v0.25.0 subprocess runner for lint, nop (baseline), and oracle verification."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..models.validation import GateResult


@dataclass(frozen=True)
class HarborTrialOutcome:
    agent: str
    passed: bool
    reward: float | None
    return_code: int
    duration_sec: float
    output_dir: Path
    grading_summary: dict[str, Any] | None
    stdout_tail: str
    stderr_tail: str


def find_harbor_executable() -> str:
    venv_exe = Path(sys.executable).parent / ("harbor.exe" if sys.platform == "win32" else "harbor")
    if venv_exe.exists():
        return str(venv_exe)
    found = shutil.which("harbor")
    if found:
        return found
    raise FileNotFoundError("harbor executable not found in active venv or PATH")


def check_docker_daemon(timeout_sec: float = 15.0) -> tuple[bool, str]:
    """Check whether Docker CLI and daemon are reachable."""
    try:
        proc = subprocess.run(
            ["docker", "info", "--format", "{{.ServerVersion}}"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_sec,
            check=False,
        )
    except FileNotFoundError:
        return False, "docker CLI not found on PATH"
    except subprocess.TimeoutExpired:
        return False, f"docker info timed out after {timeout_sec}s"
    if proc.returncode != 0:
        return False, (proc.stderr or proc.stdout).strip()
    return True, proc.stdout.strip()


def resolve_image_digest(image_ref: str = "python:3.12-slim", timeout_sec: float = 30.0) -> str | None:
    """Resolve the pinned `@sha256:...` digest of a Docker image via buildx imagetools or local inspect."""
    for cmd in (
        ["docker", "buildx", "imagetools", "inspect", image_ref, "--format", "{{json .Manifest}}"],
        ["docker", "image", "inspect", image_ref, "--format", "{{index .RepoDigests 0}}"],
    ):
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout_sec,
                check=False,
            )
        except (FileNotFoundError, subprocess.TimeoutExpired):
            continue
        if proc.returncode == 0 and proc.stdout.strip():
            out = proc.stdout.strip()
            if out.startswith("{"):
                try:
                    data = json.loads(out)
                    digest = data.get("digest", "")
                    if isinstance(digest, str) and digest.startswith("sha256:"):
                        return f"{image_ref}@{digest}"
                except json.JSONDecodeError:
                    pass
            elif "@sha256:" in out:
                return out
    return None


def _extract_reward_from_job_dir(out_dir: Path) -> tuple[float | None, dict[str, Any] | None]:
    """Locate the newest reward.txt / grading_summary.json / result.json emitted by `harbor run`."""
    grading_summary: dict[str, Any] | None = None
    for summary_path in sorted(
        out_dir.rglob("grading_summary.json"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    ):
        try:
            grading_summary = json.loads(summary_path.read_text(encoding="utf-8"))
            break
        except (OSError, json.JSONDecodeError):
            pass

    for reward_path in sorted(
        out_dir.rglob("reward.txt"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    ):
        try:
            raw = reward_path.read_text(encoding="utf-8").strip()
            if raw:
                return float(raw), grading_summary
        except (OSError, ValueError):
            pass

    for result_path in sorted(
        out_dir.rglob("result.json"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    ):
        try:
            data = json.loads(result_path.read_text(encoding="utf-8"))
            vr = data.get("verifier_result") or {}
            rewards = vr.get("rewards") or {}
            if isinstance(rewards, dict) and "reward" in rewards and rewards["reward"] is not None:
                return float(rewards["reward"]), grading_summary
        except (OSError, json.JSONDecodeError, ValueError, TypeError):
            pass

    return None, grading_summary


def run_harbor_trial(
    task_dir: Path,
    *,
    agent: str,
    output_dir: Path,
    timeout_sec: float = 600.0,
    keep_containers: bool = False,
    agent_env: dict[str, str] | None = None,
) -> HarborTrialOutcome:
    """Execute `harbor run -p <task_dir> -a <agent> -k 1 -o <output_dir> -y` and parse reward."""
    harbor_exe = find_harbor_executable()
    output_dir = output_dir.resolve()
    if output_dir.exists():
        shutil.rmtree(output_dir, ignore_errors=True)
    output_dir.mkdir(parents=True, exist_ok=True)

    cmd = [
        harbor_exe,
        "run",
        "-p",
        str(task_dir.resolve()),
        "-a",
        agent,
        "-k",
        "1",
        "-o",
        str(output_dir),
        "-y",
    ]
    if agent_env:
        for k, v in sorted(agent_env.items()):
            cmd.extend(["--ae", f"{k}={v}"])
    if keep_containers:
        cmd.append("--no-delete")

    t0 = time.perf_counter()
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_sec,
            check=False,
        )
        rc = proc.returncode
        stdout_tail = "\n".join(proc.stdout.splitlines()[-60:])
        stderr_tail = "\n".join(proc.stderr.splitlines()[-60:])
    except subprocess.TimeoutExpired as exc:
        rc = 124
        stdout_tail = str(exc.stdout or "")[-2000:]
        stderr_tail = f"Timed out after {timeout_sec}s"

    dur = round(time.perf_counter() - t0, 3)
    reward, summary = _extract_reward_from_job_dir(output_dir)

    expected = 0.0 if agent == "nop" else 1.0
    passed = rc == 0 and reward is not None and abs(reward - expected) < 1e-6

    # Clean up docker artifacts if not keeping containers
    return HarborTrialOutcome(
        agent=agent,
        passed=passed,
        reward=reward,
        return_code=rc,
        duration_sec=dur,
        output_dir=output_dir,
        grading_summary=summary,
        stdout_tail=stdout_tail,
        stderr_tail=stderr_tail,
    )


def run_harbor_validation_matrix(
    task_dir: Path,
    evidence_dir: Path,
    *,
    timeout_sec: float = 600.0,
) -> tuple[HarborTrialOutcome, HarborTrialOutcome, list[GateResult]]:
    """Run the official Innodata Track 1 validation matrix: nop (0.0) + oracle (1.0)."""
    nop = run_harbor_trial(
        task_dir,
        agent="nop",
        output_dir=evidence_dir / "harbor_nop",
        timeout_sec=timeout_sec,
    )
    oracle = run_harbor_trial(
        task_dir,
        agent="oracle",
        output_dir=evidence_dir / "harbor_oracle",
        timeout_sec=timeout_sec,
    )

    nop_ok = nop.passed and (
        nop.grading_summary is None
        or nop.grading_summary.get("reason") == "no_feature_tests_passed"
    )
    oracle_diags: list[str] = []
    if not oracle.passed:
        if oracle.grading_summary:
            p2p_f = oracle.grading_summary.get("p2p_failed_nodeids") or []
            f2p_f = oracle.grading_summary.get("f2p_failed_nodeids") or []
            if p2p_f:
                oracle_diags.append(f"Harbor P2P regressions ({len(p2p_f)}): {p2p_f[:10]}")
            if f2p_f:
                oracle_diags.append(f"Harbor F2P failures ({len(f2p_f)}): {f2p_f[:10]}")
        oracle_diags.append(oracle.stderr_tail or oracle.stdout_tail)

    gates = [
        GateResult(
            gate_name="harbor_nop_baseline",
            passed=nop_ok,
            duration_sec=nop.duration_sec,
            summary=(
                f"nop reward={nop.reward} (reason={nop.grading_summary.get('reason') if nop.grading_summary else 'unknown'})"
            ),
            diagnostics=[] if nop_ok else [nop.stderr_tail or nop.stdout_tail],
            artifacts={"output_dir": str(nop.output_dir)},
        ),
        GateResult(
            gate_name="harbor_oracle_solution",
            passed=oracle.passed,
            duration_sec=oracle.duration_sec,
            summary=(
                f"oracle reward={oracle.reward} (reason={oracle.grading_summary.get('reason') if oracle.grading_summary else 'unknown'})"
            ),
            diagnostics=oracle_diags,
            artifacts={"output_dir": str(oracle.output_dir)},
        ),
    ]
    return nop, oracle, gates


def run_harbor_dual_oracle(
    task_dir: Path,
    evidence_dir: Path,
    *,
    timeout_sec: float = 600.0,
) -> tuple[HarborTrialOutcome, HarborTrialOutcome]:
    """Execute Harbor v0.25.0 native Dual-Oracle verification (`--ae SOLUTION=1` and `--ae SOLUTION=2`)."""
    s1 = run_harbor_trial(
        task_dir,
        agent="oracle",
        output_dir=evidence_dir / "harbor_oracle_s1",
        timeout_sec=timeout_sec,
        agent_env={"SOLUTION": "1"},
    )
    s2 = run_harbor_trial(
        task_dir,
        agent="oracle",
        output_dir=evidence_dir / "harbor_oracle_s2",
        timeout_sec=timeout_sec,
        agent_env={"SOLUTION": "2"},
    )
    return s1, s2


def run_harbor_check(
    task_dir: Path,
    output_path: Path,
    *,
    model: str | None = None,
    timeout_sec: float = 180.0,
) -> GateResult:
    """Invoke Harbor v0.25.0 native `harbor check <task_dir>` quality rubric verifier."""
    harbor_exe = find_harbor_executable()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [harbor_exe, "check", str(task_dir.resolve()), "-o", str(output_path.resolve())]
    if model:
        cmd.extend(["-m", model])
    t0 = time.perf_counter()
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_sec,
            check=False,
        )
        rc = proc.returncode
        out_tail = "\n".join((proc.stdout + "\n" + proc.stderr).splitlines()[-40:])
    except subprocess.TimeoutExpired:
        rc = 124
        out_tail = f"harbor check timed out after {timeout_sec}s"
    dur = round(time.perf_counter() - t0, 3)
    passed = rc == 0
    return GateResult(
        gate_name="harbor_check_rubric",
        passed=passed,
        duration_sec=dur,
        summary="harbor check PASSED" if passed else f"harbor check rc={rc}",
        diagnostics=[] if passed else [out_tail],
        artifacts={"output_path": str(output_path)},
    )
