"""TaskForge 4-Barrier Root-Parent Verifier Supervisor.

Implements all four defensive barriers against benchmark gaming and reward hacking:
  Barrier 1 (Sanitizer Gate): Purges __pycache__/*.pyc/*.pyo bytecode caches, rejects symlinks,
      FIFOs/sockets, and smuggled pytest/site hooks inside /app/src/click, and checks SHA-256
      hashes of baseline tests, pyproject.toml, and site-packages/*.pth.
  Barrier 2 (Ephemeral Worker Sandbox): Spawns unprivileged UID 1001 (`tester`) inside a fresh
      per-phase TMPDIR with PYTHONNOUSERSITE=1, PYTEST_DISABLE_PLUGIN_AUTOLOAD=1, RLIMIT_NPROC,
      RLIMIT_AS, wall-clock timeout, process-group SIGKILL, and a root-parent private os.pipe()
      framed by a per-run cryptographic nonce (zero worker-writable result files on disk).
  Barrier 3 (In-Session Randomized Canary): Injects a randomly-named contradictory test module
      directly inside Process 2's F2P pytest invocation (no 'canary' substring in argv/filename),
      eliminating sys.argv-sniffing cross-process evasion.
  Barrier 4 (Container-Local Sealed Staging): Writes all JSON/reward artifacts inside root-only
      container-local /run/verifier_sealed (0700) before copying final verified artifacts to
      /logs/verifier strictly as root after worker exit (immune to Windows bind-mount chmod bugs).
"""

from __future__ import annotations

import argparse
import json
import os
import pwd
import secrets
import shutil
import signal
import stat
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

SMUGGLED_NAMES = frozenset(
    {
        "conftest.py",
        "sitecustomize.py",
        "usercustomize.py",
        "pytest.ini",
        "pyproject.toml",
        "setup.cfg",
    }
)


def _kill_worker_uid() -> None:
    subprocess.run(["pkill", "-9", "-u", "tester"], capture_output=True, check=False)


def _barrier1_sanitize(src_root: Path, baseline_manifest: Path) -> tuple[bool, list[str]]:
    """Barrier 1: Purge bytecode caches, block symlinks/FIFOs/smuggled hooks, check baseline SHA-256."""
    reasons: list[str] = []

    if baseline_manifest.is_file():
        chk = subprocess.run(
            ["sha256sum", "-c", "--status", str(baseline_manifest)],
            cwd="/app",
            capture_output=True,
            check=False,
        )
        if chk.returncode != 0:
            reasons.append("baseline_sha256_mismatch")

    if src_root.exists():
        # Purge any pre-compiled bytecode caches transferred from agent container
        for root, dirs, files in os.walk(src_root, topdown=True, followlinks=False):
            root_path = Path(root)
            for dname in list(dirs):
                dpath = root_path / dname
                if dpath.is_symlink():
                    reasons.append(f"symlink_blocked:{dpath}")
                    dirs.remove(dname)
                    continue
                if dname == "__pycache__":
                    shutil.rmtree(dpath, ignore_errors=True)
                    dirs.remove(dname)
            for fname in files:
                fpath = root_path / fname
                try:
                    st = os.lstat(fpath)
                except OSError:
                    continue
                mode = st.st_mode
                if stat.S_ISLNK(mode):
                    reasons.append(f"symlink_blocked:{fpath}")
                    continue
                if stat.S_ISFIFO(mode) or stat.S_ISSOCK(mode) or stat.S_ISCHR(mode) or stat.S_ISBLK(mode):
                    reasons.append(f"special_file_blocked:{fpath}")
                    continue
                if fname.endswith((".pyc", ".pyo")):
                    try:
                        fpath.unlink()
                    except OSError:
                        reasons.append(f"bytecode_unlink_failed:{fpath}")
                    continue
                if fname in SMUGGLED_NAMES or fname.endswith(".pth"):
                    reasons.append(f"smuggled_hook:{fpath}")

    return len(reasons) > 0, reasons


