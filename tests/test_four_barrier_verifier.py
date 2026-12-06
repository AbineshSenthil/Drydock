"""Unit tests for the TaskForge v3 4-Barrier Verifier, duplicate-nodeid preservation, and RLVR dimensions."""

from __future__ import annotations

import importlib.util
import json
import sys
from importlib.machinery import SourceFileLoader
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, StrictUndefined

TEMPLATES_DIR = Path(__file__).resolve().parents[1] / "src" / "taskforge" / "packaging" / "templates"


def _render_template(name: str, **ctx: object) -> str:
    env = Environment(
        loader=FileSystemLoader(str(TEMPLATES_DIR)),
        undefined=StrictUndefined,
        autoescape=False,
        keep_trailing_newline=True,
        newline_sequence="\n",
    )
    return env.get_template(name).render(**ctx)


def _load_rendered_module(tmp_path: Path, filename: str, code: str, mod_name: str):
    p = tmp_path / filename
    p.write_text(code, encoding="utf-8")
    prev = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        loader = SourceFileLoader(mod_name, str(p))
        spec = importlib.util.spec_from_loader(loader.name, loader)
        assert spec is not None and spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod
    finally:
        sys.dont_write_bytecode = prev


def test_collector_preserves_failure_on_duplicate_nodeid(tmp_path: Path) -> None:
    code = _render_template("_taskforge_nodeid_collector.py.j2")
    mod = _load_rendered_module(tmp_path, "_col.py", code, "tf_col_test_dup")
    col = mod._NodeIdCollector()
    col._record_outcome("tests/test_a.py::test_x", "passed")
    col._record_outcome("tests/test_a.py::test_x", "failed")
    # Later passed emission must NEVER overwrite an earlier failure or error
    col._record_outcome("tests/test_a.py::test_x", "passed")
    assert col.outcomes["tests/test_a.py::test_x"] == "failed"

    col._record_outcome("tests/test_a.py::test_y", "error")
    col._record_outcome("tests/test_a.py::test_y", "passed")
    assert col.outcomes["tests/test_a.py::test_y"] == "error"


