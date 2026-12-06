"""Phase 3 tests: Bidirectional AST traceability, spec leakage scanner, and counterfactual audit."""

from __future__ import annotations

from taskforge.models.task_spec import BehavioralContract, RequirementClause
from taskforge.models.traceability import CounterfactualFinding
from taskforge.synthesis.traceability import (
    analyze_traceability,
    scan_instruction_leakage,
)


def _contract() -> BehavioralContract:
    return BehavioralContract(
        feature_title="Duration ParamType",
        summary="Convert compound durations into timedelta.",
        public_api_changes=["click.Duration"],
        requirements=[
            RequirementClause(
                req_id="REQ-01",
                category="api_signature",
                statement="Expose click.Duration.",
                cli_or_python_surface="click.Duration",
            ),
            RequirementClause(
                req_id="REQ-02",
                category="happy_path",
                statement="Parse compound durations.",
                cli_or_python_surface="click.Duration.convert",
            ),
            RequirementClause(
                req_id="REQ-03",
                category="edge_case",
                statement="Pass timedelta through.",
                cli_or_python_surface="click.Duration.convert",
            ),
            RequirementClause(
                req_id="REQ-04",
                category="error_handling",
                statement="Raise BadParameter on invalid strings.",
                cli_or_python_surface="click.Duration.convert",
                expected_exception="click.BadParameter",
            ),
        ],
    )


def test_traceability_passes_with_full_bidirectional_coverage() -> None:
    instruction = (
        "# Duration\n"
        "- **REQ-01**: Expose click.Duration.\n"
        "- **REQ-02**: Parse compound durations.\n"
        "- **REQ-03**: Pass timedelta through.\n"
        "- **REQ-04**: Raise BadParameter on invalid strings.\n"
    )
    test_code = (
        "import pytest\n\n"
        "def test_req01_export():\n"
        "    '''[REQ-01] Export check'''\n"
        "    assert True\n\n"
        "@pytest.mark.req('REQ-02', 'REQ-03')\n"
        "def test_parse_and_passthrough():\n"
        "    assert 1 == 1\n"
        "    assert 2 == 2\n\n"
        "def test_invalid():\n"
        "    # Covers REQ-04\n"
        "    with pytest.raises(ValueError):\n"
        "        raise ValueError('bad')\n"
    )
    report = analyze_traceability(
        instruction_md=instruction,
        contract=_contract(),
        feature_test_code=test_code,
        feature_test_filename="test_feature_duration.py",
    )
    assert report.passed is True
    assert report.req_coverage_ratio == 1.0
    assert report.orphan_test_node_ids == []
    assert report.leaked_tokens_in_instruction == []
    assert report.spec_sufficiency_score == 1.0


def test_traceability_flags_leakage_orphans_untested_and_blockers() -> None:
    leaked_instruction = (
        "# Duration\n"
        "- REQ-01: Expose Duration.\n"
        "- REQ-02: Parse durations (verified by test_feature_duration.py and solve.sh).\n"
        "- REQ-03: Pass timedelta.\n"
        # REQ-04 intentionally undocumented!
    )
    assert "test_feature_" in scan_instruction_leakage(leaked_instruction)
    assert "solve.sh" in scan_instruction_leakage(leaked_instruction)

    test_code = (
        "def test_req01():\n"
        "    assert True\n\n"
        "def test_orphan_without_tag():\n"
        "    assert True\n"
    )
    report = analyze_traceability(
        instruction_md=leaked_instruction,
        contract=_contract(),
        feature_test_code=test_code,
        feature_test_filename="test_feature_duration.py",
        counterfactual_findings=[
            CounterfactualFinding(
                severity="BLOCKER",
                test_node_id="tests/test_feature_duration.py::test_req01",
                implicit_assumption="Assumes undocumented case-insensitivity",
                recommended_spec_clarification="State explicitly that unit suffixes are case-insensitive.",
            )
        ],
    )
    assert report.passed is False
    assert report.req_coverage_ratio < 1.0
    assert len(report.orphan_test_node_ids) == 1
    assert len(report.leaked_tokens_in_instruction) >= 2
    by_id = {m.req_id: m.status for m in report.mappings}
    assert by_id["REQ-01"] == "COVERED"
    assert by_id["REQ-02"] == "UNTESTED_REQ"
    assert by_id["REQ-04"] == "UNDOCUMENTED_REQ"
