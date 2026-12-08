"""Task specification, behavioral contract, and orthogonality scoring models."""

from __future__ import annotations

import re
import typing as t

from pydantic import BaseModel, Field, field_validator

MechanismClass = t.Literal[
    "CONSTRAINT_VALIDATION",
    "TOKEN_PARSING",
    "DISPATCH_ROUTING",
    "TYPE_CONVERSION",
    "HELP_FORMATTING",
    "COMPLETION_PROTOCOL",
    "TERMUI_INTERACTION",
    "TEST_HARNESS_SIMULATION",
]


class RequirementClause(BaseModel):
    req_id: str = Field(pattern=r"^REQ-\d{2}$")
    category: t.Literal[
        "api_signature",
        "happy_path",
        "edge_case",
        "error_handling",
        "interaction",
        "backward_compat",
    ]
    statement: str
    cli_or_python_surface: str
    expected_exception: str | None = None
    expected_exit_code: int | None = None
    interacts_with: list[str] = Field(default_factory=list)


class BehavioralContract(BaseModel):
    feature_title: str
    summary: str
    public_api_changes: list[str] = Field(default_factory=list)
    requirements: list[RequirementClause] = Field(min_length=4, max_length=20)
    non_goals: list[str] = Field(default_factory=list)
    invariants_preserved: list[str] = Field(default_factory=list)


class OrthogonalityScore(BaseModel):
    evaluation_phase: t.Literal["pre_synthesis", "post_synthesis"]
    domain_distance: float
    symbol_jaccard_distance: float
    mechanism_distance: float
    surface_jaccard_distance: float
    semantic_distance: float
    upstream_novelty_distance: float
    composite_score: float
    passed: bool
    rejection_reasons: list[str] = Field(default_factory=list)


class TaskSpec(BaseModel):
    task_id: str
    slug: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]{2,64}$")
    domain_id: str
    mechanism_class: MechanismClass
    cli_surfaces: list[str] = Field(default_factory=list)
    target_files: list[str] = Field(default_factory=list)
    target_symbols: list[str] = Field(default_factory=list)
    difficulty: t.Literal["medium", "hard"] = "hard"
    contract: BehavioralContract
    orthogonality: OrthogonalityScore | None = None

    @field_validator("slug", mode="before")
    @classmethod
    def _normalize_slug(cls, value: object) -> object:
        if not isinstance(value, str):
            return value
        cleaned = re.sub(r"[^a-z0-9_-]+", "-", value.strip().lower()).strip("-_")
        if len(cleaned) > 64:
            cleaned = cleaned[:64].rstrip("-_")
        return cleaned
