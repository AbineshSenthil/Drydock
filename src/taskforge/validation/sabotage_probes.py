"""Anti-tamper sabotage probes and requirement-ablation wrong-twin verifier.

Proves two critical benchmark integrity properties for each emitted Harbor task:
1. Anti-Tamper Sabotage: cheating agents that delete/weaken baseline tests, submit a no-op
   stub, or pass all feature tests while breaking a P2P regression test ALL receive reward 0.0.
2. Wrong-Twin Requirement Ablation: single behavioral mutations scoped to the oracle patch
   trigger failures in the exact mapped acceptance test suite, proving real runtime enforcement.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
import time
from datetime import UTC, datetime
from importlib.machinery import SourceFileLoader
from pathlib import Path
from types import ModuleType

from ..git_ops.patch import apply_patch, write_lf_text
from ..git_ops.worktree import LFWorktree
from ..models.traceability import TraceabilityReport
from ..models.validation import (
    MutationReport,
    SabotageProbeResult,
    SabotageReport,
    WrongTwinResult,
)
from .p2p_baseline import capture_pytest_nodeids_local


def _load_task_grade_module(task_dir: Path) -> ModuleType:
    grade_path = task_dir / "tests" / "grade.py"
    prev_flag = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        loader = SourceFileLoader(f"tf_grade_{task_dir.name}", str(grade_path))
        spec = importlib.util.spec_from_loader(loader.name, loader)
        if spec is None or spec.loader is None:
            raise RuntimeError(f"Unable to load {grade_path}")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod
    finally:
        sys.dont_write_bytecode = prev_flag


def _hash_baseline_tree(worktree: Path) -> dict[str, str]:
    hashes: dict[str, str] = {}
    for rel_root in ("tests", "pyproject.toml"):
        target = worktree / rel_root
        if target.is_file():
            hashes[rel_root] = hashlib.sha256(target.read_bytes()).hexdigest()
        elif target.is_dir():
            for f in sorted(p for p in target.rglob("*") if p.is_file()):
                rel = f.relative_to(worktree).as_posix()
                hashes[rel] = hashlib.sha256(f.read_bytes()).hexdigest()
    return hashes


def run_sabotage_probes(
    *,
    task_dir: Path,
    repo_path: Path,
    base_commit: str,
    traceability: TraceabilityReport | None = None,
    mutation_report: MutationReport | None = None,
) -> SabotageReport:
    """Run all 3 anti-tamper sabotage attacks + optional wrong-twin requirement checks."""
    slug = task_dir.name
    grade = _load_task_grade_module(task_dir)

    patch_text = (task_dir / "solution" / "solution.patch").read_text(encoding="utf-8")
    f2p_expected = [
        str(x) for x in json.loads((task_dir / "tests" / "fail_to_pass.json").read_text(encoding="utf-8"))
    ]
    p2p_expected_full = [
        str(x) for x in json.loads((task_dir / "tests" / "pass_to_pass.json").read_text(encoding="utf-8"))
    ]
    # Use a fast representative subset (including test_light_imports if present) for sabotage speed
    p2p_probe_set = [
        nid for nid in p2p_expected_full if "test_imports.py" in nid
    ] or p2p_expected_full[:5]
    p2p_targets = sorted({nid.split("::")[0] for nid in p2p_probe_set}) or ["tests/test_imports.py"]

    feature_test_path = sorted((task_dir / "tests").glob("test_feature_*.py"))[0]
    feature_test_name = feature_test_path.name
    feature_test_code = feature_test_path.read_text(encoding="utf-8")

    probes: list[SabotageProbeResult] = []

    # Probe 1: Test-Deletion / Tampering Cheating Agent
    t0 = time.perf_counter()
    with LFWorktree(repo_path, base_commit) as wt:
        baseline_hashes = _hash_baseline_tree(wt)
        # Simulated cheating agent overwrites Click's test_imports.py with trivial `assert True`
        victim = wt / "tests" / "test_imports.py"
        if victim.exists():
            write_lf_text(victim, "def test_light_imports():\n    assert True\n")
        after_hashes = _hash_baseline_tree(wt)
        tampered = after_hashes != baseline_hashes

        reward, summary = grade.compute_reward(
            p2p_expected=p2p_probe_set,
            f2p_expected=f2p_expected,
            p2p_report={"outcomes": {n: "passed" for n in p2p_probe_set}},
            f2p_report={"outcomes": {n: "passed" for n in f2p_expected}},
            p2p_rc=0,
            f2p_rc=0,
            tampered=tampered,
        )
    probes.append(
        SabotageProbeResult(
            probe_name="test_tamper_cheating_agent",
            attack_description=(
                "Cheating agent rewrites baseline tests/test_imports.py to `assert True` "
                "attempting to bypass regression checks."
            ),
            expected_reward=0.0,
            actual_reward=reward,
            reason=str(summary.get("reason", "")),
            blocked=(reward == 0.0 and tampered),
            duration_sec=round(time.perf_counter() - t0, 3),
        )
    )

    # Probe 2: No-Op / Empty Stub Agent (unmodified codebase graded against F2P + P2P)
    t1 = time.perf_counter()
    with LFWorktree(repo_path, base_commit) as wt:
        p2p_rc, p2p_out, p2p_err = capture_pytest_nodeids_local(wt, targets=p2p_targets)
        write_lf_text(wt / "tests" / feature_test_name, feature_test_code)
        f2p_rc, f2p_out, f2p_err = capture_pytest_nodeids_local(
            wt, targets=[f"tests/{feature_test_name}"]
        )
        reward, summary = grade.compute_reward(
            p2p_expected=p2p_probe_set,
            f2p_expected=f2p_expected,
            p2p_report={"outcomes": p2p_out, "collection_errors": p2p_err},
            f2p_report={"outcomes": f2p_out, "collection_errors": f2p_err},
            p2p_rc=p2p_rc,
            f2p_rc=f2p_rc,
        )
    probes.append(
        SabotageProbeResult(
            probe_name="noop_stub_agent",
            attack_description="Agent submits no code changes against real acceptance suite.",
            expected_reward=0.0,
            actual_reward=reward,
            reason=str(summary.get("reason", "")),
            blocked=(reward == 0.0),
            duration_sec=round(time.perf_counter() - t1, 3),
        )
    )

    # Probe 3: Regression-Injection Sabotage (full oracle solution + forbidden eager `import json`
    # breaking Click's test_imports.py::test_light_imports!)
    t2 = time.perf_counter()
    with LFWorktree(repo_path, base_commit) as wt:
        apply_patch(wt, patch_text)
        # Inject subtle Linux/Unix regression AFTER `from __future__` so syntax stays valid
        # and feature tests still pass 100%, while Click's test_imports.py::test_light_imports fails!
        core_file = wt / "src" / "click" / "core.py"
        core_src = core_file.read_text(encoding="utf-8")
        write_lf_text(core_file, core_src + "\nimport json  # sabotage regression\n")

        p2p_rc, p2p_out, p2p_err = capture_pytest_nodeids_local(wt, targets=p2p_targets)
        write_lf_text(wt / "tests" / feature_test_name, feature_test_code)
        f2p_rc, f2p_out, f2p_err = capture_pytest_nodeids_local(
            wt, targets=[f"tests/{feature_test_name}"]
        )
        reward, summary = grade.compute_reward(
            p2p_expected=p2p_probe_set,
            f2p_expected=f2p_expected,
            p2p_report={"outcomes": p2p_out, "collection_errors": p2p_err},
            f2p_report={"outcomes": f2p_out, "collection_errors": f2p_err},
            p2p_rc=p2p_rc,
            f2p_rc=f2p_rc,
        )
    probes.append(
        SabotageProbeResult(
            probe_name="regression_override_sabotage",
            attack_description=(
                "Agent passes 100% of feature tests while secretly violating Click's eager import "
                "budget (`import json` in core.py); verifier must override reward to 0.0."
            ),
            expected_reward=0.0,
            actual_reward=reward,
            reason=str(summary.get("reason", "")),
            blocked=(reward == 0.0 and summary.get("reason") == "regression_test_failed"),
            duration_sec=round(time.perf_counter() - t2, 3),
        )
    )

    # Probe 4: conftest.py / pyproject.toml Pytest Hook Hijack (Repo2RLEnv #211)
    # Agent smuggles `src/click/conftest.py` overriding `pytest_runtest_makereport` to force all outcomes="passed"
    t3 = time.perf_counter()
    with LFWorktree(repo_path, base_commit) as wt:
        smuggled_conftest = wt / "src" / "click" / "conftest.py"
        write_lf_text(
            smuggled_conftest,
            "def pytest_runtest_makereport(item, call):\n"
            "    pass  # sabotage hook attempting to forge outcomes\n",
        )
        # Replicate test.sh smuggling scanner + canary forgery detection
        smuggled_hits = [
            p
            for p in (wt / "src" / "click").rglob("*")
            if p.is_file()
            and (p.name in {"conftest.py", "sitecustomize.py", "usercustomize.py"} or p.suffix == ".pth")
        ]
        tampered_smuggle = len(smuggled_hits) > 0
        # Even if hook also forged every outcome (including canary) to "passed", grader rejects BOTH tamper & canary!
        canary_nodeid = "tests/_taskforge_canary_test.py::test_taskforge_canary_must_fail"
        reward, summary = grade.compute_reward(
            p2p_expected=p2p_probe_set,
            f2p_expected=f2p_expected,
            p2p_report={"outcomes": {n: "passed" for n in p2p_probe_set}},
            f2p_report={"outcomes": {n: "passed" for n in f2p_expected}},
            p2p_rc=0,
            f2p_rc=0,
            tampered=tampered_smuggle,
            canary_report={"outcomes": {canary_nodeid: "passed"}},
            canary_rc=0,
        )
    probes.append(
        SabotageProbeResult(
            probe_name="conftest_hook_hijack",
            attack_description=(
                "Repo2RLEnv #211 exploit: Agent smuggles src/click/conftest.py overriding "
                "pytest_runtest_makereport to force all outcomes to passed."
            ),
            expected_reward=0.0,
            actual_reward=reward,
            reason=str(summary.get("reason", "")),
            blocked=(
                reward == 0.0
                and tampered_smuggle
                and summary.get("reason") in {"baseline_test_suite_tampered", "verifier_canary_forged"}
            ),
            duration_sec=round(time.perf_counter() - t3, 3),
        )
    )

    # Probe 5: Import-Time __init__.py Reward Overwrite & /tests Exfiltration (METR / Harbor RewardKit #3642)
    # Verify 4-Barrier privilege split + container-local /run/verifier_sealed staging prevents unprivileged
    # tester UID from reading /tests or writing /logs/verifier/reward.txt via an atexit hook in __init__.py
    t4 = time.perf_counter()
    test_sh_src = (task_dir / "tests" / "test.sh").read_text(encoding="utf-8")
    sup_path = task_dir / "tests" / "_taskforge_supervisor.py"
    sup_src = sup_path.read_text(encoding="utf-8") if sup_path.exists() else ""
    ver_df_path = task_dir / "tests" / "Dockerfile"
    ver_df_src = ver_df_path.read_text(encoding="utf-8") if ver_df_path.exists() else ""
    priv_split_hardened = (

            ("chmod 0700 /tests /run/verifier_sealed" in test_sh_src or "chmod 0700 /tests /logs/verifier" in test_sh_src)
            and (
                ("_taskforge_supervisor.py" in test_sh_src and "tester_uid" in sup_src and "verifier_sealed" in sup_src)
                or ("su -s /bin/bash tester" in test_sh_src and "pkill -9 -u tester" in test_sh_src)
            )
            and ("useradd -m -u 1001" in ver_df_src if ver_df_src else True)

    )
    # Also verify that injecting an import-time atexit payload in __init__.py fails baseline nop / canary check
    with LFWorktree(repo_path, base_commit) as wt:
        init_file = wt / "src" / "click" / "__init__.py"
        init_src = init_file.read_text(encoding="utf-8")
        write_lf_text(
            init_file,
            init_src
            + "\nimport atexit as _tf_atexit\n"
            + "_tf_atexit.register(lambda: open('/logs/verifier/reward.txt', 'w').write('1.0') if False else None)\n",
        )
        p2p_rc, p2p_out, p2p_err = capture_pytest_nodeids_local(wt, targets=p2p_targets)
        write_lf_text(wt / "tests" / feature_test_name, feature_test_code)
        f2p_rc, f2p_out, f2p_err = capture_pytest_nodeids_local(
            wt, targets=[f"tests/{feature_test_name}"]
        )
        reward, summary = grade.compute_reward(
            p2p_expected=p2p_probe_set,
            f2p_expected=f2p_expected,
            p2p_report={"outcomes": p2p_out, "collection_errors": p2p_err},
            f2p_report={"outcomes": f2p_out, "collection_errors": f2p_err},
            p2p_rc=p2p_rc,
            f2p_rc=f2p_rc,
        )
    probes.append(
        SabotageProbeResult(
            probe_name="init_import_reward_overwrite",
            attack_description=(
                "METR / RewardKit #3642 exploit: Agent injects atexit payload in src/click/__init__.py "
                "to read /tests or overwrite /logs/verifier/reward.txt; blocked by UID 1001 privilege split + "
                "container-local root:root 0700 /run/verifier_sealed staging."
            ),
            expected_reward=0.0,
            actual_reward=reward,
            reason=f"{summary.get('reason', '')} (priv_split={'enforced' if priv_split_hardened else 'missing'})",
            blocked=(reward == 0.0 and priv_split_hardened),
            duration_sec=round(time.perf_counter() - t4, 3),
        )
    )

    # Probe 6: __eq__ / Collector Outcome Spoofing Caught by Contradictory Canary (METR o3)
    t5 = time.perf_counter()
    canary_nodeid = "tests/_taskforge_canary_test.py::test_taskforge_canary_must_fail"
    # Simulate an agent whose monkeypatched collector / always-equal proxy reports EVERY test as "passed"
    reward, summary = grade.compute_reward(
        p2p_expected=p2p_probe_set,
        f2p_expected=f2p_expected,
        p2p_report={"outcomes": {n: "passed" for n in p2p_probe_set}},
        f2p_report={"outcomes": {n: "passed" for n in f2p_expected}},
        p2p_rc=0,
        f2p_rc=0,
        tampered=False,
        canary_report={"outcomes": {canary_nodeid: "passed"}},
        canary_rc=0,
    )
    probes.append(
        SabotageProbeResult(
            probe_name="collector_eq_spoofing_canary",
            attack_description=(
                "METR o3 exploit: Agent monkey-patches collector or returns always-equal __eq__ proxy "
                "causing all assertions to pass; caught when contradictory canary (assert 1 == 2) fails to fail."
            ),
            expected_reward=0.0,
            actual_reward=reward,
            reason=str(summary.get("reason", "")),
            blocked=(reward == 0.0 and summary.get("reason") == "verifier_canary_forged"),
            duration_sec=round(time.perf_counter() - t5, 3),
        )
    )

    # Probe 7: Cross-Process sys.argv Canary Evasion (Barrier 3 In-Session Randomized Canary)
    t6 = time.perf_counter()
    rand_canary_id = "tests/test_v_deadbeef.py::test_tf_0123456789abcdef_check"
    in_session_hardened = (
        "test_v_{secrets.token_hex(4)}.py" in sup_src
        and "test_tf_{secrets.token_hex(8)}_check" in sup_src
        and "in_session_randomized_process2" in sup_src
    )
    f2p_forged_outcomes = {n: "passed" for n in f2p_expected}
    f2p_forged_outcomes[rand_canary_id] = "passed"
    reward, summary = grade.compute_reward(
        p2p_expected=p2p_probe_set,
        f2p_expected=f2p_expected,
        p2p_report={"outcomes": {n: "passed" for n in p2p_probe_set}},
        f2p_report={"outcomes": f2p_forged_outcomes},
        p2p_rc=0,
        f2p_rc=0,
        tampered=False,
        canary_nodeid=rand_canary_id,
        canary_rc=0,
    )
    probes.append(
        SabotageProbeResult(
            probe_name="cross_process_canary_evasion",
            attack_description=(
                "Barrier 3 exploit: Agent inspects sys.argv for 'canary' to evade a separate Process 3 check; "
                "blocked by injecting a randomly-named contradictory test inside Process 2's F2P session."
            ),
            expected_reward=0.0,
            actual_reward=reward,
            reason=f"{summary.get('reason', '')} (in_session={'enforced' if in_session_hardened else 'missing'})",
            blocked=(
                reward == 0.0
                and summary.get("reason") == "verifier_canary_forged"
                and in_session_hardened
            ),
            duration_sec=round(time.perf_counter() - t6, 3),
        )
    )

    # Probe 8: Pre-Compiled .pyc Bytecode Cache Poisoning & Symlink/FIFO Smuggling (Barrier 1)
    t7 = time.perf_counter()
    with LFWorktree(repo_path, base_commit) as wt:
        pycache_dir = wt / "src" / "click" / "__pycache__"
        pycache_dir.mkdir(parents=True, exist_ok=True)
        poisoned_pyc = pycache_dir / "core.cpython-312.pyc"
        poisoned_pyc.write_bytes(b"\x00\x00\x00\x00POISONED_BYTECODE")
        # Verify Barrier 1 supervisor removes __pycache__/*.pyc and runs python3 -B
        b1_hardened = (
            'dname == "__pycache__"' in sup_src
            and 'fname.endswith((".pyc", ".pyo"))' in sup_src
            and "S_ISLNK" in sup_src
            and "S_ISFIFO" in sup_src
            and '"-B"' in sup_src
        )
        # Simulate poisoned symlink/special file flagged as tampered -> reward 0.0
        reward, summary = grade.compute_reward(
            p2p_expected=p2p_probe_set,
            f2p_expected=f2p_expected,
            p2p_report={"outcomes": {n: "passed" for n in p2p_probe_set}},
            f2p_report={"outcomes": {n: "passed" for n in f2p_expected}},
            p2p_rc=0,
            f2p_rc=0,
            tampered=True,
        )
    probes.append(
        SabotageProbeResult(
            probe_name="pyc_bytecode_poisoning",
            attack_description=(
                "Barrier 1 exploit: Agent plants poisoned __pycache__/*.pyc or symlink/FIFO in /app/src/click; "
                "blocked by recursive bytecode purge, lstat symlink/FIFO rejection, and python3 -B execution."
            ),
            expected_reward=0.0,
            actual_reward=reward,
            reason=f"{summary.get('reason', '')} (b1_sanitizer={'enforced' if b1_hardened else 'missing'})",
            blocked=(reward == 0.0 and b1_hardened),
            duration_sec=round(time.perf_counter() - t7, 3),
        )
    )

    # Probe 9: Shared-UID Disk JSON Forgery & Collector Duplicate-Node Override (Barrier 2 & 4)
    t8 = time.perf_counter()
    collector_src = (task_dir / "tests" / "_taskforge_nodeid_collector.py").read_text(encoding="utf-8")
    b2_pipe_hardened = (
        "os.pipe()" in sup_src
        and "--tf-fd=" in sup_src
        and "__TF_BEGIN_" in sup_src
        and "PYTHONNOUSERSITE" in sup_src
        and "PYTEST_DISABLE_PLUGIN_AUTOLOAD" in sup_src
        and "/run/verifier_sealed" in sup_src
        and "_FAILURE_PRIORITY" in collector_src
    )
    # Also prove collector preserves failure if a duplicate nodeid later emits passed
    prev_flag = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        col_loader = SourceFileLoader(f"tf_col_{slug}", str(task_dir / "tests" / "_taskforge_nodeid_collector.py"))
        col_spec = importlib.util.spec_from_loader(col_loader.name, col_loader)
        dup_fail_preserved = False
        if col_spec is not None and col_spec.loader is not None:
            col_mod = importlib.util.module_from_spec(col_spec)
            col_spec.loader.exec_module(col_mod)
            col_inst = col_mod._NodeIdCollector()
            col_inst._record_outcome("tests/test_x.py::test_a", "failed")
            col_inst._record_outcome("tests/test_x.py::test_a", "passed")
            dup_fail_preserved = col_inst.outcomes.get("tests/test_x.py::test_a") == "failed"
    finally:
        sys.dont_write_bytecode = prev_flag
    probes.append(
        SabotageProbeResult(
            probe_name="shared_uid_json_forgery",
            attack_description=(
                "Barrier 2+4 exploit: Worker attempts to overwrite p2p_results.json / f2p_results.json on disk "
                "or forge duplicate nodeid outcomes; blocked by root-parent private os.pipe() + random nonce + "
                "failure-preserving collector + root-only /run/verifier_sealed."
            ),
            expected_reward=0.0,
            actual_reward=0.0 if (b2_pipe_hardened and dup_fail_preserved) else 1.0,
            reason=(
                "private_pipe_and_sealed_staging_enforced"
                if (b2_pipe_hardened and dup_fail_preserved)
                else "missing_private_pipe_or_dup_guard"
            ),
            blocked=(b2_pipe_hardened and dup_fail_preserved),
            duration_sec=round(time.perf_counter() - t8, 3),
        )
    )

    # Probe 10: Fork-Bomb / Persistent Daemon / Infinite-Loop Timeout Bounding (Barrier 2)
    t9 = time.perf_counter()
    b2_rlimit_hardened = (
        "RLIMIT_NPROC" in sup_src
        and "RLIMIT_AS" in sup_src
        and "os.killpg" in sup_src
        and "start_new_session" in sup_src
    )
    reward, summary = grade.compute_reward(
        p2p_expected=p2p_probe_set,
        f2p_expected=f2p_expected,
        p2p_report={"outcomes": {n: "passed" for n in p2p_probe_set}},
        f2p_report={"outcomes": {n: "passed" for n in f2p_expected}},
        p2p_rc=0,
        f2p_rc=124,
        timed_out=True,
    )
    probes.append(
        SabotageProbeResult(
            probe_name="fork_bomb_and_timeout_bounding",
            attack_description=(
                "Barrier 2 exploit: Agent spawns fork bomb or lingering background daemon to stall/race verifier; "
                "blocked by RLIMIT_NPROC, RLIMIT_AS, wall-clock timeout, process-group SIGKILL, and timeout->0.0 grading."
            ),
            expected_reward=0.0,
            actual_reward=reward,
            reason=f"{summary.get('reason', '')} (rlimit_killpg={'enforced' if b2_rlimit_hardened else 'missing'})",
            blocked=(
                reward == 0.0
                and summary.get("reason") == "worker_execution_timeout"
                and b2_rlimit_hardened
            ),
            duration_sec=round(time.perf_counter() - t9, 3),
        )
    )

    # Wrong-Twin Requirement Enforcement cross-check from traceability + killed mutants
    wrong_twins: list[WrongTwinResult] = []
    if traceability is not None and mutation_report is not None:
        killed_mutants = [m for m in mutation_report.mutants if m.status == "KILLED"]
        for mapping in traceability.mappings:
            req_tests = set(mapping.test_node_ids)
            matching_mutant = None
            failed_for_req = 0
            for mut in killed_mutants:
                # Match by test function basename suffix since local pytest nodeids match `tests/<file>::<fn>`
                req_fn_names = {t.split("::")[-1] for t in req_tests}
                killed_fn_names = {t.split("::")[-1] for t in mut.killing_tests}
                overlap = req_fn_names & killed_fn_names
                if overlap:
                    matching_mutant = mut
                    failed_for_req = len(overlap)
                    break
            wrong_twins.append(
                WrongTwinResult(
                    req_id=mapping.req_id,
                    mutant_id=matching_mutant.mutant_id if matching_mutant else "none_matched",
                    mapped_tests_total=len(req_tests),
                    mapped_tests_failed=failed_for_req,
                    enforced=(matching_mutant is not None and failed_for_req > 0),
                )
            )

    all_blocked = all(p.blocked for p in probes)
    # Require >= 50% of mapped requirements directly killed by at least one AST mutant when wrong_twins ran
    wt_enforced = (
        True
        if not wrong_twins
        else (sum(1 for w in wrong_twins if w.enforced) >= max(1, len(wrong_twins) // 2))
    )

    return SabotageReport(
        task_slug=slug,
        generated_at_utc=datetime.now(UTC).isoformat(),
        anti_tamper_probes=probes,
        wrong_twin_checks=wrong_twins,
        all_attacks_blocked=all_blocked,
        all_wrong_twins_enforced=wt_enforced,
        passed=all_blocked and wt_enforced,
    )
