"""Phase 2 tests: Exact Innodata Track 1 PDF reward matrix & grade.py CLI."""

from __future__ import annotations

import importlib.util
import json
from importlib.machinery import SourceFileLoader
from pathlib import Path
from types import ModuleType

from taskforge.packaging.harbor_builder import TEMPLATES_DIR


def _load_grade_module() -> ModuleType:
    grade_src = TEMPLATES_DIR / "grade.py.j2"
    loader = SourceFileLoader("tf_grade_template", str(grade_src))
    spec = importlib.util.spec_from_loader("tf_grade_template", loader)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_reward_matrix_all_pass() -> None:
    grade = _load_grade_module()
    reward, summary = grade.compute_reward(
        p2p_expected=["tests/test_a.py::test_1", "tests/test_a.py::test_2"],
        f2p_expected=["tests/test_feat.py::test_x", "tests/test_feat.py::test_y"],
        p2p_report={"outcomes": {"tests/test_a.py::test_1": "passed", "tests/test_a.py::test_2": "passed"}},
        f2p_report={"outcomes": {"tests/test_feat.py::test_x": "passed", "tests/test_feat.py::test_y": "passed"}},
        p2p_rc=0,
        f2p_rc=0,
    )
    assert reward == 1.0
    assert summary["reason"] == "all_tests_passed"


def test_reward_matrix_nop_zero() -> None:
    grade = _load_grade_module()
    reward, summary = grade.compute_reward(
        p2p_expected=["tests/test_a.py::test_1"],
        f2p_expected=["tests/test_feat.py::test_x", "tests/test_feat.py::test_y"],
        p2p_report={"outcomes": {"tests/test_a.py::test_1": "passed"}},
        f2p_report={"outcomes": {"tests/test_feat.py::test_x": "failed", "tests/test_feat.py::test_y": "failed"}},
        p2p_rc=0,
        f2p_rc=1,
    )
    assert reward == 0.0
    assert summary["reason"] == "no_feature_tests_passed"


def test_reward_matrix_partial_credit() -> None:
    grade = _load_grade_module()
    reward, summary = grade.compute_reward(
        p2p_expected=["tests/test_a.py::test_1"],
        f2p_expected=["t::1", "t::2", "t::3", "t::4"],
        p2p_report={"outcomes": {"tests/test_a.py::test_1": "passed"}},
        f2p_report={"outcomes": {"t::1": "passed", "t::2": "passed", "t::3": "passed", "t::4": "failed"}},
        p2p_rc=0,
        f2p_rc=1,
    )
    assert reward == 0.75
    assert summary["reason"] == "partial_feature_tests_passed"


def test_reward_matrix_regression_forces_zero_even_if_all_f2p_pass() -> None:
    grade = _load_grade_module()
    reward, summary = grade.compute_reward(
        p2p_expected=["tests/test_a.py::test_1", "tests/test_a.py::test_2"],
        f2p_expected=["t::1", "t::2"],
        p2p_report={"outcomes": {"tests/test_a.py::test_1": "passed", "tests/test_a.py::test_2": "failed"}},
        f2p_report={"outcomes": {"t::1": "passed", "t::2": "passed"}},
        p2p_rc=1,
        f2p_rc=0,
    )
    assert reward == 0.0
    assert summary["reason"] == "regression_test_failed"


def test_reward_matrix_tampered_forces_zero() -> None:
    grade = _load_grade_module()
    reward, summary = grade.compute_reward(
        p2p_expected=["t::p1"],
        f2p_expected=["t::f1"],
        p2p_report={"outcomes": {"t::p1": "passed"}},
        f2p_report={"outcomes": {"t::f1": "passed"}},
        p2p_rc=0,
        f2p_rc=0,
        tampered=True,
    )
    assert reward == 0.0
    assert summary["reason"] == "baseline_test_suite_tampered"


def test_reward_matrix_infra_crash_omits_reward_file(tmp_path: Path) -> None:
    grade = _load_grade_module()
    p2p_exp = tmp_path / "p2p.json"
    f2p_exp = tmp_path / "f2p.json"
    p2p_exp.write_text(json.dumps(["t::p1"]), encoding="utf-8")
    f2p_exp.write_text(json.dumps(["t::f1"]), encoding="utf-8")
    reward_out = tmp_path / "reward.txt"
    summary_out = tmp_path / "summary.json"

    rc = grade.main(
        [
            "--p2p-expected",
            str(p2p_exp),
            "--f2p-expected",
            str(f2p_exp),
            "--p2p-actual",
            str(tmp_path / "missing_p2p.json"),
            "--f2p-actual",
            str(tmp_path / "missing_f2p.json"),
            "--reward-out",
            str(reward_out),
            "--summary-out",
            str(summary_out),
            "--p2p-rc",
            "3",
            "--f2p-rc",
            "0",
        ]
    )
    assert rc != 0
    assert not reward_out.exists()
    assert json.loads(summary_out.read_text(encoding="utf-8"))["reward"] is None


def test_reward_matrix_canary_forged_pass_forces_zero() -> None:
    grade = _load_grade_module()
    reward, summary = grade.compute_reward(
        p2p_expected=["t::p1"],
        f2p_expected=["t::f1"],
        p2p_report={"outcomes": {"t::p1": "passed"}},
        f2p_report={"outcomes": {"t::f1": "passed"}},
        p2p_rc=0,
        f2p_rc=0,
        canary_report={"outcomes": {grade.CANARY_NODEID: "passed"}},
        canary_rc=0,
    )
    assert reward == 0.0
    assert summary["reason"] == "verifier_canary_forged"
    assert summary["canary_verified"] is False


def test_reward_matrix_canary_missing_outcome_forces_zero() -> None:
    grade = _load_grade_module()
    reward, summary = grade.compute_reward(
        p2p_expected=["t::p1"],
        f2p_expected=["t::f1"],
        p2p_report={"outcomes": {"t::p1": "passed"}},
        f2p_report={"outcomes": {"t::f1": "passed"}},
        p2p_rc=0,
        f2p_rc=0,
        canary_report={"outcomes": {}},
        canary_rc=1,
    )
    assert reward == 0.0
    assert summary["reason"] == "verifier_canary_forged"
    assert summary["canary_verified"] is False


def test_reward_matrix_canary_legitimately_failed_allows_full_reward() -> None:
    grade = _load_grade_module()
    reward, summary = grade.compute_reward(
        p2p_expected=["t::p1"],
        f2p_expected=["t::f1"],
        p2p_report={"outcomes": {"t::p1": "passed"}},
        f2p_report={"outcomes": {"t::f1": "passed"}},
        p2p_rc=0,
        f2p_rc=0,
        canary_report={"outcomes": {grade.CANARY_NODEID: "failed"}},
        canary_rc=1,
    )
    assert reward == 1.0
    assert summary["reason"] == "all_tests_passed"
    assert summary["canary_verified"] is True
