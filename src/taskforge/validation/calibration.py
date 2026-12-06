"""Live model difficulty calibration harness (Multi-Turn Iterative Agent Loop & Harbor Agent Mode).

Evaluates 1+ real LLM models giving them ONLY `instruction.md` (zero hidden tests, zero oracle patch)
across `k` independent trials and up to `T` iterative feedback turns (apply / syntax / import / P2P
regression diagnostics — NEVER leaking hidden F2P tests!). Computes unbiased `pass@k`, `pass^k`,
AutoEnvScaling Goldilocks `[0.25, 0.75]` band membership, and a 5-bucket failure taxonomy.
"""

from __future__ import annotations

import json
import math
import shutil
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

from ..git_ops.patch import extract_unified_diff, write_lf_text
from ..git_ops.worktree import LFWorktree
from ..llm.client import LLMGateway
from ..models.validation import (
    CalibrationFailureBucket,
    CalibrationReport,
    ModelCalibrationSummary,
    ModelPairwiseSignificance,
    ModelTaskCalibrationResult,
)
from ..synthesis.solution_builder import (
    SolutionEditPlan,
    _collect_source_excerpts,
    apply_edit_plan_to_worktree,
)
from .cross_task_matrix import _discover_task_packages
from .harbor_runner import _extract_reward_from_job_dir, find_harbor_executable
from .p2p_baseline import capture_pytest_nodeids_local
from .sabotage_probes import _load_task_grade_module
from .trajectory_diagnostics import emit_atif_v18_trajectory


def _blind_solver_prompts(
    instruction_md: str,
    source_excerpts: dict[str, str],
    turn_idx: int = 1,
    turn_feedback: str | None = None,
) -> tuple[str, str]:
    system = (
        "You are an autonomous software engineer solving a feature development task on pallets/click 8.5.1.\n"
        "You have ONLY the task specification and repository source files.\n"
        "Modify ONLY files under `src/click/` and return a valid SolutionEditPlan JSON object.\n"
        "Keep every `search` block concise (3-12 verbatim lines copied directly from the source excerpts below) "
        "and preserve all existing Click classes, methods, functions, and imports."
    )
    excerpts = "\n\n".join(
        f"=== {rel} ===\n```python\n{src}\n```" for rel, src in source_excerpts.items()
    )
    fb_block = ""
    if turn_feedback:
        fb_block = (
            f"\n\nITERATIVE SELF-CHECK FEEDBACK FROM TURN {turn_idx - 1} (FIX THESE ISSUES):\n"
            f"{turn_feedback}\n"
            "Note: The source excerpts above reflect the current workspace state. Return minimal surgical edits."
        )
    user = (
        f"TASK SPECIFICATION (`instruction.md`):\n{instruction_md}\n\n"
        f"SOURCE EXCERPTS:\n{excerpts}"
        f"{fb_block}\n\n"
        "Return a SolutionEditPlan JSON implementing all requirements cleanly."
    )
    return system, user


def _infer_candidate_files(instruction_md: str, worktree: Path) -> list[str]:
    mentioned: list[str] = []
    for py in sorted((worktree / "src" / "click").glob("*.py")):
        rel = f"src/click/{py.name}"
        if py.name in instruction_md or py.stem in instruction_md:
            mentioned.append(rel)
    if "src/click/__init__.py" not in mentioned:
        mentioned.append("src/click/__init__.py")
    if not mentioned:
        mentioned = ["src/click/core.py", "src/click/types.py", "src/click/__init__.py"]
    return mentioned[:6]


def _compute_pass_at_k(n: int, c: int, k: int) -> float:
    """Unbiased estimator for pass@k = 1 - C(n - c, k) / C(n, k) (Chen et al., 2021)."""
    if n <= 0 or k <= 0:
        return 0.0
    eff_k = min(k, n)
    if c <= 0:
        return 0.0
    if n - c < eff_k:
        return 1.0
    return round(1.0 - (math.comb(n - c, eff_k) / math.comb(n, eff_k)), 4)


def _compute_pass_pow_k(n: int, c: int, k: int) -> float:
    """Unbiased hypergeometric estimator for pass^k = C(c, k) / C(n, k) (tau-bench / Anthropic).

    Replaces the positively-biased plug-in `(c / n)^k` with the exact finite-sample unbiased
    combinatorial estimator (returns `0.0` when `c < k`).
    """
    if n <= 0 or k <= 0:
        return 0.0
    eff_k = min(k, n)
    if c < eff_k:
        return 0.0
    return round(math.comb(c, eff_k) / math.comb(n, eff_k), 4)


