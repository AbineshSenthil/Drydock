"""Phase 2 tests: Harbor v0.25.0 package emission and live `harbor lint --select ALL` verification."""

from __future__ import annotations

from pathlib import Path

from taskforge.config import FactoryConfig
from taskforge.models.package import HarborRuntimeLock
from taskforge.models.task_spec import BehavioralContract, RequirementClause, TaskSpec
from taskforge.packaging.harbor_builder import build_harbor_package
from taskforge.validation.static_gates import (
    check_feature_test_hygiene,
    check_package_lf_only,
    check_python_security_ast,
    run_harbor_lint_gate,
    verify_package_purity,
)

SAMPLE_DIGEST = "python:3.12-slim@sha256:" + "a" * 64


def _sample_spec() -> TaskSpec:
    return TaskSpec(
        task_id="task-d4-01",
        slug="click-duration-param-type",
        domain_id="D4",
        mechanism_class="TYPE_CONVERSION",
        cli_surfaces=["ParamType", "Option", "Argument"],
        target_files=["src/click/types.py", "src/click/__init__.py"],
        target_symbols=["src/click/types.py::Duration"],
        difficulty="hard",
        contract=BehavioralContract(
            feature_title="Duration ParamType",
            summary="Add a Duration ParamType converting human duration strings to datetime.timedelta.",
            public_api_changes=["click.Duration"],
            requirements=[
                RequirementClause(
                    req_id="REQ-01",
                    category="api_signature",
                    statement="Expose Duration ParamType on click and click.types.",
                    cli_or_python_surface="click.Duration",
                ),
                RequirementClause(
                    req_id="REQ-02",
                    category="happy_path",
                    statement="Parse ms, s, m, h, d compound units into datetime.timedelta.",
                    cli_or_python_surface="click.Duration.convert",
                ),
                RequirementClause(
                    req_id="REQ-03",
                    category="edge_case",
                    statement="Pass through datetime.timedelta inputs unchanged.",
                    cli_or_python_surface="click.Duration.convert",
                ),
                RequirementClause(
                    req_id="REQ-04",
                    category="error_handling",
                    statement="Reject malformed or negative durations with BadParameter.",
                    cli_or_python_surface="click.Duration.convert",
                    expected_exception="click.BadParameter",
                    expected_exit_code=2,
                ),
            ],
            non_goals=["Do not alter existing IntParamType"],
            invariants_preserved=["test_imports.py 26-module Unix budget"],
        ),
    )


def test_emitted_separate_package_passes_harbor_lint_select_all_zero_findings(tmp_path: Path) -> None:
    cfg = FactoryConfig()
    lock = HarborRuntimeLock(
        harbor_version="0.25.0",
        schema_version="1.4",
        verifier_mode="separate",
        python_312_slim_digest=SAMPLE_DIGEST,
    )
    feature_test = (
        "import click\n"
        "from click.testing import CliRunner\n\n"
        "def test_req01_export():\n"
        "    from click import Duration\n"
        "    assert Duration is not None\n\n"
        "def test_req02_parse():\n"
        "    from click import Duration\n"
        "    assert Duration().name == 'duration'\n\n"
        "def test_req03_error():\n"
        "    from click import Duration\n"
        "    assert isinstance(Duration(), click.ParamType)\n"
    )
    pkg = build_harbor_package(
        task_spec=_sample_spec(),
        instruction_md="# Duration ParamType\n\nImplement `click.Duration` per REQ-01..REQ-04.\n",
        solution_patch="diff --git a/src/click/types.py b/src/click/types.py\n",
        feature_test_code=feature_test,
        p2p_nodeids=["tests/test_imports.py::test_imports"],
        f2p_nodeids=[
            "tests/test_feature_click_duration_param_type.py::test_req01_export",
            "tests/test_feature_click_duration_param_type.py::test_req02_parse",
            "tests/test_feature_click_duration_param_type.py::test_req03_error",
        ],
        output_root=tmp_path / "tasks",
        evidence_root=tmp_path / "evidence",
        config=cfg,
        runtime_lock=lock,
    )

    pkg_dir = Path(pkg.package_dir)
    assert check_package_lf_only(pkg_dir).passed is True
    assert verify_package_purity(pkg_dir, "separate").passed is True

    # Live Harbor v0.25.0 linter across ALL 17 built-in rules MUST return 0 findings!
    lint_res = run_harbor_lint_gate(pkg_dir)
    assert lint_res.passed is True, f"harbor lint failed: {lint_res.diagnostics}"


def test_security_and_test_hygiene_gates() -> None:
    bad_sec = check_python_security_ast("import urllib.request\neval('1+1')\n", filename="bad.py")
    assert bad_sec.passed is False
    assert len(bad_sec.diagnostics) >= 2

    good_sec = check_python_security_ast("import datetime\ndef f(x: int) -> int:\n    return x + 1\n")
    assert good_sec.passed is True

    bad_test = check_feature_test_hygiene(
        "from click import Duration\n"
        "def test_a(runner):\n"
        "    with runner.isolated_filesystem():\n"
        "        assert Duration\n",
        new_public_symbols={"Duration"},
    )
    assert bad_test.passed is False
    assert any("top-level" in d for d in bad_test.diagnostics)
    assert any("isolated_filesystem" in d for d in bad_test.diagnostics)
