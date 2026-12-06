"""Repository AST knowledge graph & upstream novelty corpus models."""

from __future__ import annotations

import typing as t

from pydantic import BaseModel, Field


class SymbolNode(BaseModel):
    qualname: str
    file_path: str
    kind: t.Literal["class", "function", "method", "constant", "typeddict"]
    start_line: int
    end_line: int
    signature: str
    is_public: bool
    is_eager_module: bool
    docstring_summary: str = ""


class ModuleNode(BaseModel):
    path: str
    load_mode: t.Literal["eager", "lazy", "win_only"]
    top_level_imports: list[str] = Field(default_factory=list)
    lazy_imports: list[str] = Field(default_factory=list)
    symbols: list[SymbolNode] = Field(default_factory=list)
    line_count: int = 0


class DomainSpec(BaseModel):
    domain_id: str
    name: str
    description: str
    primary_files: list[str]
    extension_hooks: list[str]
    mechanism_classes: list[str]
    cli_surfaces: list[str] = Field(default_factory=list)
    regression_blast_radius: t.Literal["low", "medium", "high"]
    prohibited_patterns: list[str] = Field(default_factory=list)


class UpstreamCommitRecord(BaseModel):
    sha: str
    ref: str
    date: str
    subject: str
    pr_number: str | None = None
    changed_files: list[str] = Field(default_factory=list)


class UpstreamDeltaCorpus(BaseModel):
    base_commit: str
    compared_refs: list[str] = Field(default_factory=list)
    blocked_commits: list[UpstreamCommitRecord] = Field(default_factory=list)
    blocked_keywords: list[str] = Field(default_factory=list)
    corpus_documents: list[str] = Field(default_factory=list)


class RepoKnowledgeGraph(BaseModel):
    repo_name: str
    repo_url: str
    base_commit: str
    base_tag: str | None = None
    license: str = "BSD-3-Clause"
    modules: list[ModuleNode] = Field(default_factory=list)
    public_exports: list[str] = Field(default_factory=list)
    allowed_eager_imports_unix: list[str] = Field(default_factory=list)
    strict_info_dict_classes: list[str] = Field(default_factory=list)
    domains: list[DomainSpec] = Field(default_factory=list)
    upstream_corpus: UpstreamDeltaCorpus
    graph_sha256: str = ""
