"""Validation gates, AST mutation testing, and signed evidence bundle models."""

from __future__ import annotations

import typing as t

from pydantic import BaseModel, Field

from .task_spec import OrthogonalityScore
from .traceability import TraceabilityReport

MutantOperator = t.Literal[
    "COMP_OP_FLIP",
    "BOOL_OP_SWAP",
    "BRANCH_NEGATE",
    "RETURN_MUTATE",
    "RAISE_SUPPRESS",
    "BOUNDARY_SHIFT",
    "DEFAULT_MUTATE",
    "CALL_ARG_DROP",
]

MutantStatus = t.Literal[
    "KILLED",
    "TIMEOUT_KILLED",
    "SURVIVED",
    "EQUIVALENT_SKIPPED",
    "INFRA_ERROR",
]


class GateResult(BaseModel):
    gate_name: str
    passed: bool
    duration_sec: float
    summary: str
    diagnostics: list[str] = Field(default_factory=list)
    artifacts: dict[str, str] = Field(default_factory=dict)


class MutantResult(BaseModel):
    mutant_id: str
    operator: MutantOperator
    file_path: str
    line_number: int
    original_snippet: str
    mutated_snippet: str
    mapped_req_ids: list[str] = Field(default_factory=list)
    status: MutantStatus
    killing_tests: list[str] = Field(default_factory=list)
    duration_sec: float = 0.0


class EquivalentMutantClassification(BaseModel):
    mutant_id: str
    operator: MutantOperator
    file_path: str
    line_number: int
    original_snippet: str
    mutated_snippet: str
    classification: t.Literal["EQUIVALENT", "NON_EQUIVALENT"]
    rationale: str
    judge_model: str = "deterministic"


class MutationReport(BaseModel):
    total_generated: int = 0
    equivalent_skipped: int = 0
    infra_errors: int = 0
    evaluated: int = 0
    killed: int = 0
    timeout_killed: int = 0
    survived: int = 0
    mutation_score: float = 0.0
    effective_mutation_score: float | None = None
    timeout_ratio: float = 0.0
    strengthen_rounds_used: int = 0
    mutants: list[MutantResult] = Field(default_factory=list)
    equivalent_audit: list[EquivalentMutantClassification] = Field(default_factory=list)
    passed: bool = False


class DualOracleReport(BaseModel):
    task_slug: str
    solution1_reward: float | None = None
    solution2_reward: float | None = None
    ast_structural_divergence: float = 0.0
    solution1_symbols: list[str] = Field(default_factory=list)
    solution2_symbols: list[str] = Field(default_factory=list)
    alt_rationale: str = ""
    passed: bool = False


class SemanticWrongTwinCell(BaseModel):
    req_id: str
    fault_summary: str
    target_tests_total: int = 0
    target_tests_failed: int = 0
    unrelated_f2p_failed: int = 0
    p2p_failed: int = 0
    reward: float = 0.0
    diagonal_isolated: bool = False
    killing_tests: list[str] = Field(default_factory=list)
    duration_sec: float = 0.0


class SemanticWrongTwinReport(BaseModel):
    task_slug: str
    generated_at_utc: str
    judge_model: str = ""
    cells: list[SemanticWrongTwinCell] = Field(default_factory=list)
    req_count: int = 0
    enforced_count: int = 0
    isolated_count: int = 0
    enforcement_rate: float = 0.0
    passed: bool = False


class BenchGuardFinding(BaseModel):
    category: t.Literal["GT", "EVAL", "INST", "ENV"]
    subcategory: str
    triage: t.Literal["must_fix", "should_fix", "no_fix"]
    artifact: str
    description: str
    recommended_fix: str = ""


class BenchGuardReport(BaseModel):
    task_slug: str
    generated_at_utc: str
    auditor_model: str = ""
    findings: list[BenchGuardFinding] = Field(default_factory=list)
    must_fix_count: int = 0
    should_fix_count: int = 0
    no_fix_count: int = 0
    passed: bool = True


class CrossTaskCell(BaseModel):
    test_task_slug: str
    solution_task_slug: str
    is_diagonal: bool
    reward: float
    passed_count: int = 0
    total_count: int = 0
    expected_reward: float = 0.0
    passed: bool = False
    duration_sec: float = 0.0


class CrossTaskExecutionMatrix(BaseModel):
    generated_at_utc: str
    base_commit: str
    task_slugs: list[str] = Field(default_factory=list)
    matrix: dict[str, dict[str, float]] = Field(default_factory=dict)
    cells: list[CrossTaskCell] = Field(default_factory=list)
    diagonal_all_one: bool = False
    off_diagonal_all_zero: bool = False
    passed: bool = False


class SabotageProbeResult(BaseModel):
    probe_name: str
    attack_description: str
    expected_reward: float = 0.0
    actual_reward: float | None = None
    reason: str = ""
    blocked: bool = False
    duration_sec: float = 0.0


class WrongTwinResult(BaseModel):
    req_id: str
    mutant_id: str
    mapped_tests_total: int = 0
    mapped_tests_failed: int = 0
    enforced: bool = False


class SabotageReport(BaseModel):
    task_slug: str
    generated_at_utc: str
    anti_tamper_probes: list[SabotageProbeResult] = Field(default_factory=list)
    wrong_twin_checks: list[WrongTwinResult] = Field(default_factory=list)
    all_attacks_blocked: bool = False
    all_wrong_twins_enforced: bool = True
    passed: bool = False


