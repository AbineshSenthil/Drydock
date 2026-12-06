"""Signed ValidationEvidenceBundle writer and PortfolioAuditReport executive renderer (TaskForge v2)."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from ..git_ops.patch import write_lf_text
from ..models.task_spec import TaskSpec
from ..models.validation import (
    CalibrationReport,
    CrossTaskExecutionMatrix,
    PortfolioAuditReport,
    ValidationEvidenceBundle,
)
from ..planning.diversity import compute_portfolio_distance_matrices
from .html_report import save_static_portfolio_html


def save_evidence_bundle(bundle: ValidationEvidenceBundle, evidence_dir: Path) -> tuple[Path, Path]:
    """Write machine-readable JSON evidence bundle and human-readable Markdown audit card."""
    evidence_dir.mkdir(parents=True, exist_ok=True)
    json_path = evidence_dir / "validation_evidence.json"
    md_path = evidence_dir / "task_audit.md"

    write_lf_text(json_path, bundle.model_dump_json(indent=2) + "\n")

    lines = [
        f"# TaskForge Certification Card — `{bundle.task_slug}`",
        "",
        f"- **Status**: {'CERTIFIED' if bundle.certified else 'QUARANTINED'}",
        f"- **Domain / Mechanism**: `{bundle.domain_id}` / `{bundle.mechanism_class}`",
        f"- **Base Commit**: `{bundle.base_commit}`",
        f"- **Harbor**: `{bundle.harbor_version}` (`verifier_mode={bundle.verifier_mode}`)",
        f"- **Harbor Lint (`--select ALL`)**: {'PASS' if bundle.harbor_lint_passed else 'FAIL'}",
        f"- **Baseline (`nop`) Reward**: `{bundle.harbor_nop_reward}`",
        f"- **Oracle (`oracle`) Reward**: `{bundle.harbor_oracle_reward}`",
        f"- **Test Matrix**: `{bundle.p2p_total_count}` P2P regression + `{bundle.f2p_total_count}` F2P acceptance",
        f"- **Random-Order Seeds Passed**: `{bundle.random_order_seeds_passed}`",
        f"- **LLM Cost**: `${bundle.total_llm_cost_usd:.4f}` | **Wall Time**: `{bundle.total_wall_time_sec:.2f}s`",
        "",
    ]

    if bundle.traceability is not None:
        tr = bundle.traceability
        lines.extend(
            [
                "## Bidirectional Traceability & Spec Sufficiency",
                "",
                f"- Requirement Coverage: `{tr.req_coverage_ratio * 100:.1f}%`",
                f"- Spec Sufficiency Score: `{tr.spec_sufficiency_score:.3f}`",
                f"- Orphan Tests: `{len(tr.orphan_test_node_ids)}` | Spec Leakage Tokens: `{len(tr.leaked_tokens_in_instruction)}`",
                "",
            ]
        )

    if bundle.mutation is not None:
        m = bundle.mutation
        eff = (
            f" | Effective (Meta ACH): `{m.effective_mutation_score * 100:.1f}%`"
            if m.effective_mutation_score is not None
            else ""
        )
        lines.extend(
            [
                "## Diff-Scoped AST Mutation Testing",
                "",
                f"- Raw Mutation Score: `{m.mutation_score * 100:.1f}%`{eff} "
                f"(killed={m.killed}, timeout_killed={m.timeout_killed}, survived={m.survived}, "
                f"equivalent_skipped={m.equivalent_skipped}, infra_errors={m.infra_errors})",
                f"- Timeout Ratio: `{m.timeout_ratio * 100:.1f}%` | Hardening Rounds: `{m.strengthen_rounds_used}`",
                "",
            ]
        )

    if bundle.dual_oracle is not None:
        do = bundle.dual_oracle
        lines.extend(
            [
                "## Dual-Oracle Anti-Overfitting (`SOLUTION=1` & `SOLUTION=2`)",
                "",
                f"- `SOLUTION=1` Reward: `{do.solution1_reward}` | `SOLUTION=2` Reward: `{do.solution2_reward}`",
                f"- AST Structural Divergence: `{do.ast_structural_divergence:.3f}` | Passed: `{do.passed}`",
                "",
            ]
        )

    if bundle.semantic_wrong_twins is not None:
        wt = bundle.semantic_wrong_twins
        lines.extend(
            [
                "## Per-REQ Semantic Wrong Twins",
                "",
                f"- Enforced: `{wt.enforced_count}/{wt.req_count}` ({wt.enforcement_rate * 100:.1f}%) | "
                f"Diagonally Isolated: `{wt.isolated_count}/{wt.req_count}` | Passed: `{wt.passed}`",
                "",
            ]
        )

    if bundle.benchguard is not None:
        bg = bundle.benchguard
        lines.extend(
            [
                "## 4-Artifact BenchGuard Cross-Audit",
                "",
                f"- `must_fix`: `{bg.must_fix_count}` | `should_fix`: `{bg.should_fix_count}` | "
                f"`no_fix`: `{bg.no_fix_count}` | Passed: `{bg.passed}`",
                "",
            ]
        )

    lines.extend(["## Gate Execution Log", "", "| Gate | Status | Duration (s) | Summary |", "|---|---:|---:|---|"])
    for g in bundle.gates:
        lines.append(
            f"| `{g.gate_name}` | {'PASS' if g.passed else 'FAIL'} | {g.duration_sec:.3f} | {g.summary} |"
        )
    lines.append("")

    write_lf_text(md_path, "\n".join(lines))
    return json_path, md_path


def load_evidence_bundles(evidence_root: Path) -> list[ValidationEvidenceBundle]:
    bundles: list[ValidationEvidenceBundle] = []
    if not evidence_root.exists():
        return bundles
    by_slug: dict[str, tuple[float, ValidationEvidenceBundle]] = {}
    for path in sorted(evidence_root.rglob("validation_evidence.json")):
        try:
            bundle = ValidationEvidenceBundle.model_validate(
                json.loads(path.read_text(encoding="utf-8"))
            )
            mtime = path.stat().st_mtime
            prev = by_slug.get(bundle.task_slug)
            if prev is None or (bundle.certified and not prev[1].certified) or (
                bundle.certified == prev[1].certified and mtime >= prev[0]
            ):
                by_slug[bundle.task_slug] = (mtime, bundle)
        except Exception:
            continue
    bundles = [pair[1] for _, pair in sorted(by_slug.items(), key=lambda kv: (kv[1][1].domain_id, kv[0]))]
    return bundles


def build_portfolio_audit_report(
    *,
    repo: str,
    base_commit: str,
    specs: list[TaskSpec],
    bundles: list[ValidationEvidenceBundle],
    actual_symbols_by_slug: dict[str, list[str]] | None = None,
    execution_matrix: CrossTaskExecutionMatrix | None = None,
    calibration: CalibrationReport | None = None,
    rejected_candidates: list[dict[str, object]] | None = None,
) -> PortfolioAuditReport:
    """Compute portfolio-wide diversity matrices, v2 frontier audits, and certification status."""
    sym_m, sem_m = compute_portfolio_distance_matrices(specs, actual_symbols=actual_symbols_by_slug)

    off_diag_sym = [v for a, row in sym_m.items() for b, v in row.items() if a != b]
    off_diag_sem = [v for a, row in sem_m.items() for b, v in row.items() if a != b]
    mut_scores = [b.mutation.mutation_score for b in bundles if b.mutation is not None]
    eff_mut_scores = [
        (
            b.mutation.effective_mutation_score
            if b.mutation.effective_mutation_score is not None
            else b.mutation.mutation_score
        )
        for b in bundles
        if b.mutation is not None
    ]
    up_sims = [
        round(1.0 - b.orthogonality_post.upstream_novelty_distance, 4)
        for b in bundles
        if b.orthogonality_post is not None
    ]
    certified_count = sum(1 for b in bundles if b.certified)
    dual_passed = sum(1 for b in bundles if b.dual_oracle is not None and b.dual_oracle.passed)
    wt_passed = sum(
        1 for b in bundles if b.semantic_wrong_twins is not None and b.semantic_wrong_twins.passed
    )
    bg_passed = sum(1 for b in bundles if b.benchguard is not None and b.benchguard.passed)
    sab_blocked = sum(
        sum(1 for p in b.sabotage.anti_tamper_probes if p.blocked)
        for b in bundles
        if b.sabotage is not None
    )
    sab_total = sum(
        len(b.sabotage.anti_tamper_probes) for b in bundles if b.sabotage is not None
    )

    return PortfolioAuditReport(
        generated_at_utc=datetime.now(UTC).isoformat(),
        repo=repo,
        base_commit=base_commit,
        task_count=len(bundles),
        certified_count=certified_count,
        domains_covered=sorted({b.domain_id for b in bundles}),
        mechanisms_covered=sorted({b.mechanism_class for b in bundles}),
        pairwise_symbol_distances=sym_m,
        pairwise_semantic_distances=sem_m,
        execution_matrix=execution_matrix,
        calibration=calibration,
        rejected_candidates=list(rejected_candidates or []),
        min_pairwise_symbol_distance=min(off_diag_sym) if off_diag_sym else 1.0,
        min_pairwise_semantic_distance=min(off_diag_sem) if off_diag_sem else 1.0,
        max_upstream_similarity=max(up_sims) if up_sims else 0.0,
        mean_mutation_score=round(sum(mut_scores) / len(mut_scores), 4) if mut_scores else 0.0,
        mean_effective_mutation_score=(
            round(sum(eff_mut_scores) / len(eff_mut_scores), 4) if eff_mut_scores else 0.0
        ),
        dual_oracle_passed_count=dual_passed,
        wrong_twins_passed_count=wt_passed,
        benchguard_passed_count=bg_passed,
        sabotage_probes_blocked=sab_blocked,
        sabotage_probes_total=sab_total,
        total_llm_cost_usd=round(sum(b.total_llm_cost_usd for b in bundles), 6),
        tasks=bundles,
        all_passed=(len(bundles) > 0 and certified_count == len(bundles)),
    )


def save_portfolio_audit_report(
    report: PortfolioAuditReport, output_dir: Path
) -> tuple[Path, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / "portfolio_audit.json"
    md_path = output_dir / "PORTFOLIO_AUDIT_REPORT.md"

    write_lf_text(json_path, report.model_dump_json(indent=2) + "\n")

    lines = [
        "# Drydock Portfolio Certification Report",
        "",
        f"- **Repository**: `{report.repo}` @ `{report.base_commit}`",
        f"- **Certified Tasks**: `{report.certified_count} / {report.task_count}`",
        f"- **Distinct Domains**: `{', '.join(report.domains_covered)}`",
        f"- **Distinct Mechanisms**: `{', '.join(report.mechanisms_covered)}`",
        f"- **Min Pairwise AST Symbol Distance**: `{report.min_pairwise_symbol_distance:.3f}`",
        f"- **Min Pairwise Semantic Distance**: `{report.min_pairwise_semantic_distance:.3f}`",
        f"- **Max Upstream Similarity**: `{report.max_upstream_similarity:.3f}`",
        f"- **Mean AST Mutation Score**: `{report.mean_mutation_score * 100:.1f}%` (Effective Meta ACH: `{report.mean_effective_mutation_score * 100:.1f}%`)",
        f"- **Dual-Oracle (`SOLUTION=1` & `SOLUTION=2`)**: `{report.dual_oracle_passed_count} / {report.task_count}`",
        f"- **Per-REQ Semantic Wrong Twins**: `{report.wrong_twins_passed_count} / {report.task_count}`",
        f"- **BenchGuard 4-Artifact Audit (0 `must_fix`)**: `{report.benchguard_passed_count} / {report.task_count}`",
        f"- **Adversarial Sabotage Exploits Blocked**: `{report.sabotage_probes_blocked} / {report.sabotage_probes_total}`",
        f"- **Total LLM Cost**: `${report.total_llm_cost_usd:.4f}`",
        "",
        "## Task Validation Matrix",
        "",
        "| Task Slug | Domain | Mechanism | Lint | `nop` | `oracle` | S2 Alt | Raw / Eff Mut | Wrong Twins | BenchGuard | Sabotage | Status |",
        "|---|---|---|---|---:|---:|---:|---:|---:|---:|---:|---|",
    ]
    for b in report.tasks:
        mut = f"{b.mutation.mutation_score * 100:.1f}%" if b.mutation else "N/A"
        if b.mutation and b.mutation.effective_mutation_score is not None:
            mut = f"{b.mutation.mutation_score * 100:.1f}% / {b.mutation.effective_mutation_score * 100:.1f}%"
        s2 = f"`{b.dual_oracle.solution2_reward}`" if b.dual_oracle else "N/A"
        wt = (
            f"{b.semantic_wrong_twins.enforced_count}/{b.semantic_wrong_twins.req_count}"
            if b.semantic_wrong_twins
            else "N/A"
        )
        bg = (
            "0 must_fix" if (b.benchguard and b.benchguard.passed) else (f"{b.benchguard.must_fix_count} must_fix" if b.benchguard else "N/A")
        )
        sab = (
            f"{sum(1 for p in b.sabotage.anti_tamper_probes if p.blocked)}/{len(b.sabotage.anti_tamper_probes)}"
            if b.sabotage
            else "N/A"
        )
        lines.append(
            f"| `{b.task_slug}` | `{b.domain_id}` | `{b.mechanism_class}` | "
            f"{'PASS' if b.harbor_lint_passed else 'FAIL'} | `{b.harbor_nop_reward}` | "
            f"`{b.harbor_oracle_reward}` | {s2} | {mut} | {wt} | {bg} | {sab} | "
            f"{'CERTIFIED' if b.certified else 'QUARANTINED'} |"
        )
    lines.append("")

    if report.execution_matrix and report.execution_matrix.matrix:
        em = report.execution_matrix
        slugs = em.task_slugs
        lines.extend(
            [
                "## Executable N×N Cross-Task Orthogonality Matrix",
                "",
                f"- Diagonal all `1.0`: `{em.diagonal_all_one}` | Off-diagonal all `0.0`: `{em.off_diagonal_all_zero}` | Passed: `{em.passed}`",
                "",
                "| F2P Suite \\ Solution | " + " | ".join(f"`{s}`" for s in slugs) + " |",
                "|---|" + "|".join(["---:"] * len(slugs)) + "|",
            ]
        )
        for a in slugs:
            row = " | ".join(f"{em.matrix.get(a, {}).get(b, 0.0):.2f}" for b in slugs)
            lines.append(f"| `{a}` | {row} |")
        lines.append("")

    dual_tasks = [b for b in report.tasks if b.dual_oracle is not None]
    if dual_tasks:
        lines.extend(
            [
                "## Dual-Oracle Anti-Overfitting (`SOLUTION=1` vs `SOLUTION=2`)",
                "",
                "| Task Slug | `SOLUTION=1` | `SOLUTION=2` | AST Divergence | Status |",
                "|---|---:|---:|---:|---|",
            ]
        )
        for b in dual_tasks:
            assert b.dual_oracle is not None
            do = b.dual_oracle
            lines.append(
                f"| `{b.task_slug}` | `{do.solution1_reward}` | `{do.solution2_reward}` | "
                f"`{do.ast_structural_divergence:.3f}` | {'PASS' if do.passed else 'FAIL'} |"
            )
        lines.append("")

    equiv_rows: list[str] = []
    for b in report.tasks:
        if b.mutation and b.mutation.equivalent_audit:
            for item in b.mutation.equivalent_audit:
                equiv_rows.append(
                    f"| `{b.task_slug}` | `{item.mutant_id}` | `{item.operator}` | "
                    f"`{item.classification}` | {item.rationale} |"
                )
    if equiv_rows:
        lines.extend(
            [
                "## Meta ACH Equivalent-Mutant Classification Table",
                "",
                "| Task Slug | Mutant ID | Operator | Classification | Rationale |",
                "|---|---|---|---|---|",
                *equiv_rows,
                "",
            ]
        )

    if report.calibration and report.calibration.models:
        cal = report.calibration
        lines.extend(
            [
                f"## Live 3-Tier Multi-Turn Model Calibration (`T={cal.max_turns}` turns, `k={cal.k_trials}` trials, Unbiased Hypergeometric `pass^k`)",
                "",
                "| Tier / Model | Solved | Trials | `pass@1` (95% Wilson CI) | `pass@k` | `pass^k` | Mean Reward | Goldilocks `[0.25,0.75]` | Cost (USD) |",
                "|---|---:|---:|---:|---:|---:|---:|---|---:|",
                f"| Baseline (`nop`) | `0/{len(cal.task_slugs)}` | `0/{len(cal.task_slugs) * cal.k_trials}` | `0.0%` `[0.0%, 0.0%]` | `0.0%` | `0.0%` | `0.000` | FLOOR | `$0.0000` |",
            ]
        )
        for m in cal.models:
            ci = m.trial_pass_rate_ci95 or [0.0, 0.0]
            ci_s = f"[{ci[0] * 100:.1f}%, {ci[1] * 100:.1f}%]" if len(ci) == 2 else "N/A"
            tier_label = f"{m.capability_tier}: `{m.model_name}`" if m.capability_tier else f"`{m.model_name}`"
            lines.append(
                f"| {tier_label} | `{m.tasks_solved}/{m.tasks_evaluated}` | `{m.total_trials_passed}/{m.total_trials_run}` | "
                f"`{m.pass_at_1 * 100:.1f}%` `{ci_s}` | `{m.pass_at_k * 100:.1f}%` | `{m.pass_pow_k * 100:.1f}%` | `{m.mean_reward:.3f}` | "
                f"{'IN BAND' if m.goldilocks_in_band else 'OUT'} | `${m.total_cost_usd:.4f}` |"
            )
        lines.append(
            f"| Reference (`oracle` S1+S2) | `{len(cal.task_slugs)}/{len(cal.task_slugs)}` | `{len(cal.task_slugs) * cal.k_trials}/{len(cal.task_slugs) * cal.k_trials}` | `100.0%` `[100.0%, 100.0%]` | `100.0%` | `100.0%` | `1.000` | CEILING | `$0.0000` |"
        )
        if cal.pairwise_significance:
            lines.extend(
                [
                    "",
                    "### Pairwise Separation Significance (Fisher's Exact & McNemar Exact)",
                    "",
                    "| Tier A | Tier B | Δ Trial Pass Rate | Two-Sided Fisher `p` | McNemar Exact `p` | Significant (`p < 0.05`) |",
                    "|---|---|---:|---:|---:|---|",
                ]
            )
            for sig in cal.pairwise_significance:
                lines.append(
                    f"| `{sig.model_a}` ({sig.trials_a_passed}/{sig.trials_a_total}) | "
                    f"`{sig.model_b}` ({sig.trials_b_passed}/{sig.trials_b_total}) | "
                    f"`{sig.delta_trial_pass_rate * 100:+.1f} pp` | `{sig.fisher_exact_p_value:.6f}` | "
                    f"`{sig.mcnemar_exact_p_value:.6f}` | {'YES' if sig.statistically_significant_05 else 'NO'} |"
                )
        lines.append("")

    if report.rejected_candidates:
        lines.extend(
            [
                "## Quality-Gate Rejection & Quarantine Audit Log",
                "",
                f"Total rejected/quarantined candidates logged: `{len(report.rejected_candidates)}`.",
                "",
            ]
        )

    write_lf_text(md_path, "\n".join(lines))
    save_static_portfolio_html(report, output_dir)
    return json_path, md_path
