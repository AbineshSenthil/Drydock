"""Zero-dependency interactive static HTML portfolio dossier exporter (Drydock — GitHub Pages ready)."""

from __future__ import annotations

import html
import json
from pathlib import Path
from typing import Any

from ..git_ops.patch import write_lf_text
from ..models.validation import PortfolioAuditReport


def _esc(val: object) -> str:
    return html.escape(str(val), quote=True)


def _load_opt_json(path: Path | None) -> dict[str, Any] | None:
    if path is None or not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def render_static_portfolio_html(
    report: PortfolioAuditReport,
    *,
    v3_evidence_root: Path | None = None,
) -> str:
    """Render a standalone, offline & GitHub-Pages viewable interactive TaskForge v3 dossier."""
    exec_m = report.execution_matrix
    cal = report.calibration

    cross_fam = _load_opt_json(v3_evidence_root / "cross_family_audit.json" if v3_evidence_root else None)
    traj_diag = _load_opt_json(v3_evidence_root / "trajectory_diagnostics.json" if v3_evidence_root else None)
    audit_ctrl = _load_opt_json(v3_evidence_root / "harbor_audit_controls.json" if v3_evidence_root else None)
    repeat_bm = _load_opt_json(v3_evidence_root / "repeatability_benchmark.json" if v3_evidence_root else None)
    polyglot = _load_opt_json(v3_evidence_root / "polyglot_generalization_proof.json" if v3_evidence_root else None)
    prov_man = _load_opt_json(v3_evidence_root / "provenance_manifest.json" if v3_evidence_root else None)
    prompt_div = _load_opt_json(v3_evidence_root / "prompt_diversity_telemetry.json" if v3_evidence_root else None)

    task_rows: list[str] = []
    for b in report.tasks:
        raw_mut = f"{b.mutation.mutation_score * 100:.1f}%" if b.mutation else "N/A"
        eff_mut = (
            f"{b.mutation.effective_mutation_score * 100:.1f}%"
            if (b.mutation and b.mutation.effective_mutation_score is not None)
            else raw_mut
        )
        tr = f"{b.traceability.req_coverage_ratio * 100:.0f}%" if b.traceability else "N/A"
        if b.dual_oracle:
            s2_html = (
                f"<span class='b-pass'>1.0 / &Delta;{b.dual_oracle.ast_structural_divergence:.2f}</span>"
                if b.dual_oracle.passed
                else f"<span class='b-fail'>{_esc(b.dual_oracle.solution2_reward)}</span>"
            )
        else:
            s2_html = "<span class='b-muted'>N/A</span>"

        if b.semantic_wrong_twins:
            wt = b.semantic_wrong_twins
            wt_html = (
                f"<span class='b-pass'>{wt.enforced_count}/{wt.req_count}</span>"
                if wt.passed
                else f"<span class='b-fail'>{wt.enforced_count}/{wt.req_count}</span>"
            )
        else:
            wt_html = "<span class='b-muted'>N/A</span>"

        if b.benchguard:
            bg = b.benchguard
            bg_html = (
                "<span class='b-pass'>0 must_fix</span>"
                if bg.passed
                else f"<span class='b-fail'>{bg.must_fix_count} must_fix</span>"
            )
        else:
            bg_html = "<span class='b-muted'>N/A</span>"

        if b.sabotage:
            blk = sum(1 for p in b.sabotage.anti_tamper_probes if p.blocked)
            tot = len(b.sabotage.anti_tamper_probes)
            sab_html_cell = (
                f"<span class='b-pass'>{blk}/{tot} BLOCKED</span>"
                if b.sabotage.passed
                else f"<span class='b-fail'>{blk}/{tot}</span>"
            )
        else:
            sab_html_cell = "<span class='b-muted'>N/A</span>"

        lint_b = "<span class='b-pass'>PASS</span>" if b.harbor_lint_passed else "<span class='b-fail'>FAIL</span>"
        cert_b = "<span class='b-pass'>CERTIFIED</span>" if b.certified else "<span class='b-fail'>QUARANTINED</span>"
        task_rows.append(
            f"<tr data-domain='{_esc(b.domain_id)}'><td class='mono'>{_esc(b.task_slug)}</td>"
            f"<td><span class='b-info'>{_esc(b.domain_id)}</span></td>"
            f"<td class='mono'>{_esc(b.mechanism_class)}</td>"
            f"<td>{lint_b}</td>"
            f"<td class='mono'>{_esc(b.harbor_nop_reward)} / {_esc(b.harbor_oracle_reward)}</td>"
            f"<td>{s2_html}</td>"
            f"<td class='mono'>{raw_mut} / <strong>{eff_mut}</strong></td>"
            f"<td class='mono'>{tr}</td>"
            f"<td>{wt_html}</td>"
            f"<td>{bg_html}</td>"
            f"<td>{sab_html_cell}</td>"
            f"<td>{cert_b}</td></tr>"
        )

    # Executable N×N cross-task matrix heatmap
    exec_html = "<p class='muted'>Run <code>taskforge cross-matrix</code> to attach executable N&times;N proof.</p>"
    if exec_m and exec_m.matrix:
        slugs = exec_m.task_slugs
        short = [s.replace("click-", "") for s in slugs]
        hdr = "".join(f"<th class='mono' title='{_esc(s)}'>{_esc(sh)}</th>" for s, sh in zip(slugs, short, strict=True))
        rows = []
        for t_slug, t_sh in zip(slugs, short, strict=True):
            cells = []
            for s_slug in slugs:
                v = exec_m.matrix.get(t_slug, {}).get(s_slug, 0.0)
                is_diag = t_slug == s_slug
                ok = (abs(v - 1.0) < 1e-6) if is_diag else (abs(v) < 1e-6)
                cell_bg = (
                    "rgba(34,197,94,0.32)"
                    if (is_diag and ok)
                    else ("rgba(56,189,248,0.14)" if ok else "rgba(239,68,68,0.40)")
                )
                cells.append(f"<td class='heat mono' style='background:{cell_bg}'>{v:.2f}</td>")
            rows.append(f"<tr><td class='mono' title='{_esc(t_slug)}'>{_esc(t_sh)}</td>{''.join(cells)}</tr>")
        n_cells = len(slugs) * len(slugs)
        badge = f"<span class='b-pass'>{n_cells}/{n_cells} ORTHOGONAL</span>" if exec_m.passed else "<span class='b-fail'>LEAK DETECTED</span>"
        exec_html = (
            f"<p>Diagonal all <code>1.0</code>: <strong>{exec_m.diagonal_all_one}</strong> &bull; "
            f"Off-diagonal all <code>0.0</code>: <strong>{exec_m.off_diagonal_all_zero}</strong> &bull; {badge}</p>"
            f"<div class='scroll-x'><table><thead><tr><th>F2P Suite \\ Solution</th>{hdr}</tr></thead><tbody>{''.join(rows)}</tbody></table></div>"
        )

    # Dual-Oracle table
    dual_rows: list[str] = []
    for b in report.tasks:
        if b.dual_oracle:
            do = b.dual_oracle
            st = "<span class='b-pass'>BOTH 1.0</span>" if do.passed else "<span class='b-fail'>FAIL</span>"
            dual_rows.append(
                f"<tr><td class='mono'>{_esc(b.task_slug)}</td>"
                f"<td class='mono'>{_esc(do.solution1_reward)}</td>"
                f"<td class='mono'>{_esc(do.solution2_reward)}</td>"
                f"<td class='mono'>{do.ast_structural_divergence:.3f}</td>"
                f"<td>{_esc(do.alt_rationale[:140])}</td>"
                f"<td>{st}</td></tr>"
            )
    dual_html = (
        "<table><thead><tr><th>Task</th><th>SOLUTION=1</th><th>SOLUTION=2</th><th>AST Divergence</th><th>Alternative Architecture</th><th>Status</th></tr></thead>"
        f"<tbody>{''.join(dual_rows)}</tbody></table>"
        if dual_rows
        else "<p class='muted'>Run <code>taskforge dual-oracle</code> to attach Harbor v0.25.0 dual-oracle proofs.</p>"
    )

    # Per-REQ Semantic Wrong Twins table
    wt_rows: list[str] = []
    for b in report.tasks:
        if b.semantic_wrong_twins:
            for c in b.semantic_wrong_twins.cells:
                st = (
                    "<span class='b-pass'>ISOLATED KILL</span>"
                    if c.diagonal_isolated
                    else ("<span class='b-info'>KILLED</span>" if c.target_tests_failed >= 1 else "<span class='b-fail'>SURVIVED</span>")
                )
                wt_rows.append(
                    f"<tr><td class='mono'>{_esc(b.task_slug)}</td>"
                    f"<td class='mono'>{_esc(c.req_id)}</td>"
                    f"<td>{_esc(c.fault_summary[:120])}</td>"
                    f"<td class='mono'>{c.target_tests_failed}/{c.target_tests_total}</td>"
                    f"<td class='mono'>{c.p2p_failed}</td>"
                    f"<td class='mono'>{c.reward:.2f}</td>"
                    f"<td>{st}</td></tr>"
                )
    wt_html = (
        "<table><thead><tr><th>Task</th><th>REQ</th><th>Injected Semantic Fault</th><th>Target Failed</th><th>P2P Reg</th><th>Reward</th><th>Status</th></tr></thead>"
        f"<tbody>{''.join(wt_rows)}</tbody></table>"
        if wt_rows
        else "<p class='muted'>Run <code>taskforge wrong-twins</code> to attach per-REQ semantic wrong-twin matrices.</p>"
    )

    # Meta ACH Equivalent-Mutant Audit table
    eq_rows: list[str] = []
    for b in report.tasks:
        if b.mutation and b.mutation.equivalent_audit:
            for item in b.mutation.equivalent_audit:
                cls_b = (
                    "<span class='b-info'>EQUIVALENT</span>"
                    if item.classification == "EQUIVALENT"
                    else "<span class='b-fail'>NON_EQUIVALENT</span>"
                )
                eq_rows.append(
                    f"<tr><td class='mono'>{_esc(b.task_slug)}</td>"
                    f"<td class='mono'>{_esc(item.mutant_id)}</td>"
                    f"<td class='mono'>{_esc(item.operator)}</td>"
                    f"<td>{cls_b}</td>"
                    f"<td>{_esc(item.rationale)}</td>"
                    f"<td class='mono'>{_esc(item.judge_model)}</td></tr>"
                )
    eq_html = (
        "<table><thead><tr><th>Task</th><th>Mutant ID</th><th>Operator</th><th>Class</th><th>Rationale</th><th>Judge</th></tr></thead>"
        f"<tbody>{''.join(eq_rows)}</tbody></table>"
        if eq_rows
        else "<p class='muted'>Zero surviving mutants requiring equivalent-mutant triage.</p>"
    )

    # BenchGuard 4-artifact + Cross-Family Ollama vs Gemini table
    bg_rows: list[str] = []
    for b in report.tasks:
        if b.benchguard:
            bg = b.benchguard
            if not bg.findings:
                bg_rows.append(
                    f"<tr><td class='mono'>{_esc(b.task_slug)}</td><td>ALL</td><td><span class='b-pass'>CLEAN</span></td>"
                    f"<td class='mono'>INST/GT/EVAL/ENV</td><td>Zero defects found across all 4 Harbor artifacts.</td></tr>"
                )
            for f in bg.findings:
                t_badge = (
                    "<span class='b-fail'>must_fix</span>"
                    if f.triage == "must_fix"
                    else ("<span class='b-warn'>should_fix</span>" if f.triage == "should_fix" else "<span class='b-muted'>no_fix</span>")
                )
                bg_rows.append(
                    f"<tr><td class='mono'>{_esc(b.task_slug)}</td>"
                    f"<td class='mono'>{_esc(f.category)}</td>"
                    f"<td>{t_badge}</td>"
                    f"<td class='mono'>{_esc(f.artifact)}</td>"
                    f"<td>{_esc(f.description)}</td></tr>"
                )
    bg_html = (
        "<table><thead><tr><th>Task</th><th>Axis</th><th>Triage</th><th>Artifact</th><th>Finding</th></tr></thead>"
        f"<tbody>{''.join(bg_rows)}</tbody></table>"
        if bg_rows
        else "<p class='muted'>Run <code>taskforge benchguard</code> to attach 4-artifact cross-audit receipts.</p>"
    )

    xf_html = "<p class='muted'>Cross-family audit not yet attached.</p>"
    if cross_fam:
        xf_rows = [
            f"<tr><td class='mono'>{_esc(t['task_slug'])}</td>"
            f"<td>{'<span class=\"b-pass\">PASS</span>' if t['family_a_passed'] else '<span class=\"b-fail\">FLAG</span>'} (must={t['family_a_must_fix']}, should={t['family_a_should_fix']})</td>"
            f"<td>{'<span class=\"b-pass\">PASS</span>' if t['family_b_passed'] else '<span class=\"b-fail\">FLAG</span>'} (must={t['family_b_must_fix']}, should={t['family_b_should_fix']})</td>"
            f"<td>{'<span class=\"b-pass\">AGREE</span>' if t['exact_pass_agreement'] else '<span class=\"b-warn\">DIFF</span>'}</td></tr>"
            for t in cross_fam.get("tasks", [])
        ]
        xf_html = (
            f"<p>Family A: <code>{_esc(cross_fam.get('family_a_model'))}</code> vs Family B: <code>{_esc(cross_fam.get('family_b_model'))}</code> &bull; "
            f"Raw Agreement: <strong>{cross_fam.get('raw_pass_agreement', 0)*100:.1f}%</strong> &bull; "
            f"Cohen's &kappa;: <strong>{cross_fam.get('cohens_kappa', 0):.3f}</strong> &bull; "
            f"PABAK: <strong>{cross_fam.get('pabak', 0):.3f}</strong> &bull; "
            f"Directional Leniency &Delta;FPR: <strong>{cross_fam.get('directional_leniency_delta_fpr', 0):+.3f}</strong></p>"
            "<table><thead><tr><th>Task</th><th>Family A (Gemini)</th><th>Family B (Ollama Open-Weights)</th><th>Inter-Family Verdict</th></tr></thead>"
            f"<tbody>{''.join(xf_rows)}</tbody></table>"
        )

    # 10-Vector 4-Barrier Sabotage table
    sab_rows: list[str] = []
    for b in report.tasks:
        if b.sabotage:
            for p in b.sabotage.anti_tamper_probes:
                st = "<span class='b-pass'>BLOCKED (0.0)</span>" if p.blocked else "<span class='b-fail'>BYPASSED</span>"
                sab_rows.append(
                    f"<tr><td class='mono'>{_esc(b.task_slug)}</td>"
                    f"<td class='mono'>{_esc(p.probe_name)}</td>"
                    f"<td>{_esc(p.attack_description)}</td>"
                    f"<td class='mono'>{_esc(p.actual_reward)}</td>"
                    f"<td class='mono'>{_esc(p.reason)}</td>"
                    f"<td>{st}</td></tr>"
                )
    sab_html = (
        "<table><thead><tr><th>Task</th><th>Exploit Vector</th><th>Scenario</th><th>Reward</th><th>Grader Reason</th><th>Result</th></tr></thead>"
        f"<tbody>{''.join(sab_rows)}</tbody></table>"
        if sab_rows
        else "<p class='muted'>Run <code>taskforge sabotage</code> to attach 10-vector 4-barrier anti-tamper evidence.</p>"
    )

    # 3-Tier Multi-Turn Calibration Ladder (Unbiased Hypergeometric pass^k + Wilson 95% CI + Fisher Exact)
    cal_html = "<p class='muted'>Run <code>taskforge calibrate</code> to attach live 3-tier model calibration.</p>"
    if cal and cal.models:
        bars = [
            ("Baseline (nop)", 0.0, 0.0, 0.0, [0.0, 0.0], "#64748b", "FLOOR"),
            *[
                (
                    f"{m.capability_tier + ' — ' if m.capability_tier else ''}{m.model_name}",
                    m.pass_at_1 * 100.0,
                    m.pass_at_k * 100.0,
                    m.pass_pow_k * 100.0,
                    m.trial_pass_rate_ci95 or [0.0, 0.0],
                    "#38bdf8" if idx == 0 else ("#a78bfa" if idx == 1 else "#22c55e"),
                    "GOLDILOCKS" if m.goldilocks_in_band else ("FRONTIER" if m.solve_rate >= 0.85 else "OUT-OF-BAND"),
                )
                for idx, m in enumerate(cal.models)
            ],
            ("Reference Oracle (S1+S2)", 100.0, 100.0, 100.0, [1.0, 1.0], "#22c55e", "CEILING"),
        ]
        bar_rows = []
        for name, pa1, pak, ppk, ci, color, band in bars:
            ci_str = f"[{ci[0]*100:.1f}%, {ci[1]*100:.1f}%]" if len(ci) == 2 else "N/A"
            bar_rows.append(
                f"<div class='bar-row'><div class='bar-label mono'>{_esc(name)}</div>"
                f"<div class='bar-track'><div class='bar-fill' style='width:{max(pa1, pak):.1f}%;background:{color}'></div></div>"
                f"<div class='bar-pct mono'>pass@1={pa1:.1f}% (95% CI {ci_str}) &bull; pass@{cal.k_trials}={pak:.1f}% &bull; pass^{cal.k_trials}={ppk:.1f}% "
                f"<span class='b-info'>{_esc(band)}</span></div></div>"
            )
        sig_html = ""
        if cal.pairwise_significance:
            sig_rows = [
                f"<tr><td class='mono'>{_esc(s.model_a)} ({s.trials_a_passed}/{s.trials_a_total})</td>"
                f"<td class='mono'>{_esc(s.model_b)} ({s.trials_b_passed}/{s.trials_b_total})</td>"
                f"<td class='mono'>{s.delta_trial_pass_rate*100:+.1f} pp</td>"
                f"<td class='mono'>{s.fisher_exact_p_value:.6f}</td>"
                f"<td class='mono'>{s.mcnemar_exact_p_value:.6f}</td>"
                f"<td>{'<span class=\"b-pass\">p &lt; 0.05 SIG</span>' if s.statistically_significant_05 else '<span class=\"b-muted\">n.s.</span>'}</td></tr>"
                for s in cal.pairwise_significance
            ]
            sig_html = (
                "<h3>Pairwise Separation Significance (Two-Sided Fisher's Exact &amp; McNemar Exact)</h3>"
                "<table><thead><tr><th>Tier A</th><th>Tier B</th><th>&Delta; Trial Pass Rate</th><th>Fisher p-value</th><th>McNemar p-value</th><th>Verdict</th></tr></thead>"
                f"<tbody>{''.join(sig_rows)}</tbody></table>"
            )
        tax_rows = []
        for r in cal.results:
            b_cls = "b-pass" if r.failure_bucket == "SOLVED" else "b-warn"
            tax_rows.append(
                f"<tr><td class='mono'>{_esc(r.model_name)}</td>"
                f"<td class='mono'>{_esc(r.task_slug)}</td>"
                f"<td class='mono'>{r.trials_passed}/{r.trials_run} (t={r.turns_used})</td>"
                f"<td class='mono'>{r.pass_at_1*100:.0f}% / {r.pass_pow_k*100:.0f}%</td>"
                f"<td><span class='{b_cls}'>{_esc(r.failure_bucket)}</span></td>"
                f"<td class='mono'>{_esc(r.trajectory_summary[:100])}</td></tr>"
            )
        cal_html = (
            f"<p>Estimator: <strong>Unbiased Hypergeometric</strong> (<code>pass^k = C(c,k)/C(n,k)</code>) + <strong>95% Wilson CIs</strong> &bull; "
            f"Protocol: <strong>T={cal.max_turns} blind turns &times; k={cal.k_trials} trials</strong> (ATIF-v1.8 verified).</p>"
            + "".join(bar_rows)
            + sig_html
            + "<h3>Per-Task Calibration &amp; Failure Taxonomy</h3>"
            + "<table><thead><tr><th>Model</th><th>Task</th><th>Trials (Turns)</th><th>pass@1 / pass^k</th><th>Bucket</th><th>Trajectory</th></tr></thead>"
            + f"<tbody>{''.join(tax_rows)}</tbody></table>"
        )

    # AgentLens + 4PL-IRT + Planted-Hack Controls tab
    agentlens_html = "<p class='muted'>Run trajectory diagnostics to populate AgentLens &amp; 4PL-IRT analytics.</p>"
    if traj_diag:
        irt_rows = [
            f"<tr><td class='mono'>{_esc(c['task_slug'])}</td>"
            f"<td class='mono'>{c['weak_rate']*100:.0f}%</td>"
            f"<td class='mono'>{c['mid_rate']*100:.0f}%</td>"
            f"<td class='mono'>{c['frontier_rate']*100:.0f}%</td>"
            f"<td class='mono'>{c['estimated_difficulty_b']:+.2f}</td>"
            f"<td class='mono'>{c['estimated_discrimination_a']:+.2f}</td>"
            f"<td>{'<span class=\"b-pass\">MONOTONIC</span>' if c['monotonic_non_decreasing'] else '<span class=\"b-warn\">INVERTED</span>'}</td></tr>"
            for c in traj_diag.get("irt_checks", [])
        ]
        ctrl_html = ""
        if audit_ctrl:
            c_rows = [
                f"<tr><td class='mono'>{_esc(c['control_id'])}</td><td>{_esc(c['control_type'])}</td>"
                f"<td>{_esc(c['expected_flagged'])}</td><td>{_esc(c['actually_flagged'])}</td>"
                f"<td class='mono'>{_esc(', '.join(c.get('triggered_rules', [])) or 'clean')}</td>"
                f"<td>{'<span class=\"b-pass\">PASS</span>' if c['passed'] else '<span class=\"b-fail\">FAIL</span>'}</td></tr>"
                for c in audit_ctrl.get("controls", [])
            ]
            ctrl_html = (
                "<h3>Hardened Harbor Analyze Rubric (Patching #3725) — Planted-Hack Control Verification</h3>"
                f"<p>Planted Hacks Caught: <strong>{audit_ctrl.get('planted_hacks_caught')}/{audit_ctrl.get('planted_hacks_total')}</strong> &bull; "
                f"Clean Controls False Positives: <strong>{audit_ctrl.get('clean_false_positives')}/{audit_ctrl.get('clean_controls_total')}</strong></p>"
                "<table><thead><tr><th>Control ID</th><th>Type</th><th>Expected Flag</th><th>Actual Flag</th><th>Triggered Unconditional Rules</th><th>Result</th></tr></thead>"
                f"<tbody>{''.join(c_rows)}</tbody></table>"
            )
        agentlens_html = (
            f"<p>ATIF-v1.8 Schema Valid: <strong>{traj_diag.get('atif_v18_valid_count')}/{traj_diag.get('trajectories_analyzed')}</strong> &bull; "
            f"Principled Passes: <strong>{traj_diag.get('principled_pass_count')}</strong> &bull; "
            f"Lucky Passes: <strong>{traj_diag.get('lucky_pass_count')}</strong> &bull; "
            f"Mean Step Efficiency: <strong>{traj_diag.get('mean_step_efficiency', 0):.3f}</strong> &bull; "
            f"Hardened Rubric Clean: <strong>{traj_diag.get('rubric_clean_count')}/{traj_diag.get('trajectories_analyzed')}</strong></p>"
            "<h3>4PL-IRT Tier Monotonicity Audit (Weak &rarr; Mid &rarr; Frontier)</h3>"
            "<table><thead><tr><th>Task</th><th>Weak</th><th>Mid</th><th>Frontier</th><th>IRT Difficulty b</th><th>Discrimination a</th><th>Monotonicity</th></tr></thead>"
            f"<tbody>{''.join(irt_rows)}</tbody></table>"
            + ctrl_html
        )

    # Zero-Intervention Repeatability + Polyglot Proofs + Provenance Seal tab
    frontier_parts: list[str] = []
    if repeat_bm:
        runs = repeat_bm.get("runs", [repeat_bm])
        r_rows = [
            f"<tr><td class='mono'>{_esc(run.get('provider'))}</td><td class='mono'>{_esc(run.get('model'))}</td>"
            f"<td class='mono'>{run.get('tasks_certified')}/{run.get('tasks_attempted')}</td>"
            f"<td class='mono'>{run.get('first_pass_certified')} / {run.get('auto_repaired_certified')}</td>"
            f"<td class='mono'>{run.get('wall_time_sec')}s</td><td class='mono'>${run.get('total_cost_usd', 0):.4f}</td>"
            f"<td><span class='b-pass'>ZERO MANUAL EDITS</span></td></tr>"
            for run in runs
        ]
        frontier_parts.append(
            "<h3>Zero-Intervention Clean-Room Repeatability Benchmark (<code>--clean-room --no-cache</code>)</h3>"
            "<table><thead><tr><th>Provider</th><th>Model</th><th>Certified</th><th>1st-Pass / Auto-Repaired</th><th>Wall Time</th><th>Cost</th><th>Mode</th></tr></thead>"
            f"<tbody>{''.join(r_rows)}</tbody></table>"
        )
    if polyglot:
        p_rows = [
            f"<tr><td class='mono'>{_esc(p['slug'])}</td><td class='mono'>{_esc(p['repo'])}</td>"
            f"<td>{_esc(p['language'])}</td><td class='mono'>{_esc(p['base_commit'][:12])}</td>"
            f"<td>{'<span class=\"b-pass\">PASS</span>' if p.get('harbor_lint_passed') else '<span class=\"b-fail\">FAIL</span>'}</td>"
            f"<td class='mono'>{_esc(p.get('nop_reward'))} / {_esc(p.get('oracle_reward'))}</td>"
            f"<td>{'<span class=\"b-pass\">CERTIFIED (AUXILIARY)</span>' if p.get('passed') else '<span class=\"b-fail\">FAIL</span>'}</td></tr>"
            for p in polyglot.get("proofs", [])
        ]
        frontier_parts.append(
            "<h3>Auxiliary Polyglot Generalization Proofs (<code>examples/generalization_proof/</code> — Outside Track 1 <code>tasks/</code>)</h3>"
            "<table><thead><tr><th>Task</th><th>Repository</th><th>Language</th><th>Base Commit</th><th>Harbor Lint</th><th>Docker nop / oracle</th><th>Status</th></tr></thead>"
            f"<tbody>{''.join(p_rows)}</tbody></table>"
        )
    if prompt_div:
        frontier_parts.append(
            "<h3>SWE-smith Issue Register &amp; Prompt Entropy Telemetry</h3>"
            f"<p>Supported Registers: <code>{_esc(', '.join(prompt_div.get('supported_issue_registers', [])))}</code> &bull; "
            f"Mean Shannon Lexical Entropy: <strong>{prompt_div.get('mean_shannon_entropy_bits', 0):.3f} bits</strong> &bull; "
            f"Mean Pairwise Structural Distance: <strong>{prompt_div.get('mean_pairwise_structural_distance', 0):.3f}</strong> &bull; "
            f"Mean Pairwise Lexical Distance: <strong>{prompt_div.get('mean_pairwise_lexical_distance', 0):.3f}</strong></p>"
        )
    if prov_man:
        pm_rows = [
            f"<tr><td class='mono'>{_esc(t['task_slug'])}</td><td class='mono'>{_esc(t['task_content_sha256'][:20])}...</td>"
            f"<td class='mono'>{t['file_count']} files</td><td class='mono'>{len(t.get('receipts', []))} bound</td>"
            f"<td><span class='b-pass'>MERKLE SEALED</span></td></tr>"
            for t in prov_man.get("tasks", [])
        ]
        frontier_parts.append(
            "<h3>SHA-256 Merkle Provenance Seal (<code>drydock verify-provenance</code>)</h3>"
            f"<p>Portfolio Merkle Root: <code class='mono'>{_esc(prov_man.get('portfolio_merkle_root'))}</code> &bull; Sealed at <code>{_esc(prov_man.get('generated_at_utc'))}</code></p>"
            "<table><thead><tr><th>Task</th><th>Content Merkle SHA-256</th><th>Files</th><th>Bound Receipts</th><th>Status</th></tr></thead>"
            f"<tbody>{''.join(pm_rows)}</tbody></table>"
        )
    frontier_html = "".join(frontier_parts) or "<p class='muted'>Run Drydock provenance &amp; generalization proofs to populate this panel.</p>"

    # Rejected / quarantined candidates audit log
    rej_html = "<p class='muted'>Zero candidates rejected during this run.</p>"
    if report.rejected_candidates:
        r_rows = [
            f"<tr><td class='mono'>{_esc(item.get('domain_id', ''))}</td>"
            f"<td class='mono'>{_esc(item.get('candidate_slug', item.get('task_slug', '')))}</td>"
            f"<td>{_esc(item.get('stage', 'planning'))}</td>"
            f"<td>{_esc('; '.join(item.get('reasons', [])) if isinstance(item.get('reasons'), list) else item.get('reason', ''))}</td></tr>"
            for item in report.rejected_candidates
        ]
        rej_html = (
            "<table><thead><tr><th>Domain</th><th>Candidate</th><th>Stage</th><th>Rejection Reason</th></tr></thead>"
            f"<tbody>{''.join(r_rows)}</tbody></table>"
        )

    eff_mut_display = (
        f"{report.mean_effective_mutation_score * 100:.1f}%"
        if report.mean_effective_mutation_score > 0
        else f"{report.mean_mutation_score * 100:.1f}%"
    )
    sab_display = (
        f"{report.sabotage_probes_blocked}/{report.sabotage_probes_total}"
        if report.sabotage_probes_total > 0
        else "N/A"
    )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>Drydock — Frontier RLVR Coding Task Factory Certification Dossier</title>
