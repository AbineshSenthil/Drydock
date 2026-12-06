"""Bidirectional spec-to-test traceability & counterfactual audit models."""

from __future__ import annotations

import typing as t

from pydantic import BaseModel, Field


class RequirementMapping(BaseModel):
    req_id: str
    instruction_anchors: list[str] = Field(default_factory=list)
    test_node_ids: list[str] = Field(default_factory=list)
    assertion_count: int = 0
    status: t.Literal["COVERED", "UNTESTED_REQ", "UNDOCUMENTED_REQ"]


class CounterfactualFinding(BaseModel):
    severity: t.Literal["BLOCKER", "WARNING"]
    test_node_id: str
    implicit_assumption: str
    recommended_spec_clarification: str


class TraceabilityReport(BaseModel):
    mappings: list[RequirementMapping] = Field(default_factory=list)
    req_coverage_ratio: float
    orphan_test_node_ids: list[str] = Field(default_factory=list)
    leaked_tokens_in_instruction: list[str] = Field(default_factory=list)
    counterfactual_findings: list[CounterfactualFinding] = Field(default_factory=list)
    spec_sufficiency_score: float
    passed: bool
