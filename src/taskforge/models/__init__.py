"""Core Pydantic v2 domain models for TaskForge."""

from __future__ import annotations

from .knowledge import (
    DomainSpec,
    ModuleNode,
    RepoKnowledgeGraph,
    SymbolNode,
    UpstreamCommitRecord,
    UpstreamDeltaCorpus,
)
from .package import FileManifestEntry, GeneratedTaskPackage, HarborRuntimeLock
from .state import (
    CostLedger,
    CostLedgerEntry,
    PipelineRunState,
    RepairAttempt,
    TaskLifecycleState,
    TaskRunRecord,
)
from .task_spec import (
    BehavioralContract,
    MechanismClass,
    OrthogonalityScore,
    RequirementClause,
    TaskSpec,
)
from .traceability import CounterfactualFinding, RequirementMapping, TraceabilityReport
from .validation import (
    GateResult,
    MutantOperator,
    MutantResult,
    MutantStatus,
    MutationReport,
    PortfolioAuditReport,
    ValidationEvidenceBundle,
)

__all__ = [
    "BehavioralContract",
    "CostLedger",
    "CostLedgerEntry",
    "CounterfactualFinding",
    "DomainSpec",
    "FileManifestEntry",
    "GateResult",
    "GeneratedTaskPackage",
    "HarborRuntimeLock",
    "MechanismClass",
    "ModuleNode",
    "MutantOperator",
    "MutantResult",
    "MutantStatus",
    "MutationReport",
    "OrthogonalityScore",
    "PipelineRunState",
    "PortfolioAuditReport",
    "RepairAttempt",
    "RepoKnowledgeGraph",
    "RequirementClause",
    "RequirementMapping",
    "SymbolNode",
    "TaskLifecycleState",
    "TaskRunRecord",
    "TaskSpec",
    "TraceabilityReport",
    "UpstreamCommitRecord",
    "UpstreamDeltaCorpus",
    "ValidationEvidenceBundle",
]
