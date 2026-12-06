"""TaskForge v2 unit tests covering Dual-Oracle divergence, BenchGuard, Meta ACH, Calibration, and Pruner."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from taskforge.git_ops.patch import write_lf_text
from taskforge.models.validation import (
    BenchGuardReport,
    CalibrationReport,
    DualOracleReport,
    ModelCalibrationSummary,
    ModelTaskCalibrationResult,
    MutantResult,
    MutationReport,
    PortfolioAuditReport,
    SemanticWrongTwinCell,
    SemanticWrongTwinReport,
    ValidationEvidenceBundle,
)
from taskforge.packaging.bundle_pruner import prune_evidence_bundle, sanitize_host_paths_in_text
from taskforge.synthesis.benchguard_audit import run_benchguard_audit
from taskforge.synthesis.solution_builder import compute_patch_ast_divergence
from taskforge.validation.calibration import (
    _classify_failure_bucket,
    _compute_pass_at_k,
    _compute_pass_pow_k,
)
from taskforge.validation.html_report import render_static_portfolio_html
from taskforge.validation.mutation import audit_surviving_mutants
from taskforge.validation.wrong_twins import extract_req_test_mapping


def test_pass_at_k_and_pass_pow_k_math() -> None:
    assert _compute_pass_at_k(3, 0, 3) == 0.0
    assert _compute_pass_at_k(3, 1, 3) == 1.0
    assert _compute_pass_at_k(3, 2, 1) == 0.6667
    assert _compute_pass_pow_k(3, 3, 3) == 1.0
    assert _compute_pass_pow_k(3, 1, 3) == 0.0
    assert _compute_pass_pow_k(5, 4, 3) == 0.4
    assert _classify_failure_bucket(reward=1.0, p2p_failed=0, error_msg=None, applied_ok=True) == "SOLVED"
    assert _classify_failure_bucket(reward=0.0, p2p_failed=2, error_msg=None, applied_ok=True) == "REGRESSION_BREAKAGE"
    assert _classify_failure_bucket(reward=0.6, p2p_failed=0, error_msg=None, applied_ok=True) == "STATEFUL_EDGE_CASE"
    assert _classify_failure_bucket(reward=0.0, p2p_failed=0, error_msg="to_info_dict mismatch", applied_ok=True) == "CLICK_INVARIANT_VIOLATION"
    assert _classify_failure_bucket(reward=0.0, p2p_failed=0, error_msg=None, applied_ok=True) == "SPEC_AMBIGUITY"


def test_meta_ach_deterministic_equivalent_mutant_audit() -> None:
    rep = MutationReport(
        total_generated=10,
        evaluated=10,
        killed=8,
        survived=2,
        mutation_score=0.80,
        mutants=[
            MutantResult(
                mutant_id="core:L987:CALL_ARG_DROP:deadbeef",
                operator="CALL_ARG_DROP",
                file_path="src/click/core.py",
                line_number=987,
                original_snippet="[Context.expand] open(path, encoding='utf-8')",
                mutated_snippet="open(path)",
                status="SURVIVED",
            ),
            MutantResult(
                mutant_id="core:L968:RETURN_MUTATE:cafebabe",
                operator="RETURN_MUTATE",
                file_path="src/click/core.py",
                line_number=968,
                original_snippet="[Context.expand] return list(args)",
                mutated_snippet="return None",
                status="SURVIVED",
            ),
        ],
        passed=False,
    )
    audited = audit_surviving_mutants(
        report=rep,
        instruction_md="# Spec",
        task_slug="click-response-file-expansion",
        gateway=None,
    )
    assert len(audited.equivalent_audit) == 2
    by_id = {x.mutant_id: x.classification for x in audited.equivalent_audit}
    assert by_id["core:L987:CALL_ARG_DROP:deadbeef"] == "EQUIVALENT"
    assert by_id["core:L968:RETURN_MUTATE:cafebabe"] == "NON_EQUIVALENT"
    # 8 killed / (10 evaluated - 1 equivalent) = 8/9 = 0.8889
    assert audited.effective_mutation_score == 0.8889


def test_patch_ast_divergence_identical_vs_distinct(
    click_repo_path: Path, click_base_commit: str
) -> None:
    from taskforge.git_ops.patch import extract_unified_diff
    from taskforge.git_ops.worktree import LFWorktree

    with LFWorktree(click_repo_path, click_base_commit) as wt:
        p = wt / "src" / "click" / "types.py"
        orig = p.read_text(encoding="utf-8")
        write_lf_text(p, orig + "\ndef _tf_helper_a(x: int) -> int:\n    return x + 1\n")
        patch1 = extract_unified_diff(wt, click_base_commit)

    with LFWorktree(click_repo_path, click_base_commit) as wt:
        p = wt / "src" / "click" / "types.py"
        orig = p.read_text(encoding="utf-8")
        write_lf_text(
            p,
            orig
            + "\nclass _TfAltBox:\n    def compute(self, val: int) -> int:\n"
            + "        if val >= 0:\n            return val + 1\n        raise ValueError(val)\n",
        )
        patch2 = extract_unified_diff(wt, click_base_commit)

    div_same, _, _ = compute_patch_ast_divergence(
        repo_path=click_repo_path, base_commit=click_base_commit, patch1=patch1, patch2=patch1
    )
    div_diff, s1, s2 = compute_patch_ast_divergence(
        repo_path=click_repo_path, base_commit=click_base_commit, patch1=patch1, patch2=patch2
    )
    assert div_same == 0.0
    assert div_diff > 0.5
    assert s1 and s2


def test_benchguard_deterministic_and_req_mapping(tmp_path: Path) -> None:
    task_dir = tmp_path / "click-demo"
    (task_dir / "solution").mkdir(parents=True)
    (task_dir / "tests").mkdir(parents=True)
    (task_dir / "environment").mkdir(parents=True)

    write_lf_text(task_dir / "instruction.md", "# Demo\n- REQ-01: Must do X.\n- REQ-02: Must do Y.\n")
    write_lf_text(task_dir / "solution" / "solution.patch", "diff --git a/src/click/core.py b/src/click/core.py\n")
    ft_path = task_dir / "tests" / "test_feature_demo.py"
    write_lf_text(
        ft_path,
        'def test_one():\n    """[REQ-01] first"""\n    assert True\n\n'
        'def test_two():\n    """[REQ-02] second"""\n    assert True\n',
    )
    write_lf_text(task_dir / "tests" / "grade.py", "CANARY_NODEID = 'tests/_taskforge_canary_test.py::test_taskforge_canary_must_fail'\n")
    write_lf_text(task_dir / "environment" / "Dockerfile", "FROM python:3.12-slim\nRUN git gc --prune=now --quiet\n")
    write_lf_text(task_dir / "tests" / "Dockerfile", "FROM python:3.12-slim\nRUN useradd -m -u 1001 tester\n")
    write_lf_text(task_dir / "tests" / "test.sh", "#!/usr/bin/env bash\npkill -9 -u tester || true\n")
    write_lf_text(task_dir / "task.toml", '[verifier]\nenvironment_mode = "separate"\n')

    req_map = extract_req_test_mapping(ft_path)
    assert req_map == {
        "REQ-01": ["tests/test_feature_demo.py::test_one"],
        "REQ-02": ["tests/test_feature_demo.py::test_two"],
    }

    bg = run_benchguard_audit(task_dir=task_dir)
    assert bg.passed is True
    assert bg.must_fix_count == 0

    # Inject leakage token -> must_fix caught
    write_lf_text(task_dir / "instruction.md", "# Demo\nREQ-01 references pass_to_pass.json\n")
    bg_bad = run_benchguard_audit(task_dir=task_dir)
    assert bg_bad.passed is False
    assert bg_bad.must_fix_count >= 1


def test_bundle_pruner_and_host_path_sanitizer(tmp_path: Path) -> None:
    proj = tmp_path / "taskforge"
    ev = proj / "evidence"
    old_trial = ev / "run1" / "t1" / "harbor_oracle" / "2026-12-03__01"
    new_trial = ev / "run1" / "t1" / "harbor_oracle" / "2026-12-04__02"
    (old_trial / "artifacts" / "app" / "src" / "click").mkdir(parents=True)
    (new_trial / "artifacts" / "app" / "src" / "click").mkdir(parents=True)
    write_lf_text(old_trial / "artifacts" / "app" / "src" / "click" / "core.py", "x = 1\n" * 50)
    write_lf_text(new_trial / "artifacts" / "app" / "src" / "click" / "core.py", "x = 1\n" * 50)
    write_lf_text(new_trial / "reward.txt", "1.0\n")
    write_lf_text(
        ev / "run1" / "t1" / "validation_evidence.json",
        '{"output_dir": "C:\\\\Users\\\\DemoUser\\\\CTF\\\\taskforge\\\\evidence\\\\run1\\\\t1"}\n',
    )

    san = sanitize_host_paths_in_text("C:\\Users\\DemoUser\\CTF\\taskforge\\evidence\\a.json", proj)
    assert "DemoUser" not in san
    assert "evidence/a.json" in san

    summary = prune_evidence_bundle(evidence_root=ev, project_root=proj)
    assert summary.redundant_trial_dirs_removed == 1
    assert summary.duplicated_artifact_dirs_removed == 1
    assert summary.files_path_sanitized >= 1
    assert (new_trial / "reward.txt").exists()
    assert not (new_trial / "artifacts" / "app" / "src" / "click").exists()


def test_html_report_v2_renders_all_tabs() -> None:
    now = datetime.now(UTC).isoformat()
    bundle = ValidationEvidenceBundle(
        generated_at_utc=now,
        task_slug="click-demo-v2",
        domain_id="D1",
        mechanism_class="PARAM_CONSTRAINT_ENGINE",
        base_commit="cf19179e8e2fd54c601378cec9e0d21bb12b6fb1",
        harbor_version="0.25.0",
        verifier_mode="separate",
        harbor_lint_passed=True,
        harbor_nop_reward=0.0,
        harbor_oracle_reward=1.0,
        dual_oracle=DualOracleReport(
            task_slug="click-demo-v2",
            solution1_reward=1.0,
            solution2_reward=1.0,
            ast_structural_divergence=0.612,
            passed=True,
        ),
        semantic_wrong_twins=SemanticWrongTwinReport(
            task_slug="click-demo-v2",
            generated_at_utc=now,
            cells=[SemanticWrongTwinCell(req_id="REQ-01", fault_summary="skip check", target_tests_total=2, target_tests_failed=2, diagonal_isolated=True)],
            req_count=1,
            enforced_count=1,
            isolated_count=1,
            enforcement_rate=1.0,
            passed=True,
        ),
        benchguard=BenchGuardReport(task_slug="click-demo-v2", generated_at_utc=now, passed=True),
        certified=True,
    )
    report = PortfolioAuditReport(
        generated_at_utc=now,
        repo="pallets/click",
        base_commit="cf19179e8e2fd54c601378cec9e0d21bb12b6fb1",
        task_count=1,
        certified_count=1,
        domains_covered=["D1"],
        mechanisms_covered=["PARAM_CONSTRAINT_ENGINE"],
        dual_oracle_passed_count=1,
        wrong_twins_passed_count=1,
        benchguard_passed_count=1,
        sabotage_probes_blocked=6,
        sabotage_probes_total=6,
        calibration=CalibrationReport(
            generated_at_utc=now,
            base_commit="cf19179e8e2fd54c601378cec9e0d21bb12b6fb1",
            task_slugs=["click-demo-v2"],
            k_trials=3,
            max_turns=4,
            models=[
                ModelCalibrationSummary(
                    model_name="gemini-3.1-flash-lite-preview",
                    tasks_evaluated=1,
                    tasks_solved=1,
                    k_trials=3,
                    max_turns=4,
                    solve_rate=1.0,
                    pass_at_k=0.67,
                    pass_pow_k=0.33,
                    mean_reward=0.67,
                    goldilocks_in_band=True,
                )
            ],
            results=[
                ModelTaskCalibrationResult(
                    model_name="gemini-3.1-flash-lite-preview",
                    task_slug="click-demo-v2",
                    reward=0.67,
                    solved=True,
                    trials_run=3,
                    trials_passed=2,
                    turns_used=2,
                    failure_bucket="SOLVED",
                )
            ],
        ),
        tasks=[bundle],
        all_passed=True,
    )
    html_out = render_static_portfolio_html(report)
    assert "Drydock" in html_out
    assert "Dual-Oracle (S1+S2)" in html_out
    assert "Wrong Twins &amp; Mutants" in html_out
    assert "4-Barrier Security &amp; Cross-Family" in html_out
    assert "3-Tier Calibration (n=5)" in html_out
    assert "GOLDILOCKS" in html_out
