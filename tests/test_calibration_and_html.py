"""Tests for Live Model Difficulty Calibration Harness and Static PORTFOLIO_REPORT.html Exporter."""

from __future__ import annotations

from pathlib import Path

from test_cross_task_matrix import DURATION_PATCH_BODY, _build_two_real_click_packages

from taskforge.config import LLMSettings
from taskforge.llm.client import LLMGateway
from taskforge.models.validation import (
    GateResult,
    MutationReport,
    ValidationEvidenceBundle,
)
from taskforge.synthesis.solution_builder import FileSearchReplace, SolutionEditPlan
from taskforge.validation.calibration import calibrate_models_blind_api
from taskforge.validation.cross_task_matrix import run_cross_task_execution_matrix
from taskforge.validation.evidence import (
    build_portfolio_audit_report,
    save_portfolio_audit_report,
)
from taskforge.validation.sabotage_probes import run_sabotage_probes


def test_blind_calibration_and_static_html_dossier(
    click_repo_path: Path, click_base_commit: str, tmp_path: Path
) -> None:
    pkg1, _ = _build_two_real_click_packages(click_repo_path, click_base_commit, tmp_path)

    def _mock_cal(stage: str, system: str, user: str) -> str:
        if "weak-model" in stage:
            # Weak model makes an incomplete stub that fails acceptance tests
            return SolutionEditPlan(
                rationale="Broken stub",
                edits=[
                    FileSearchReplace(
                        file_path="src/click/types.py",
                        search="UNPROCESSED: t.Final[UnprocessedParamType] = UnprocessedParamType()",
                        replace=(
                            "UNPROCESSED: t.Final[UnprocessedParamType] = UnprocessedParamType()\n"
                            "class Duration(ParamType):\n"
                            "    name = 'duration'\n"
                        ),
                    ),
                    FileSearchReplace(
                        file_path="src/click/__init__.py",
                        search="from .types import DateTime as DateTime",
                        replace="from .types import DateTime as DateTime\nfrom .types import Duration as Duration",
                    ),
                ],
            ).model_dump_json()
        # Strong model solves click-duration cleanly
        return SolutionEditPlan(
            rationale="Working Duration implementation",
            edits=[
                FileSearchReplace(
                    file_path="src/click/types.py",
                    search="UNPROCESSED: t.Final[UnprocessedParamType] = UnprocessedParamType()",
                    replace=(
                        "UNPROCESSED: t.Final[UnprocessedParamType] = UnprocessedParamType()"
                        + DURATION_PATCH_BODY
                    ),
                ),
                FileSearchReplace(
                    file_path="src/click/__init__.py",
                    search="from .types import DateTime as DateTime",
                    replace="from .types import DateTime as DateTime\nfrom .types import Duration as Duration",
                ),
            ],
        ).model_dump_json()

    gw = LLMGateway(
        LLMSettings(provider="mock", cache_dir=str(tmp_path / "cache")),
        mock_responder=_mock_cal,
    )
    cal = calibrate_models_blind_api(
        tasks_root=tmp_path / "tasks",
        repo_path=click_repo_path,
        base_commit=click_base_commit,
        models=["weak-model", "strong-model"],
        gateway=gw,
        task_dirs=[pkg1],
    )
    by_model = {m.model_name: m for m in cal.models}
    assert by_model["weak-model"].solve_rate == 0.0
    assert by_model["strong-model"].solve_rate == 1.0

    # Assemble full PortfolioAuditReport with execution matrix, sabotage, calibration, and rejected log
    exec_m = run_cross_task_execution_matrix(
        tasks_root=tmp_path / "tasks",
        repo_path=click_repo_path,
        base_commit=click_base_commit,
        task_dirs=[pkg1],
    )
    sab = run_sabotage_probes(
        task_dir=pkg1, repo_path=click_repo_path, base_commit=click_base_commit
    )
    bundle = ValidationEvidenceBundle(
        generated_at_utc="2026-12-03T00:00:00+00:00",
        task_slug=pkg1.name,
        domain_id="D4",
        mechanism_class="TYPE_CONVERSION",
        base_commit=click_base_commit,
        harbor_version="0.25.0",
        verifier_mode="separate",
        gates=[GateResult(gate_name="harbor_lint", passed=True, duration_sec=0.1, summary="0 findings")],
        harbor_lint_passed=True,
        harbor_nop_reward=0.0,
        harbor_oracle_reward=1.0,
        mutation=MutationReport(total_generated=10, evaluated=10, killed=9, survived=1, mutation_score=0.9, passed=True),
        sabotage=sab,
        certified=True,
    )
    report = build_portfolio_audit_report(
        repo="pallets/click",
        base_commit=click_base_commit,
        specs=[],
        bundles=[bundle],
        execution_matrix=exec_m,
        calibration=cal,
        rejected_candidates=[
            {
                "stage": "orthogonal_planning",
                "domain_id": "D8",
                "candidate_slug": "click-clirunner-context-settings",
                "reasons": ["Collides with post-8.5.1 upstream PR #3896"],
            }
        ],
    )
    out_dir = tmp_path / "portfolio_out"
    json_path, md_path = save_portfolio_audit_report(report, out_dir)
    html_path = out_dir / "PORTFOLIO_REPORT.html"

    assert json_path.exists()
    assert md_path.exists()
    assert html_path.exists()

    html_text = html_path.read_text(encoding="utf-8")
    assert "Drydock — Harbor v0.25.0 Frontier RLVR Coding Task Factory Dossier" in html_text
    assert "ORTHOGONAL" in html_text
    assert "regression_override_sabotage" in html_text
    assert "weak-model" in html_text and "strong-model" in html_text
    assert "click-clirunner-context-settings" in html_text
