"""Finite-state machine lifecycle, repair audit, and cost ledger models."""

from __future__ import annotations

import enum
import typing as t

from pydantic import BaseModel, Field


class TaskLifecycleState(enum.StrEnum):
    PLANNED = "PLANNED"
    CONTRACT_BUILT = "CONTRACT_BUILT"
    SOLUTION_BUILT = "SOLUTION_BUILT"
    STATIC_GATED = "STATIC_GATED"
    TESTS_BUILT = "TESTS_BUILT"
    TRACEABILITY_AUDITED = "TRACEABILITY_AUDITED"
    PACKAGED = "PACKAGED"
    HARBOR_VALIDATED = "HARBOR_VALIDATED"
    RANDOM_ORDER_VERIFIED = "RANDOM_ORDER_VERIFIED"
    MUTATION_CERTIFIED = "MUTATION_CERTIFIED"
    CERTIFIED = "CERTIFIED"
    QUARANTINED = "QUARANTINED"


class RepairAttempt(BaseModel):
    attempt_index: int
    timestamp_utc: str
    failure_code: str
    target_component: t.Literal["contract", "solution", "tests", "packaging"]
    diagnostic_summary: str
    resolved: bool = False


class CostLedgerEntry(BaseModel):
    timestamp_utc: str
    task_slug: str
    stage: str
    provider: str
    model: str
    input_tokens: int
    output_tokens: int
    cost_usd: float
    cached: bool = False


class CostLedger(BaseModel):
    max_budget_usd: float = 12.0
    entries: list[CostLedgerEntry] = Field(default_factory=list)

    @property
    def total_usd(self) -> float:
        return round(sum(e.cost_usd for e in self.entries if not e.cached), 6)

    @property
    def total_input_tokens(self) -> int:
        return sum(e.input_tokens for e in self.entries)

    @property
    def total_output_tokens(self) -> int:
        return sum(e.output_tokens for e in self.entries)


class PipelineEvent(BaseModel):
    event_id: int = 0
    run_id: str
    task_slug: str = ""
    state: TaskLifecycleState
    event_type: str
    message: str
    payload: dict[str, t.Any] = Field(default_factory=dict)
    created_at_utc: str = ""


class TaskRunRecord(BaseModel):
    task_slug: str
    domain_id: str
    state: TaskLifecycleState = TaskLifecycleState.PLANNED
    repair_attempts: list[RepairAttempt] = Field(default_factory=list)
    package_dir: str = ""
    evidence_dir: str = ""
    last_error: str | None = None
    updated_at_utc: str = ""
    payload: dict[str, t.Any] = Field(default_factory=dict)


class PipelineRunState(BaseModel):
    run_id: str
    started_at_utc: str = ""
    updated_at_utc: str = ""
    base_commit: str
    profile: str
    repo_path: str = ""
    target_count: int = 5
    status: t.Literal["running", "completed", "failed", "aborted"] = "running"
    tasks: dict[str, TaskRunRecord] = Field(default_factory=dict)
    cost_ledger: CostLedger = Field(default_factory=CostLedger)