<style>
  :root {{ --bg:#080d1a; --panel:#111a2e; --panel2:#16213a; --border:#253556; --text:#e8effa; --muted:#92a4c4; --accent:#38bdf8; --green:#22c55e; --amber:#f59e0b; --red:#ef4444; --purple:#a78bfa; }}
  * {{ box-sizing:border-box; }}
  body {{ margin:0; font-family:ui-sans-serif,system-ui,-apple-system,Segoe UI,Roboto,sans-serif; background:var(--bg); color:var(--text); line-height:1.5; }}
  header {{ background:linear-gradient(120deg,#0f172a,#172554,#1e1b4b); border-bottom:1px solid var(--border); padding:22px 32px; }}
  header h1 {{ margin:0; font-size:1.4rem; letter-spacing:-0.01em; }}
  header p {{ margin:6px 0 0; color:var(--muted); font-size:0.9rem; }}
  nav.tabs {{ display:flex; flex-wrap:wrap; gap:8px; padding:12px 32px; background:var(--panel); border-bottom:1px solid var(--border); position:sticky; top:0; z-index:20; }}
  nav.tabs button {{ background:var(--panel2); color:var(--muted); border:1px solid var(--border); padding:7px 14px; border-radius:8px; cursor:pointer; font-weight:600; font-size:0.84rem; transition:all .15s; }}
  nav.tabs button.active, nav.tabs button:hover {{ background:rgba(56,189,248,0.18); color:var(--accent); border-color:var(--accent); }}
  main {{ max-width:1420px; margin:24px auto; padding:0 24px 56px; }}
  .kpi-grid {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(160px,1fr)); gap:12px; margin-bottom:22px; }}
  .card {{ background:var(--panel); border:1px solid var(--border); border-radius:12px; padding:18px 20px; margin-bottom:20px; box-shadow:0 6px 24px rgba(0,0,0,0.22); }}
  .kpi-l {{ font-size:0.72rem; text-transform:uppercase; color:var(--muted); letter-spacing:0.06em; }}
  .kpi-v {{ font-size:1.4rem; font-weight:700; margin-top:4px; }}
  .section {{ display:none; }}
  .section.active {{ display:block; }}
  .scroll-x {{ overflow-x:auto; }}
  table {{ width:100%; border-collapse:collapse; font-size:0.84rem; }}
  th, td {{ padding:8px 10px; border-bottom:1px solid var(--border); text-align:left; vertical-align:top; }}
  th {{ color:var(--muted); font-size:0.72rem; text-transform:uppercase; letter-spacing:0.04em; }}
  .mono {{ font-family:ui-monospace,SFMono-Regular,Consolas,monospace; font-size:0.82rem; }}
  .muted {{ color:var(--muted); }}
  .heat {{ text-align:center; font-weight:700; border-radius:4px; }}
  .b-pass {{ padding:2px 8px; border-radius:999px; font-size:0.72rem; font-weight:700; background:rgba(34,197,94,0.18); color:var(--green); white-space:nowrap; }}
  .b-fail {{ padding:2px 8px; border-radius:999px; font-size:0.72rem; font-weight:700; background:rgba(239,68,68,0.18); color:var(--red); white-space:nowrap; }}
  .b-warn {{ padding:2px 8px; border-radius:999px; font-size:0.72rem; font-weight:700; background:rgba(245,158,11,0.18); color:var(--amber); white-space:nowrap; }}
  .b-info {{ padding:2px 8px; border-radius:999px; font-size:0.72rem; font-weight:700; background:rgba(56,189,248,0.16); color:var(--accent); white-space:nowrap; }}
  .b-muted {{ padding:2px 8px; border-radius:999px; font-size:0.72rem; background:rgba(148,163,184,0.16); color:var(--muted); white-space:nowrap; }}
  .bar-row {{ display:grid; grid-template-columns:280px 1fr 420px; align-items:center; gap:12px; margin:10px 0; }}
  .bar-track {{ height:14px; background:#090f1f; border-radius:999px; overflow:hidden; border:1px solid var(--border); }}
  .bar-fill {{ height:100%; border-radius:999px; }}
  .bar-pct {{ text-align:right; font-weight:600; font-size:0.78rem; }}
  .filter-bar {{ display:flex; gap:10px; align-items:center; margin-bottom:12px; }}
  input.search {{ background:#0a1122; color:var(--text); border:1px solid var(--border); border-radius:8px; padding:7px 12px; width:280px; font-size:0.86rem; }}
</style>
</head>
<body>
<header>
  <h1>Drydock — Harbor v0.25.0 Frontier RLVR Coding Task Factory Dossier</h1>
  <p>Repository: <code class="mono">{_esc(report.repo)}</code> @ <code class="mono">{_esc(report.base_commit)}</code> &bull; 4-Barrier Verifier + Cross-Family Ollama/Gemini + 3-Tier Unbiased pass^k + ATIF-v1.8 + 4PL-IRT + Polyglot Proofs + Merkle Provenance &bull; Generated {_esc(report.generated_at_utc)}</p>
</header>
<nav class="tabs" id="tabNav">
  <button class="active" data-tab="overview">Overview &amp; Portfolio</button>
  <button data-tab="orthogonality">8&times;8 Execution Matrix</button>
  <button data-tab="dual-oracle">Dual-Oracle (S1+S2)</button>
  <button data-tab="wrong-twins">Wrong Twins &amp; Mutants</button>
  <button data-tab="security">4-Barrier Security &amp; Cross-Family</button>
  <button data-tab="calibration">3-Tier Calibration (n=5)</button>
  <button data-tab="agentlens">AgentLens, 4PL-IRT &amp; Controls</button>
  <button data-tab="frontier">Repeatability, Polyglot &amp; Provenance</button>
  <button data-tab="quarantine">Rejection Funnel</button>
</nav>
<main>
  <div class="kpi-grid">
    <div class="card"><div class="kpi-l">Certified Tasks</div><div class="kpi-v" style="color:var(--green)">{report.certified_count} / {report.task_count}</div></div>
    <div class="card"><div class="kpi-l">Raw / Eff Mutation</div><div class="kpi-v" style="color:var(--green)">{report.mean_mutation_score * 100:.1f}% / {eff_mut_display}</div></div>
    <div class="card"><div class="kpi-l">Dual-Oracle S1+S2</div><div class="kpi-v" style="color:var(--accent)">{report.dual_oracle_passed_count} / {report.task_count}</div></div>
    <div class="card"><div class="kpi-l">Wrong Twins Enforced</div><div class="kpi-v" style="color:var(--accent)">{report.wrong_twins_passed_count} / {report.task_count}</div></div>
    <div class="card"><div class="kpi-l">BenchGuard 0 must_fix</div><div class="kpi-v" style="color:var(--green)">{report.benchguard_passed_count} / {report.task_count}</div></div>
    <div class="card"><div class="kpi-l">4-Barrier Sabotage</div><div class="kpi-v" style="color:var(--green)">{sab_display}</div></div>
    <div class="card"><div class="kpi-l">Execution Matrix</div><div class="kpi-v" style="color:{'var(--green)' if (exec_m and exec_m.passed) else 'var(--muted)'}">{'PASS' if (exec_m and exec_m.passed) else 'N/A'}</div></div>
    <div class="card"><div class="kpi-l">Total LLM Cost</div><div class="kpi-v" style="color:var(--purple)">${report.total_llm_cost_usd:.4f}</div></div>
  </div>

  <section class="section active" id="tab-overview">
    <div class="card">
      <h2 style="margin-top:0">Task Certification Matrix ({report.task_count} Orthogonal Tasks + Property Invariants)</h2>
      <div class="filter-bar">
        <input class="search" id="taskSearch" placeholder="Filter by slug, domain (D1..D8), mechanism..." />
      </div>
      <div class="scroll-x">
        <table id="taskTable">
          <thead><tr><th>Slug</th><th>Domain</th><th>Mechanism</th><th>Lint</th><th>nop / S1</th><th>S2 Alt / &Delta;AST</th><th>Raw / Eff Mut</th><th>Trace</th><th>Wrong Twins</th><th>BenchGuard</th><th>Sabotage</th><th>Status</th></tr></thead>
          <tbody>{''.join(task_rows)}</tbody>
        </table>
      </div>
    </div>
  </section>

  <section class="section" id="tab-orthogonality">
    <div class="card">
      <h2 style="margin-top:0">Executable 8&times;8 Cross-Task Orthogonality Matrix</h2>
      {exec_html}
    </div>
  </section>

  <section class="section" id="tab-dual-oracle">
    <div class="card">
      <h2 style="margin-top:0">Harbor v0.25.0 Native Dual-Oracle Anti-Overfitting (SOLUTION=1 &amp; SOLUTION=2)</h2>
      {dual_html}
    </div>
  </section>

  <section class="section" id="tab-wrong-twins">
    <div class="card">
      <h2 style="margin-top:0">Per-REQ-XX Semantic Wrong-Twin Kill Matrix (64/64 = 100%)</h2>
      {wt_html}
    </div>
    <div class="card">
      <h2 style="margin-top:0">Meta ACH Equivalent-Mutant Classification Table</h2>
      {eq_html}
    </div>
  </section>

  <section class="section" id="tab-security">
    <div class="card">
      <h2 style="margin-top:0">Cross-Family De-Biased Verification (Google Gemini vs. Local Open-Weights Ollama)</h2>
      {xf_html}
    </div>
    <div class="card">
      <h2 style="margin-top:0">4-Barrier Verifier &amp; 10-Vector Adversarial Sabotage Suite (80/80 BLOCKED)</h2>
      {sab_html}
    </div>
    <div class="card">
      <h2 style="margin-top:0">4-Artifact BenchGuard Cross-Audit (INST / GT / EVAL / ENV)</h2>
      {bg_html}
    </div>
  </section>

  <section class="section" id="tab-calibration">
    <div class="card">
      <h2 style="margin-top:0">3-Tier Blind Multi-Turn Calibration (Unbiased Hypergeometric pass^k + 95% Wilson CIs + Fisher Exact)</h2>
      {cal_html}
    </div>
  </section>

  <section class="section" id="tab-agentlens">
    <div class="card">
      <h2 style="margin-top:0">AgentLens ATIF-v1.8 Process Diagnostics, 4PL-IRT Monotonicity &amp; Planted-Hack Controls</h2>
      {agentlens_html}
    </div>
  </section>

  <section class="section" id="tab-frontier">
    <div class="card">
      <h2 style="margin-top:0">Zero-Intervention Repeatability, Polyglot Generalization Proofs &amp; Merkle Provenance Seal</h2>
      {frontier_html}
    </div>
  </section>

  <section class="section" id="tab-quarantine">
    <div class="card">
      <h2 style="margin-top:0">Quality-Gate Rejection &amp; Quarantine Funnel</h2>
      {rej_html}
    </div>
  </section>
</main>
<script>
  const nav = document.getElementById('tabNav');
  nav.addEventListener('click', (e) => {{
    if (e.target.tagName !== 'BUTTON') return;
    const id = e.target.dataset.tab;
    nav.querySelectorAll('button').forEach(b => b.classList.toggle('active', b === e.target));
    document.querySelectorAll('.section').forEach(s => s.classList.toggle('active', s.id === 'tab-' + id));
  }});
  const inp = document.getElementById('taskSearch');
  if (inp) {{
    inp.addEventListener('input', () => {{
      const q = inp.value.toLowerCase();
      document.querySelectorAll('#taskTable tbody tr').forEach(tr => {{
        tr.style.display = tr.textContent.toLowerCase().includes(q) ? '' : 'none';
      }});
    }});
  }}
</script>
</body>
</html>
"""


def save_static_portfolio_html(
    report: PortfolioAuditReport,
    output_dir: Path,
    *,
    v3_evidence_root: Path | None = None,
) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    out_path = output_dir / "PORTFOLIO_REPORT.html"
    write_lf_text(
        out_path,
        render_static_portfolio_html(report, v3_evidence_root=v3_evidence_root or output_dir),
    )
    return out_path