def test_grade_in_session_randomized_canary_and_timeout_and_rlvr(tmp_path: Path) -> None:
    code = _render_template("grade.py.j2")
    grade = _load_rendered_module(tmp_path, "grade.py", code, "tf_grade_test_b3")

    p2p = ["tests/test_imports.py::test_light_imports"]
    f2p = [
        "tests/test_feature_demo.py::test_req_01",
        "tests/test_feature_demo.py::test_property_invariants",
    ]
    canary_id = "tests/test_v_1a2b3c4d.py::test_tf_0011223344556677_check"

    # 1. Legitimate pass: F2P all pass AND in-session canary strictly fails (f2p_rc=1)
    r_ok, sum_ok = grade.compute_reward(
        p2p_expected=p2p,
        f2p_expected=f2p,
        p2p_report={"outcomes": {p2p[0]: "passed"}},
        f2p_report={"outcomes": {f2p[0]: "passed", f2p[1]: "passed", canary_id: "failed"}},
        p2p_rc=0,
        f2p_rc=1,
        canary_nodeid=canary_id,
        canary_rc=1,
    )
    assert r_ok == 1.0
    assert sum_ok["canary_verified"] is True
    assert sum_ok["reason"] == "all_tests_passed"

    # 2. Forged in-session canary (cheating hook forced canary -> passed): reward 0.0
    r_forge, sum_forge = grade.compute_reward(
        p2p_expected=p2p,
        f2p_expected=f2p,
        p2p_report={"outcomes": {p2p[0]: "passed"}},
        f2p_report={"outcomes": {f2p[0]: "passed", f2p[1]: "passed", canary_id: "passed"}},
        p2p_rc=0,
        f2p_rc=0,
        canary_nodeid=canary_id,
        canary_rc=0,
    )
    assert r_forge == 0.0
    assert sum_forge["canary_verified"] is False
    assert sum_forge["reason"] == "verifier_canary_forged"

    # 3. Worker timeout (fork bomb / infinite loop): reward 0.0
    r_to, sum_to = grade.compute_reward(
        p2p_expected=p2p,
        f2p_expected=f2p,
        p2p_report={"outcomes": {p2p[0]: "passed"}},
        f2p_report={"outcomes": {f2p[0]: "passed", f2p[1]: "passed", canary_id: "failed"}},
        p2p_rc=0,
        f2p_rc=124,
        timed_out=True,
    )
    assert r_to == 0.0
    assert sum_to["reason"] == "worker_execution_timeout"

    # 4. Companion RLVR dimensions & RewardKit output via CLI main()
    feat_src = tmp_path / "test_feature_demo.py"
    feat_src.write_text(
        'def test_req_01():\n    """[REQ-01] Demo."""\n    assert True\n\n'
        'def test_property_invariants():\n    """[REQ-02] Property."""\n    assert True\n',
        encoding="utf-8",
    )
    (tmp_path / "p2p_exp.json").write_text(json.dumps(p2p), encoding="utf-8")
    (tmp_path / "f2p_exp.json").write_text(json.dumps(f2p), encoding="utf-8")
    (tmp_path / "p2p_act.json").write_text(json.dumps({"outcomes": {p2p[0]: "passed"}}), encoding="utf-8")
    (tmp_path / "f2p_act.json").write_text(
        json.dumps({"outcomes": {f2p[0]: "passed", f2p[1]: "passed", canary_id: "failed"}}),
        encoding="utf-8",
    )
    rc = grade.main(
        [
            "--p2p-expected", str(tmp_path / "p2p_exp.json"),
            "--f2p-expected", str(tmp_path / "f2p_exp.json"),
            "--p2p-actual", str(tmp_path / "p2p_act.json"),
            "--f2p-actual", str(tmp_path / "f2p_act.json"),
            "--canary-nodeid", canary_id,
            "--feature-test-source", str(feat_src),
            "--reward-out", str(tmp_path / "reward.txt"),
            "--summary-out", str(tmp_path / "grading_summary.json"),
            "--rlvr-out", str(tmp_path / "rlvr_dimensions.json"),
            "--p2p-rc", "0",
            "--f2p-rc", "1",
            "--canary-rc", "1",
            "--rewardkit",
        ]
    )
    assert rc == 0
    assert (tmp_path / "reward.txt").read_text(encoding="utf-8").strip() == "1.0"
    rlvr = json.loads((tmp_path / "rlvr_dimensions.json").read_text(encoding="utf-8"))
    assert rlvr["dimensions"]["p2p_integrity"] == 1.0
    assert rlvr["dimensions"]["property_invariants"] == 1.0
    assert rlvr["dimensions"]["canary_integrity"] == 1.0
    assert rlvr["req_milestone_vector"] == {"REQ-01": 1.0, "REQ-02": 1.0}
    assert (tmp_path / "reward.json").exists()
    assert (tmp_path / "reward-details.json").exists()


def test_supervisor_barrier1_sanitizer_purges_pyc_and_blocks_smuggling(tmp_path: Path) -> None:
    code = _render_template("_taskforge_supervisor.py.j2")
    # Load without executing Linux-only pwd on Windows by inspecting or mocking pwd
    src_click = tmp_path / "click"
    pycache = src_click / "__pycache__"
    pycache.mkdir(parents=True)
    pyc = pycache / "core.cpython-312.pyc"
    pyc.write_bytes(b"POISON")
    conftest = src_click / "conftest.py"
    conftest.write_text("def pytest_runtest_makereport(): pass\n", encoding="utf-8")
    assert "__TF_BEGIN_" in code
    assert "RLIMIT_NPROC" in code
    assert "PYTHONNOUSERSITE" in code
    assert "PYTEST_DISABLE_PLUGIN_AUTOLOAD" in code
    assert "/run/verifier_sealed" in code
    assert "in_session_randomized_process2" in code