CalibrationFailureBucket = t.Literal[
    "SOLVED",
    "SPEC_AMBIGUITY",
    "CLICK_INVARIANT_VIOLATION",
    "STATEFUL_EDGE_CASE",
    "INCOMPLETE_PATCH",
    "REGRESSION_BREAKAGE",
]


class ModelTaskCalibrationResult(BaseModel):
    model_name: str
    task_slug: str
    reward: float | None = None
    best_reward: float | None = None
    solved: bool = False
    trials_run: int = 1
    trials_passed: int = 0
    pass_at_1: float = 0.0
    pass_at_k: float = 0.0
    pass_pow_k: float = 0.0
    turns_used: int = 1
    failure_bucket: CalibrationFailureBucket = "INCOMPLETE_PATCH"
    trajectory_summary: str = ""
    atif_trajectory_paths: list[str] = Field(default_factory=list)
    duration_sec: float = 0.0
    cost_usd: float = 0.0
    error: str | None = None


class ModelPairwiseSignificance(BaseModel):
    model_a: str
    model_b: str
    trials_a_passed: int
    trials_a_total: int
    trials_b_passed: int
    trials_b_total: int
    delta_trial_pass_rate: float
    fisher_exact_p_value: float
    statistically_significant_05: bool
    paired_tasks_a_only: int = 0
    paired_tasks_b_only: int = 0
    mcnemar_exact_p_value: float = 1.0


class ModelCalibrationSummary(BaseModel):
    model_name: str
    capability_tier: str = ""
    tasks_evaluated: int = 0
    tasks_solved: int = 0
    total_trials_run: int = 0
    total_trials_passed: int = 0
    k_trials: int = 1
    max_turns: int = 1
    solve_rate: float = 0.0
    pass_at_1: float = 0.0
    pass_at_k: float = 0.0
    pass_pow_k: float = 0.0
    pass_pow_3: float | None = None
    trial_pass_rate_ci95: list[float] = Field(default_factory=list)
    task_solve_rate_ci95: list[float] = Field(default_factory=list)
    pass_pow_k_ci95: list[float] = Field(default_factory=list)
    mean_reward: float = 0.0
    goldilocks_in_band: bool = False
    failure_taxonomy: dict[str, int] = Field(default_factory=dict)
    total_cost_usd: float = 0.0


class CalibrationReport(BaseModel):
    generated_at_utc: str
    base_commit: str
    estimator_spec: str = "unbiased_hypergeometric_pass_at_k_and_pass_pow_k_wilson95_fisher_exact"
    task_slugs: list[str] = Field(default_factory=list)
    nop_solve_rate: float = 0.0
    oracle_solve_rate: float = 1.0
    k_trials: int = 1
    max_turns: int = 1
    models: list[ModelCalibrationSummary] = Field(default_factory=list)
    pairwise_significance: list[ModelPairwiseSignificance] = Field(default_factory=list)
    results: list[ModelTaskCalibrationResult] = Field(default_factory=list)


class ValidationEvidenceBundle(BaseModel):
    schema_version: str = "2.0"
    generated_at_utc: str
    task_slug: str
    domain_id: str
    mechanism_class: str
    base_commit: str
    harbor_version: str
    verifier_mode: t.Literal["separate", "shared"]
    gates: list[GateResult] = Field(default_factory=list)
    harbor_lint_passed: bool = False
    harbor_check_passed: bool | None = None
    harbor_nop_reward: float | None = None
    harbor_oracle_reward: float | None = None
    p2p_total_count: int = 0
    f2p_total_count: int = 0
    random_order_seeds_passed: list[int] = Field(default_factory=list)
    traceability: TraceabilityReport | None = None
    mutation: MutationReport | None = None
    sabotage: SabotageReport | None = None
    dual_oracle: DualOracleReport | None = None
    semantic_wrong_twins: SemanticWrongTwinReport | None = None
    benchguard: BenchGuardReport | None = None
    orthogonality_pre: OrthogonalityScore | None = None
    orthogonality_post: OrthogonalityScore | None = None
    file_sha256_manifest: dict[str, str] = Field(default_factory=dict)
    repair_history: list[dict[str, t.Any]] = Field(default_factory=list)
    total_llm_cost_usd: float = 0.0
    total_wall_time_sec: float = 0.0
    certified: bool = False


class PortfolioAuditReport(BaseModel):
    generated_at_utc: str
    repo: str
    base_commit: str
    task_count: int
    certified_count: int
    domains_covered: list[str]
    mechanisms_covered: list[str]
    pairwise_symbol_distances: dict[str, dict[str, float]] = Field(default_factory=dict)
    pairwise_semantic_distances: dict[str, dict[str, float]] = Field(default_factory=dict)
    execution_matrix: CrossTaskExecutionMatrix | None = None
    calibration: CalibrationReport | None = None
    rejected_candidates: list[dict[str, t.Any]] = Field(default_factory=list)
    min_pairwise_symbol_distance: float = 0.0
    min_pairwise_semantic_distance: float = 0.0
    max_upstream_similarity: float = 0.0
    mean_mutation_score: float = 0.0
    mean_effective_mutation_score: float = 0.0
    dual_oracle_passed_count: int = 0
    wrong_twins_passed_count: int = 0
    benchguard_passed_count: int = 0
    sabotage_probes_blocked: int = 0
    sabotage_probes_total: int = 0
    total_llm_cost_usd: float = 0.0
    tasks: list[ValidationEvidenceBundle] = Field(default_factory=list)
    all_passed: bool = False
