"""Unit tests for unbiased hypergeometric pass@k, pass^k, Wilson 95% CI, and Fisher/McNemar tests."""

from __future__ import annotations

import math

import pytest

from taskforge.models.validation import ModelCalibrationSummary, ModelTaskCalibrationResult
from taskforge.validation.calibration import (
    _compute_pass_at_k,
    _compute_pass_pow_k,
    _fishers_exact_two_sided,
    _mcnemar_exact_two_sided,
    _wilson_ci_95,
    compute_pairwise_significance,
)


@pytest.mark.parametrize(
    ("n", "c", "k", "expected"),
    [
        (3, 0, 3, 0.0),
        (3, 1, 3, 0.0),  # Biased plug-in wrongly returned (1/3)^3 = 0.0370
        (3, 2, 3, 0.0),  # Biased plug-in wrongly returned (2/3)^3 = 0.2963
        (3, 3, 3, 1.0),
        (5, 0, 3, 0.0),
        (5, 2, 3, 0.0),
        (5, 3, 3, round(math.comb(3, 3) / math.comb(5, 3), 4)),  # 0.1
        (5, 4, 3, round(math.comb(4, 3) / math.comb(5, 3), 4)),  # 0.4
        (5, 5, 3, 1.0),
        (5, 4, 5, 0.0),
        (5, 5, 5, 1.0),
        (0, 0, 3, 0.0),
    ],
)
def test_unbiased_pass_pow_k_exact_hypergeometric(n: int, c: int, k: int, expected: float) -> None:
    assert _compute_pass_pow_k(n, c, k) == expected


def test_v2_forensic_regression_pass_pow_3_inflation_fixed() -> None:
    """Reproduces the exact v2 audit scenario where plug-in inflated 25.0% to 29.63%."""
    # Suppose 8 tasks with n=3: 2 tasks at 3/3, 1 task at 2/3, 2 tasks at 1/3, 3 tasks at 0/3
    trial_counts = [3, 3, 2, 1, 1, 0, 0, 0]
    unbiased = sum(_compute_pass_pow_k(3, c, 3) for c in trial_counts) / len(trial_counts)
    assert unbiased == 0.25


@pytest.mark.parametrize(
    ("n", "c", "k", "expected"),
    [
        (5, 0, 5, 0.0),
        (5, 1, 5, 1.0),
        (5, 1, 3, round(1.0 - math.comb(4, 3) / math.comb(5, 3), 4)),  # 0.6
        (5, 2, 3, round(1.0 - math.comb(3, 3) / math.comb(5, 3), 4)),  # 0.9
        (5, 3, 3, 1.0),
    ],
)
def test_unbiased_pass_at_k_exact(n: int, c: int, k: int, expected: float) -> None:
    assert _compute_pass_at_k(n, c, k) == expected


def test_wilson_ci_95_bounds() -> None:
    lo, hi = _wilson_ci_95(20, 40)
    assert 0.34 < lo < 0.36
    assert 0.64 < hi < 0.66
    assert _wilson_ci_95(0, 40)[0] == 0.0
    assert _wilson_ci_95(40, 40)[1] == 1.0
    assert _wilson_ci_95(0, 0) == [0.0, 0.0]


def test_fishers_exact_and_mcnemar_significance() -> None:
    # Weak vs Strong separation: 10/40 vs 35/40 -> highly significant p < 0.001
    p_sig = _fishers_exact_two_sided(10, 30, 35, 5)
    assert p_sig < 1e-6
    # Underpowered small-sample difference: 10/24 vs 6/24 -> not significant (p > 0.3)
    p_ns = _fishers_exact_two_sided(10, 14, 6, 18)
    assert 0.30 < p_ns < 0.40
    # Paired McNemar: 6 tasks solved only by B vs 0 only by A -> 2 * (1/64) = 0.03125
    assert math.isclose(_mcnemar_exact_two_sided(0, 6), 0.03125, rel_tol=1e-6)


def test_compute_pairwise_significance_end_to_end() -> None:
    s_weak = ModelCalibrationSummary(
        model_name="weak",
        tasks_evaluated=8,
        tasks_solved=2,
        total_trials_run=40,
        total_trials_passed=6,
    )
    s_frontier = ModelCalibrationSummary(
        model_name="frontier",
        tasks_evaluated=8,
        tasks_solved=8,
        total_trials_run=40,
        total_trials_passed=36,
    )
    results = []
    for i in range(8):
        slug = f"task-{i}"
        results.append(
            ModelTaskCalibrationResult(
                model_name="weak", task_slug=slug, solved=(i < 2), trials_run=5, trials_passed=(3 if i < 2 else 0)
            )
        )
        results.append(
            ModelTaskCalibrationResult(
                model_name="frontier", task_slug=slug, solved=True, trials_run=5, trials_passed=5
            )
        )
    pairs = compute_pairwise_significance([s_weak, s_frontier], results)
    assert len(pairs) == 1
    assert pairs[0].statistically_significant_05 is True
    assert pairs[0].fisher_exact_p_value < 0.0001
    assert pairs[0].paired_tasks_b_only == 6
    assert math.isclose(pairs[0].mcnemar_exact_p_value, 0.03125, rel_tol=1e-6)
