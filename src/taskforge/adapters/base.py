"""Repo-agnostic RepositoryAdapter protocol boundary."""

from __future__ import annotations

import typing as t
from dataclasses import dataclass, field
from pathlib import Path

from ..models.knowledge import DomainSpec, RepoKnowledgeGraph, UpstreamDeltaCorpus
from ..models.validation import GateResult


@dataclass(frozen=True)
class HarnessRenderContext:
    task_slug: str
    base_commit: str
    verifier_mode: t.Literal["separate", "shared"]
    canary_guid: str
    feature_test_filename: str
    extra: dict[str, t.Any] = field(default_factory=dict)


@dataclass(frozen=True)
class MutationTarget:
    file_path: str
    added_lines: tuple[int, ...]


class RepositoryAdapter(t.Protocol):
    """Contract allowing TaskForge to support Click, Zod, JsonCpp, or any git repo."""

    name: str
    language: t.Literal["python", "typescript", "cpp"]
    allowed_source_prefixes: tuple[str, ...]

    def resolve_base_commit(self, repo_path: Path, ref: str) -> str: ...

    def build_knowledge_graph(
        self, worktree: Path, repo_path: Path, base_commit: str, base_tag: str | None = None
    ) -> RepoKnowledgeGraph: ...

    def extract_upstream_novelty_corpus(
        self, repo_path: Path, base_commit: str
    ) -> UpstreamDeltaCorpus: ...

    def domain_catalog(self) -> list[DomainSpec]: ...

    def run_repo_static_gates(
        self,
        worktree: Path,
        changed_files: list[str],
        knowledge_graph: RepoKnowledgeGraph,
    ) -> list[GateResult]: ...

    def ast_mutation_targets(self, worktree: Path, patch_text: str) -> list[MutationTarget]: ...