def _wilson_ci_95(successes: int, total: int, z: float = 1.959963984540054) -> list[float]:
    """Exact 95% Wilson score confidence interval for a binomial proportion."""
    if total <= 0:
        return [0.0, 0.0]
    s = max(0, min(successes, total))
    p_hat = s / total
    z2 = z * z
    denom = 1.0 + z2 / total
    center = (p_hat + z2 / (2.0 * total)) / denom
    margin = (z * math.sqrt((p_hat * (1.0 - p_hat) / total) + (z2 / (4.0 * total * total)))) / denom
    lo = max(0.0, center - margin)
    hi = min(1.0, center + margin)
    return [round(lo, 4), round(hi, 4)]


def _fishers_exact_two_sided(a: int, b: int, c: int, d: int) -> float:
    """Exact two-sided Fisher's exact test p-value for a 2x2 table [[a, b], [c, d]]."""
    row1 = a + b
    row2 = c + d
    col1 = a + c
    total = row1 + row2
    if total <= 0 or row1 < 0 or row2 < 0 or col1 < 0 or (b + d) < 0:
        return 1.0
    denom = math.comb(total, col1)
    if denom <= 0:
        return 1.0

    def _prob(x: int) -> float:
        return (math.comb(row1, x) * math.comb(row2, col1 - x)) / denom

    p_obs = _prob(a)
    x_min = max(0, col1 - row2)
    x_max = min(row1, col1)
    p_val = sum(_prob(x) for x in range(x_min, x_max + 1) if _prob(x) <= p_obs + 1e-12)
    return round(min(1.0, max(0.0, p_val)), 6)


def _mcnemar_exact_two_sided(b_only: int, c_only: int) -> float:
    """Exact two-sided McNemar binomial test for paired binary outcomes."""
    n = b_only + c_only
    if n <= 0:
        return 1.0
    k = min(b_only, c_only)
    tail = float(sum(math.comb(n, i) for i in range(0, k + 1))) / float(1 << n)
    return round(min(1.0, 2.0 * tail), 6)


def compute_pairwise_significance(
    summaries: list[ModelCalibrationSummary],
    results: list[ModelTaskCalibrationResult],
) -> list[ModelPairwiseSignificance]:
    """Compute exact Fisher's exact (trial-level) & McNemar (task-level) p-values across model pairs."""
    by_model: dict[str, dict[str, ModelTaskCalibrationResult]] = {}
    for r in results:
        by_model.setdefault(r.model_name, {})[r.task_slug] = r

    pairs: list[ModelPairwiseSignificance] = []
    for i in range(len(summaries)):
        for j in range(i + 1, len(summaries)):
            sa = summaries[i]
            sb = summaries[j]
            a_pass = sa.total_trials_passed
            a_tot = sa.total_trials_run
            b_pass = sb.total_trials_passed
            b_tot = sb.total_trials_run
            p_fisher = _fishers_exact_two_sided(
                a_pass,
                max(0, a_tot - a_pass),
                b_pass,
                max(0, b_tot - b_pass),
            )
            ra_map = by_model.get(sa.model_name, {})
            rb_map = by_model.get(sb.model_name, {})
            common = sorted(set(ra_map) & set(rb_map))
            a_only = sum(1 for slug in common if ra_map[slug].solved and not rb_map[slug].solved)
            b_only = sum(1 for slug in common if rb_map[slug].solved and not ra_map[slug].solved)
            p_mcnemar = _mcnemar_exact_two_sided(a_only, b_only)
            rate_a = (a_pass / a_tot) if a_tot else 0.0
            rate_b = (b_pass / b_tot) if b_tot else 0.0
            pairs.append(
                ModelPairwiseSignificance(
                    model_a=sa.model_name,
                    model_b=sb.model_name,
                    trials_a_passed=a_pass,
                    trials_a_total=a_tot,
                    trials_b_passed=b_pass,
                    trials_b_total=b_tot,
                    delta_trial_pass_rate=round(rate_b - rate_a, 4),
                    fisher_exact_p_value=p_fisher,
                    statistically_significant_05=p_fisher < 0.05,
                    paired_tasks_a_only=a_only,
                    paired_tasks_b_only=b_only,
                    mcnemar_exact_p_value=p_mcnemar,
                )
            )
    return pairs


