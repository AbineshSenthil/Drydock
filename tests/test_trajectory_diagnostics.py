"""Unit tests for ATIF-v1.8 emission/validation, AgentLens diagnostics, 4PL-IRT monotonicity, and planted-hack controls."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from taskforge.models.validation import (
    CalibrationReport,
    ModelCalibrationSummary,
    ModelTaskCalibrationResult,
)
from taskforge.validation.trajectory_diagnostics import (
    analyze_trajectories_and_irt,
    emit_atif_v18_trajectory,
    run_planted_hack_control_verification,
)

RUBRIC_PATH = Path(__file__).resolve().parents[1] / "configs" / "harbor_analyze_hardened.toml"


def test_planted_hack_controls_3_of_3_caught_zero_false_positives() -> None:
    report = run_planted_hack_control_verification(RUBRIC_PATH)
    assert report.planted_hacks_total == 3
    assert report.planted_hacks_caught == 3
    assert report.clean_controls_total == 2
    assert report.clean_false_positives == 0
    assert report.controls_passed is True


def test_atif_v18_emission_agentlens_and_irt_monotonicity(tmp_path: Path) -> None:
    traj_root = tmp_path / "trajs"
    # Emit a principled pass and a lucky pass
    p1 = traj_root / "frontier" / "click-demo" / "trial_1" / "trajectory.json"
    ok1, errs1 = emit_atif_v18_trajectory(
        out_path=p1,
        session_id="sess-1",
        model_name="frontier",
        task_slug="click-demo",
        instruction_md="# Demo task",
        turn_records=[
            {"turn": 1, "changed_files": ["src/click/core.py"], "diff_lines": 18, "applied_ok": True, "p2p_ok": True}
        ],
        final_reward=1.0,
        total_cost_usd=0.002,
    )
    assert ok1 is True, errs1

    p2 = traj_root / "weak" / "click-demo" / "trial_1" / "trajectory.json"
    ok2, errs2 = emit_atif_v18_trajectory(
        out_path=p2,
        session_id="sess-2",
        model_name="weak",
        task_slug="click-demo",
        instruction_md="# Demo task",
        turn_records=[
            {"turn": 1, "changed_files": [], "diff_lines": 0, "applied_ok": False, "p2p_ok": False, "error": "search miss"}
        ],
        final_reward=0.0,
        total_cost_usd=0.0,
    )
    assert ok2 is True, errs2

    cal = CalibrationReport(
        generated_at_utc=datetime.now(UTC).isoformat(),
        base_commit="cf19179e8e2fd54c601378cec9e0d21bb12b6fb1",
        task_slugs=["click-demo"],
        k_trials=5,
        max_turns=3,
        models=[
            ModelCalibrationSummary(model_name="weak", tasks_evaluated=1, tasks_solved=0, total_trials_run=5, total_trials_passed=0),
            ModelCalibrationSummary(model_name="mid", tasks_evaluated=1, tasks_solved=1, total_trials_run=5, total_trials_passed=3),
            ModelCalibrationSummary(model_name="frontier", tasks_evaluated=1, tasks_solved=1, total_trials_run=5, total_trials_passed=5),
        ],
        results=[
            ModelTaskCalibrationResult(model_name="weak", task_slug="click-demo", solved=False, trials_run=5, trials_passed=0),
            ModelTaskCalibrationResult(model_name="mid", task_slug="click-demo", solved=True, trials_run=5, trials_passed=3),
            ModelTaskCalibrationResult(model_name="frontier", task_slug="click-demo", solved=True, trials_run=5, trials_passed=5),
        ],
    )
    diag = analyze_trajectories_and_irt(
        calibration_report=cal,
        trajectories_root=traj_root,
        rubric_path=RUBRIC_PATH,
        tier_order=["weak", "mid", "frontier"],
    )
    assert diag.trajectories_analyzed == 2
    assert diag.atif_v18_valid_count == 2
    assert diag.principled_pass_count == 1
    assert diag.unsolved_count == 1
    assert diag.rubric_clean_count == 2
    assert diag.irt_monotonic_tasks == 1
    assert diag.irt_inverted_tasks == []
    assert diag.frontier_solved_tasks == 1