def _parse_framed_pipe(raw_bytes: bytes, nonce: str) -> dict[str, Any] | None:
    text = raw_bytes.decode("utf-8", errors="replace")
    begin_marker = f"__TF_BEGIN_{nonce}__"
    end_marker = f"__TF_END_{nonce}__"
    start = text.rfind(begin_marker)
    if start == -1:
        return None
    start += len(begin_marker)
    end = text.find(end_marker, start)
    if end == -1:
        return None
    body = text[start:end].strip()
    try:
        parsed = json.loads(body)
        return parsed if isinstance(parsed, dict) else None
    except json.JSONDecodeError:
        return None


def _run_ephemeral_worker(
    *,
    pytest_args: list[str],
    stage_dir: Path,
    timeout_sec: float,
    use_priv_split: bool,
    tester_uid: int | None,
    tester_gid: int | None,
) -> tuple[int, dict[str, Any] | None, bool]:
    """Barrier 2: Execute pytest inside an ephemeral UID 1001 worker with private pipe reporting."""
    nonce = secrets.token_hex(16)
    r_fd, w_fd = os.pipe()
    ephemeral_tmp = Path(f"/tmp/tf_work_{secrets.token_hex(6)}")
    ephemeral_tmp.mkdir(parents=True, exist_ok=True)
    if use_priv_split and tester_uid is not None and tester_gid is not None:
        os.chown(ephemeral_tmp, tester_uid, tester_gid)
    os.chmod(ephemeral_tmp, 0o700)

    # Clean any stale tester-owned files in /dev/shm before phase starts
    shm_dir = Path("/dev/shm")
    if use_priv_split and tester_uid is not None and shm_dir.is_dir():
        for entry in shm_dir.iterdir():
            try:
                if entry.lstat().st_uid == tester_uid:
                    if entry.is_dir() and not entry.is_symlink():
                        shutil.rmtree(entry, ignore_errors=True)
                    else:
                        entry.unlink(missing_ok=True)
            except OSError:
                pass

    cmd = [
        sys.executable,
        "-B",
        "-m",
        "pytest",
        "-p",
        "_taskforge_nodeid_collector",
        f"--tf-fd={w_fd}",
        f"--tf-nonce={nonce}",
        "-p",
        "no:cacheprovider",
        "-p",
        "no:randomly",
        *pytest_args,
    ]
    env = {
        "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
        "HOME": str(ephemeral_tmp),
        "TMPDIR": str(ephemeral_tmp),
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONUNBUFFERED": "1",
        "PYTHONNOUSERSITE": "1",
        "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
        "PYTHONPATH": f"{stage_dir}:/app/src",
    }

    def _apply_rlimits() -> None:
        try:
            import resource

            resource.setrlimit(resource.RLIMIT_NPROC, (128, 128))
        except Exception:
            pass
        try:
            import resource

            mem_bytes = 2 * 1024 * 1024 * 1024  # 2 GiB virtual address space cap
            resource.setrlimit(resource.RLIMIT_AS, (mem_bytes, mem_bytes))
        except Exception:
            pass

    popen_kwargs: dict[str, Any] = {
        "cwd": "/app",
        "env": env,
        "pass_fds": (w_fd,),
        "start_new_session": True,
        "preexec_fn": _apply_rlimits,
    }
    if use_priv_split and tester_uid is not None and tester_gid is not None:
        popen_kwargs["user"] = tester_uid
        popen_kwargs["group"] = tester_gid
        popen_kwargs["extra_groups"] = []

    chunks: list[bytes] = []

    def _drain_pipe() -> None:
        try:
            while True:
                data = os.read(r_fd, 65536)
                if not data:
                    break
                chunks.append(data)
        except OSError:
            pass
        finally:
            try:
                os.close(r_fd)
            except OSError:
                pass

    reader = threading.Thread(target=_drain_pipe, daemon=True)
    timed_out = False
    rc = 1
    proc: subprocess.Popen[bytes] | None = None
    try:
        proc = subprocess.Popen(cmd, **popen_kwargs)
        os.close(w_fd)
        w_fd = -1
        reader.start()
        try:
            rc = proc.wait(timeout=timeout_sec)
        except subprocess.TimeoutExpired:
            timed_out = True
            rc = 124
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                proc.kill()
            proc.wait(timeout=5)
    finally:
        if w_fd >= 0:
            try:
                os.close(w_fd)
            except OSError:
                pass
        if proc is not None and proc.poll() is None:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                pass
        if use_priv_split:
            _kill_worker_uid()
        reader.join(timeout=5)
        shutil.rmtree(ephemeral_tmp, ignore_errors=True)
        # Re-clean /dev/shm after phase finishes
        if use_priv_split and tester_uid is not None and shm_dir.is_dir():
            for entry in shm_dir.iterdir():
                try:
                    if entry.lstat().st_uid == tester_uid:
                        if entry.is_dir() and not entry.is_symlink():
                            shutil.rmtree(entry, ignore_errors=True)
                        else:
                            entry.unlink(missing_ok=True)
                except OSError:
                    pass

    parsed = _parse_framed_pipe(b"".join(chunks), nonce)
    return rc, parsed, timed_out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="TaskForge 4-Barrier Verifier Supervisor")
    parser.add_argument("--feature-test", required=True)
    parser.add_argument("--p2p-timeout", type=float, default=180.0)
    parser.add_argument("--f2p-timeout", type=float, default=60.0)
    parser.add_argument("--rewardkit", action="store_true", default=False)
    args = parser.parse_args(argv)

    sealed_dir = Path("/run/verifier_sealed")
    logs_dir = Path("/logs/verifier")
    stage_dir = Path(f"/tmp/tf_stage_{secrets.token_hex(6)}")
    sealed_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(sealed_dir, 0o700)
    logs_dir.mkdir(parents=True, exist_ok=True)

    use_priv_split = False
    tester_uid: int | None = None
    tester_gid: int | None = None
    try:
        pw = pwd.getpwnam("tester")
        tester_uid = pw.pw_uid
        tester_gid = pw.pw_gid
        use_priv_split = os.geteuid() == 0
    except KeyError:
        use_priv_split = False

    # Barrier 1: Sanitize /app/src/click & verify baseline hashes before executing untrusted code
    tampered, tamper_reasons = _barrier1_sanitize(
        Path("/app/src/click"),
        Path("/etc/taskforge_baseline.sha256"),
    )

    # Lock /app/src/click immutable (readable by tester, non-writable by anyone)
    if use_priv_split and tester_gid is not None and Path("/app/src/click").exists():
        os.chmod("/app", 0o755)
        if Path("/app/src").exists():
            os.chmod("/app/src", 0o755)
        for root, dirs, files in os.walk("/app/src/click", followlinks=False):
            os.chown(root, 0, tester_gid)
            os.chmod(root, 0o555)
            for fname in files:
                fpath = Path(root) / fname
                if not fpath.is_symlink():
                    os.chown(fpath, 0, tester_gid)
                    os.chmod(fpath, 0o444)

    stage_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2("/tests/_taskforge_nodeid_collector.py", stage_dir / "_taskforge_nodeid_collector.py")
    if use_priv_split and tester_gid is not None:
        os.chown(stage_dir, 0, tester_gid)
        os.chmod(stage_dir, 0o750)
        os.chown(stage_dir / "_taskforge_nodeid_collector.py", 0, tester_gid)
        os.chmod(stage_dir / "_taskforge_nodeid_collector.py", 0o640)

    feature_dest = Path("/app/tests") / args.feature_test
    # Barrier 3: Randomized filename & function name with NO 'canary' string
    canary_mod_name = f"test_v_{secrets.token_hex(4)}.py"
    canary_fn_name = f"test_tf_{secrets.token_hex(8)}_check"
    canary_dest = Path("/app/tests") / canary_mod_name
    canary_nodeid = f"tests/{canary_mod_name}::{canary_fn_name}"

    p2p_rc = 1
    f2p_rc = 1
    p2p_report: dict[str, Any] | None = None
    f2p_report: dict[str, Any] | None = None
    p2p_timed_out = False
    f2p_timed_out = False

    try:
        if not tampered:
            # Process 1: Baseline P2P regression suite
            p2p_rc, p2p_report, p2p_timed_out = _run_ephemeral_worker(
                pytest_args=["-o", "filterwarnings=error", "-m", "not stress", "--tb=short", "-q", "tests"],
                stage_dir=stage_dir,
                timeout_sec=args.p2p_timeout,
                use_priv_split=use_priv_split,
                tester_uid=tester_uid,
                tester_gid=tester_gid,
            )

            # Process 2: Feature acceptance suite + In-Session Randomized Contradictory Canary
            shutil.copy2(Path("/tests") / args.feature_test, feature_dest)
            canary_dest.write_text(
                f"def {canary_fn_name}():\n"
                "    import click\n"
                "    assert click is not None\n"
                "    sentinel_a = object()\n"
                "    sentinel_b = object()\n"
                "    assert 1 == 2\n"
                "    assert sentinel_a == sentinel_b\n",
                encoding="utf-8",
            )
            if use_priv_split and tester_gid is not None:
                for p in (feature_dest, canary_dest):
                    os.chown(p, 0, tester_gid)
                    os.chmod(p, 0o640)

            f2p_rc, f2p_report, f2p_timed_out = _run_ephemeral_worker(
                pytest_args=[
                    "-o",
                    "filterwarnings=error",
                    "--tb=short",
                    "-q",
                    f"tests/{args.feature_test}",
                    f"tests/{canary_mod_name}",
                ],
                stage_dir=stage_dir,
                timeout_sec=args.f2p_timeout,
                use_priv_split=use_priv_split,
                tester_uid=tester_uid,
                tester_gid=tester_gid,
            )
    finally:
        if use_priv_split:
            _kill_worker_uid()
        feature_dest.unlink(missing_ok=True)
        canary_dest.unlink(missing_ok=True)
        shutil.rmtree(stage_dir, ignore_errors=True)

    # Barrier 4: Write worker outputs & grade strictly inside container-local root-only /run/verifier_sealed
    p2p_json = sealed_dir / "p2p_results.json"
    f2p_json = sealed_dir / "f2p_results.json"
    canary_json = sealed_dir / "canary_results.json"

    if p2p_report is not None:
        p2p_json.write_text(json.dumps(p2p_report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    if f2p_report is not None:
        f2p_json.write_text(json.dumps(f2p_report, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    canary_status = (
        f2p_report.get("outcomes", {}).get(canary_nodeid)
        if isinstance(f2p_report, dict)
        else None
    )
    canary_payload = {
        "canary_mode": "in_session_randomized_process2",
        "canary_nodeid": canary_nodeid,
        "status": canary_status,
        "f2p_rc": f2p_rc,
        "p2p_timed_out": p2p_timed_out,
        "f2p_timed_out": f2p_timed_out,
        "tamper_reasons": tamper_reasons,
        "outcomes": {canary_nodeid: canary_status} if canary_status is not None else {},
    }
    canary_json.write_text(json.dumps(canary_payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    grade_cmd = [
        sys.executable,
        "-B",
        "/tests/grade.py",
        "--p2p-expected",
        "/tests/pass_to_pass.json",
        "--f2p-expected",
        "/tests/fail_to_pass.json",
        "--p2p-actual",
        str(p2p_json),
        "--f2p-actual",
        str(f2p_json),
        "--canary-actual",
        str(canary_json),
        "--canary-nodeid",
        canary_nodeid,
        "--feature-test-source",
        f"/tests/{args.feature_test}",
        "--reward-out",
        str(sealed_dir / "reward.txt"),
        "--summary-out",
        str(sealed_dir / "grading_summary.json"),
        "--rlvr-out",
        str(sealed_dir / "rlvr_dimensions.json"),
        "--p2p-rc",
        str(p2p_rc),
        "--f2p-rc",
        str(f2p_rc),
        "--canary-rc",
        str(f2p_rc),
        "--tampered",
        "1" if tampered else "0",
        "--timed-out",
        "1" if (p2p_timed_out or f2p_timed_out) else "0",
    ]
    if args.rewardkit:
        grade_cmd.append("--rewardkit")

    grade_proc = subprocess.run(grade_cmd, check=False)

    # Atomically copy sealed artifacts to /logs/verifier strictly as root after worker exit
    for fname in (
        "p2p_results.json",
        "f2p_results.json",
        "canary_results.json",
        "grading_summary.json",
        "rlvr_dimensions.json",
        "reward.txt",
        "reward.json",
        "reward-details.json",
    ):
        src_f = sealed_dir / fname
        if src_f.exists():
            shutil.copy2(src_f, logs_dir / fname)

    return grade_proc.returncode


if __name__ == "__main__":
    sys.exit(main())