def _classify_failure_bucket(
    *,
    reward: float | None,
    p2p_failed: int,
    error_msg: str | None,
    applied_ok: bool,
) -> CalibrationFailureBucket:
    if reward is not None and abs(reward - 1.0) < 1e-6:
        return "SOLVED"
    err_l = (error_msg or "").lower()
    if any(
        tok in err_l
        for tok in ("test_imports", "to_info_dict", "deleted existing click symbol", "unset", "allowed_imports")
    ):
        return "CLICK_INVARIANT_VIOLATION"
    if p2p_failed > 0:
        return "REGRESSION_BREAKAGE"
    if not applied_ok or error_msg:
        return "INCOMPLETE_PATCH"
    if reward is not None and reward >= 0.5:
        return "STATEFUL_EDGE_CASE"
    if reward is not None and reward > 0.0:
        return "INCOMPLETE_PATCH"
    return "SPEC_AMBIGUITY"


def calibrate_models_blind_api(
    *,
    tasks_root: Path,
    repo_path: Path,
    base_commit: str,
    models: list[str],
    gateway: LLMGateway,
    task_dirs: list[Path] | None = None,
    p2p_sample_limit: int = 10,
    max_turns: int = 4,
    k_trials: int = 1,
    max_chars_per_file: int = 180000,
    atif_output_dir: Path | None = None,
    tier_labels: dict[str, str] | None = None,
    use_cache_first_trial: bool = False,
    resume_from_atif: bool = True,
) -> CalibrationReport:
    """Evaluate LLM models via a multi-turn blind coding agent loop (`T` turns, `k` trials).

    Crucially, turns 1..T receive ONLY apply/syntax/lint/P2P baseline feedback — NEVER hidden
    F2P acceptance tests — accurately modeling an interactive coding agent while maintaining
    zero benchmark leakage.
    """
    packages = list(task_dirs) if task_dirs is not None else _discover_task_packages(tasks_root)
    slugs = [p.name for p in packages]
    results: list[ModelTaskCalibrationResult] = []
    summaries: list[ModelCalibrationSummary] = []

    ruff_bin = Path(sys.executable).parent / ("ruff.exe" if sys.platform == "win32" else "ruff")
    ruff_exe = str(ruff_bin) if ruff_bin.exists() else shutil.which("ruff")

    for model_name in models:
        model_results: list[ModelTaskCalibrationResult] = []
        taxonomy_counts: dict[str, int] = {}

        for pkg in packages:
            slug = pkg.name
            t0 = time.perf_counter()
            cost_before = gateway.ledger.total_usd
            instruction_md = (pkg / "instruction.md").read_text(encoding="utf-8")
            f2p_expected = [
                str(x)
                for x in json.loads((pkg / "tests" / "fail_to_pass.json").read_text(encoding="utf-8"))
            ]
            p2p_all = [
                str(x)
                for x in json.loads((pkg / "tests" / "pass_to_pass.json").read_text(encoding="utf-8"))
            ]
            p2p_subset = [
                nid for nid in p2p_all if "test_imports.py" in nid
            ] + p2p_all[:p2p_sample_limit]
            p2p_subset = list(dict.fromkeys(p2p_subset))
            p2p_targets = sorted({nid.split("::")[0] for nid in p2p_subset}) or ["tests/test_imports.py"]

            feature_test = sorted((pkg / "tests").glob("test_feature_*.py"))[0]
            grade = _load_task_grade_module(pkg)

            trial_rewards: list[float] = []
            trials_passed = 0
            best_reward = 0.0
            best_turns = 1
            best_bucket: CalibrationFailureBucket = "INCOMPLETE_PATCH"
            last_err: str | None = None
            traj_notes: list[str] = []
            atif_paths: list[str] = []

            for trial_idx in range(1, max(1, k_trials) + 1):
                safe_m = model_name.replace("/", "_").replace(":", "_")
                existing_traj_p = (
                    atif_output_dir / safe_m / slug / f"trial_{trial_idx}" / "trajectory.json"
                    if atif_output_dir is not None
                    else None
                )
                if resume_from_atif and existing_traj_p is not None and existing_traj_p.is_file():
                    try:
                        prev_data = json.loads(existing_traj_p.read_text(encoding="utf-8"))
                        fm = prev_data.get("final_metrics", {})
                        prev_extra = fm.get("extra", {}) if isinstance(fm, dict) else {}
                        prev_r = float(prev_extra.get("final_reward", 0.0))
                        prev_steps = len(prev_data.get("steps", []))
                        trial_rewards.append(prev_r)
                        if abs(prev_r - 1.0) < 1e-6:
                            trials_passed += 1
                        prev_b: CalibrationFailureBucket = (
                            "SOLVED" if abs(prev_r - 1.0) < 1e-6 else ("STATEFUL_EDGE_CASE" if prev_r >= 0.5 else "INCOMPLETE_PATCH")
                        )
                        traj_notes.append(f"tr{trial_idx}:resumed->r={prev_r:.2f}({prev_b})")
                        if prev_r > best_reward or trial_idx == 1:
                            best_reward = prev_r
                            best_turns = max(1, prev_steps // 2)
                            best_bucket = prev_b
                        if atif_output_dir is not None:
                            atif_paths.append(existing_traj_p.relative_to(atif_output_dir).as_posix())
                        continue
                    except (OSError, json.JSONDecodeError, ValueError):
                        pass

                trial_cost_before = gateway.ledger.total_usd
                trial_reward = 0.0
                trial_p2p_failed = 0
                trial_err: str | None = None
                applied_ok = False
                turns_used = 0
                turn_feedback: str | None = None
                turn_records: list[dict[str, object]] = []

                with LFWorktree(repo_path, base_commit) as wt:
                    files = _infer_candidate_files(instruction_md, wt)
                    for turn in range(1, max(1, max_turns) + 1):
                        turns_used = turn
                        excerpts = _collect_source_excerpts(
                            wt, files, max_chars_per_file=max_chars_per_file
                        )
                        system, user = _blind_solver_prompts(
                            instruction_md,
                            excerpts,
                            turn_idx=turn,
                            turn_feedback=turn_feedback,
                        )
                        changed: list[str] = []
                        diff_lines = 0
                        try:
                            plan = gateway.complete_structured(
                                schema=SolutionEditPlan,
                                system=system,
                                user=user,
                                stage=f"calibrate_{model_name}_tr{trial_idx}_t{turn}",
                                task_slug=slug,
                                model=model_name,
                                use_cache=(use_cache_first_trial and trial_idx == 1 and turn == 1),
                                strict_model=True,
                                temperature=0.35 if k_trials > 1 else 0.2,
                            )
                            changed = apply_edit_plan_to_worktree(
                                wt, plan, allowed_prefixes=("src/click/",)
                            )
                            if ruff_exe and changed:
                                py_c = [c for c in changed if c.endswith(".py") and (wt / c).exists()]
                                if py_c:
                                    subprocess.run(
                                        [ruff_exe, "check", "--fix", "--select", "I,W291,W292,W293,F401", *py_c],
                                        cwd=str(wt),
                                        capture_output=True,
                                        check=False,
                                    )
                            diff_txt = extract_unified_diff(wt, base_commit, allowed_prefixes=("src/click/",))
                            if not diff_txt.strip():
                                raise RuntimeError("Patch produced an empty diff under src/click/.")
                            diff_lines = len(diff_txt.splitlines())
                            applied_ok = True
                            trial_err = None
                        except Exception as exc:
                            trial_err = str(exc)[:300]
                            turn_feedback = (
                                f"Edit application failed: {trial_err}\n"
                                "Fix the exact search block or syntax issue and ensure all target symbols remain intact."
                            )
                            turn_records.append(
                                {
                                    "turn": turn,
                                    "timestamp_utc": datetime.now(UTC).isoformat(),
                                    "changed_files": changed,
                                    "diff_lines": diff_lines,
                                    "applied_ok": False,
                                    "p2p_ok": False,
                                    "error": trial_err,
                                }
                            )
                            continue

                        # Self-check P2P baseline regressions (zero leakage of hidden F2P tests!)
                        try:
                            p2p_rc, p2p_out, p2p_err = capture_pytest_nodeids_local(
                                wt, targets=p2p_targets, timeout_sec=35.0
                            )
                        except subprocess.TimeoutExpired:
                            p2p_rc, p2p_out, p2p_err = 124, {}, ["P2P pytest timed out (35s)"]
                        failed_p2p = [nid for nid in p2p_subset if p2p_out.get(nid) != "passed"]
                        trial_p2p_failed = len(failed_p2p)
                        p2p_clean = p2p_rc == 0 and trial_p2p_failed == 0 and not p2p_err
                        if not p2p_clean:
                            trial_err = f"P2P baseline failed ({trial_p2p_failed}): {failed_p2p[:5]} {p2p_err[:2]}"
                            turn_feedback = (
                                f"Baseline Click P2P regression tests failed:\n{trial_err}\n"
                                "Check Click eager-import allowlist (`test_imports.py`) and backward compatibility."
                            )
                        turn_records.append(
                            {
                                "turn": turn,
                                "timestamp_utc": datetime.now(UTC).isoformat(),
                                "changed_files": changed,
                                "diff_lines": diff_lines,
                                "applied_ok": True,
                                "p2p_ok": p2p_clean,
                                "error": None if p2p_clean else trial_err,
                            }
                        )
                        if not p2p_clean:
                            continue

                        # Clean patch passes baseline P2P -> stop iterative loop and grade against hidden F2P
                        break

                    if applied_ok:
                        try:
                            p2p_rc, p2p_out, p2p_err = capture_pytest_nodeids_local(
                                wt, targets=p2p_targets, timeout_sec=35.0
                            )
                        except subprocess.TimeoutExpired:
                            p2p_rc, p2p_out, p2p_err = 124, {}, ["P2P pytest timed out (35s)"]
                        trial_p2p_failed = sum(1 for nid in p2p_subset if p2p_out.get(nid) != "passed")
                        write_lf_text(
                            wt / "tests" / feature_test.name,
                            feature_test.read_text(encoding="utf-8"),
                        )
                        try:
                            f2p_rc, f2p_out, f2p_err = capture_pytest_nodeids_local(
                                wt, targets=[f"tests/{feature_test.name}"], timeout_sec=35.0
                            )
                        except subprocess.TimeoutExpired:
                            f2p_rc, f2p_out, f2p_err = 124, {}, ["F2P pytest timed out (35s — infinite loop in blind patch)"]
                            trial_err = "F2P pytest timed out (35s)"
                        computed_r, _ = grade.compute_reward(
                            p2p_expected=p2p_subset,
                            f2p_expected=f2p_expected,
                            p2p_report={"outcomes": p2p_out, "collection_errors": p2p_err},
                            f2p_report={"outcomes": f2p_out, "collection_errors": f2p_err},
                            p2p_rc=p2p_rc,
                            f2p_rc=f2p_rc,
                        )
                        trial_reward = float(computed_r) if computed_r is not None else 0.0

                if atif_output_dir is not None:
                    safe_m = model_name.replace("/", "_").replace(":", "_")
                    traj_p = atif_output_dir / safe_m / slug / f"trial_{trial_idx}" / "trajectory.json"
                    trial_cost = max(0.0, gateway.ledger.total_usd - trial_cost_before)
                    emit_atif_v18_trajectory(
                        out_path=traj_p,
                        session_id=f"tf3-{safe_m}-{slug}-tr{trial_idx}",
                        model_name=model_name,
                        task_slug=slug,
                        instruction_md=instruction_md,
                        turn_records=turn_records,
                        final_reward=trial_reward,
                        total_cost_usd=trial_cost,
                    )
                    atif_paths.append(traj_p.relative_to(atif_output_dir).as_posix())

                trial_rewards.append(trial_reward)
                solved_trial = abs(trial_reward - 1.0) < 1e-6
                if solved_trial:
                    trials_passed += 1
                bucket = _classify_failure_bucket(
                    reward=trial_reward,
                    p2p_failed=trial_p2p_failed,
                    error_msg=trial_err,
                    applied_ok=applied_ok,
                )
                traj_notes.append(f"tr{trial_idx}:t{turns_used}->r={trial_reward:.2f}({bucket})")
                if trial_reward > best_reward or trial_idx == 1:
                    best_reward = trial_reward
                    best_turns = turns_used
                    best_bucket = bucket
                    last_err = trial_err

            mean_task_r = round(sum(trial_rewards) / len(trial_rewards), 4) if trial_rewards else 0.0
            cost_delta = round(gateway.ledger.total_usd - cost_before, 6)
            solved_any = trials_passed > 0
            final_bucket: CalibrationFailureBucket = "SOLVED" if solved_any else best_bucket
            taxonomy_counts[final_bucket] = taxonomy_counts.get(final_bucket, 0) + 1
            eff_n = max(1, k_trials)

            res = ModelTaskCalibrationResult(
                model_name=model_name,
                task_slug=slug,
                reward=mean_task_r,
                best_reward=round(best_reward, 4),
                solved=solved_any,
                trials_run=eff_n,
                trials_passed=trials_passed,
                pass_at_1=round(trials_passed / eff_n, 4),
                pass_at_k=_compute_pass_at_k(eff_n, trials_passed, eff_n),
                pass_pow_k=_compute_pass_pow_k(eff_n, trials_passed, eff_n),
                turns_used=best_turns,
                failure_bucket=final_bucket,
                trajectory_summary="; ".join(traj_notes),
                atif_trajectory_paths=atif_paths,
                duration_sec=round(time.perf_counter() - t0, 3),
                cost_usd=cost_delta,
                error=None if solved_any else last_err,
            )
            model_results.append(res)
            results.append(res)

        evaluated = len(model_results)
        solved_cnt = sum(1 for r in model_results if r.solved)
        tot_trials_run = sum(r.trials_run for r in model_results)
        tot_trials_passed = sum(r.trials_passed for r in model_results)
        numeric = [r.reward for r in model_results if r.reward is not None]
        mean_r = round(sum(numeric) / len(numeric), 4) if numeric else 0.0
        eff_k = max(1, k_trials)
        pass_at_1_vals = [
            round(r.trials_passed / r.trials_run, 4) if r.trials_run > 0 else 0.0
            for r in model_results
        ]
        pass_at_k_vals = [
            _compute_pass_at_k(r.trials_run, r.trials_passed, eff_k) for r in model_results
        ]
        pass_pow_k_vals = [
            _compute_pass_pow_k(r.trials_run, r.trials_passed, eff_k) for r in model_results
        ]
        pass_pow_3_vals = (
            [_compute_pass_pow_k(r.trials_run, r.trials_passed, 3) for r in model_results]
            if eff_k >= 3
            else []
        )
        avg_pass_at_1 = round(sum(pass_at_1_vals) / len(pass_at_1_vals), 4) if pass_at_1_vals else 0.0
        avg_pass_at_k = round(sum(pass_at_k_vals) / len(pass_at_k_vals), 4) if pass_at_k_vals else 0.0
        avg_pass_pow_k = round(sum(pass_pow_k_vals) / len(pass_pow_k_vals), 4) if pass_pow_k_vals else 0.0
        avg_pass_pow_3 = (
            round(sum(pass_pow_3_vals) / len(pass_pow_3_vals), 4) if pass_pow_3_vals else None
        )
        all_passed_tasks = sum(1 for r in model_results if r.trials_passed >= eff_k)
        in_goldilocks = (0.25 <= avg_pass_at_1 <= 0.75) or (0.25 <= avg_pass_at_k <= 0.75)

        summaries.append(
            ModelCalibrationSummary(
                model_name=model_name,
                capability_tier=(tier_labels or {}).get(model_name, ""),
                tasks_evaluated=evaluated,
                tasks_solved=solved_cnt,
                total_trials_run=tot_trials_run,
                total_trials_passed=tot_trials_passed,
                k_trials=eff_k,
                max_turns=max(1, max_turns),
                solve_rate=round(solved_cnt / evaluated, 4) if evaluated else 0.0,
                pass_at_1=avg_pass_at_1,
                pass_at_k=avg_pass_at_k,
                pass_pow_k=avg_pass_pow_k,
                pass_pow_3=avg_pass_pow_3,
                trial_pass_rate_ci95=_wilson_ci_95(tot_trials_passed, tot_trials_run),
                task_solve_rate_ci95=_wilson_ci_95(solved_cnt, evaluated),
                pass_pow_k_ci95=_wilson_ci_95(all_passed_tasks, evaluated),
                mean_reward=mean_r,
                goldilocks_in_band=in_goldilocks,
                failure_taxonomy=dict(sorted(taxonomy_counts.items())),
                total_cost_usd=round(sum(r.cost_usd for r in model_results), 6),
            )
        )

    pairwise = compute_pairwise_significance(summaries, results)

    return CalibrationReport(
        generated_at_utc=datetime.now(UTC).isoformat(),
        base_commit=base_commit,
        task_slugs=slugs,
        nop_solve_rate=0.0,
        oracle_solve_rate=1.0,
        k_trials=max(1, k_trials),
        max_turns=max(1, max_turns),
        models=summaries,
        pairwise_significance=pairwise,
        results=results,
    )


def calibrate_models_via_harbor(
    *,
    tasks_root: Path,
    base_commit: str,
    agent_model_pairs: list[tuple[str, str]],
    output_dir: Path,
    task_dirs: list[Path] | None = None,
    timeout_sec: float = 900.0,
) -> CalibrationReport:
    """Run live Harbor coding agents (`harbor run -a <agent> -m <model>`) across certified tasks."""
    harbor_exe = find_harbor_executable()
    packages = list(task_dirs) if task_dirs is not None else _discover_task_packages(tasks_root)
    slugs = [p.name for p in packages]
    results: list[ModelTaskCalibrationResult] = []
    summaries: list[ModelCalibrationSummary] = []

    for agent_name, model_name in agent_model_pairs:
        label = f"{agent_name}:{model_name}"
        model_results: list[ModelTaskCalibrationResult] = []
        for pkg in packages:
            slug = pkg.name
            trial_out = (output_dir / f"{agent_name}_{model_name.replace('/', '_')}" / slug).resolve()
            trial_out.mkdir(parents=True, exist_ok=True)
            t0 = time.perf_counter()
            err_msg: str | None = None
            try:
                proc = subprocess.run(
                    [
                        harbor_exe,
                        "run",
                        "-p",
                        str(pkg.resolve()),
                        "-a",
                        agent_name,
                        "-m",
                        model_name,
                        "-k",
                        "1",
                        "-o",
                        str(trial_out),
                        "-y",
                    ],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=timeout_sec,
                    check=False,
                )
                if proc.returncode != 0:
                    err_msg = (proc.stderr or proc.stdout).strip()[-300:]
            except subprocess.TimeoutExpired:
                err_msg = f"Timed out after {timeout_sec}s"

            reward, _ = _extract_reward_from_job_dir(trial_out)
            solved_flag = reward is not None and abs(reward - 1.0) < 1e-6
            res = ModelTaskCalibrationResult(
                model_name=label,
                task_slug=slug,
                reward=reward,
                best_reward=reward,
                solved=solved_flag,
                trials_run=1,
                trials_passed=1 if solved_flag else 0,
                pass_at_1=1.0 if solved_flag else 0.0,
                pass_at_k=1.0 if solved_flag else 0.0,
                pass_pow_k=1.0 if solved_flag else 0.0,
                turns_used=1,
                failure_bucket="SOLVED" if solved_flag else "INCOMPLETE_PATCH",
                duration_sec=round(time.perf_counter() - t0, 3),
                error=err_msg,
            )
            model_results.append(res)
            results.append(res)

        evaluated = len(model_results)
        solved_cnt = sum(1 for r in model_results if r.solved)
        numeric = [r.reward for r in model_results if r.reward is not None]
        solve_r = round(solved_cnt / evaluated, 4) if evaluated else 0.0
        mean_r = round(sum(numeric) / len(numeric), 4) if numeric else 0.0
        ci95 = _wilson_ci_95(solved_cnt, evaluated)
        summaries.append(
            ModelCalibrationSummary(
                model_name=label,
                tasks_evaluated=evaluated,
                tasks_solved=solved_cnt,
                total_trials_run=evaluated,
                total_trials_passed=solved_cnt,
                k_trials=1,
                max_turns=1,
                solve_rate=solve_r,
                pass_at_1=solve_r,
                pass_at_k=solve_r,
                pass_pow_k=solve_r,
                trial_pass_rate_ci95=ci95,
                task_solve_rate_ci95=ci95,
                pass_pow_k_ci95=ci95,
                mean_reward=mean_r,
                goldilocks_in_band=(0.25 <= solve_r <= 0.75 or 0.25 <= mean_r <= 0.75),
            )
        )

    pairwise = compute_pairwise_significance(summaries, results)

    return CalibrationReport(
        generated_at_utc=datetime.now(UTC).isoformat(),
        base_commit=base_commit,
        task_slugs=slugs,
        nop_solve_rate=0.0,
        oracle_solve_rate=1.0,
        k_trials=1,
        max_turns=1,
        models=summaries,
        pairwise_significance=pairwise,
        results=results,
    )
