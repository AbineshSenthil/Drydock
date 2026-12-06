"""Executable RepositoryAdapter for colinhacks/zod (TypeScript / Node / vitest)."""

from __future__ import annotations

import hashlib
import re
import time
import typing as t
from pathlib import Path

from ...git_ops.patch import extract_changed_hunks
from ...git_ops.worktree import resolve_commit_sha
from ...indexing.upstream_corpus import build_upstream_delta_corpus
from ...models.knowledge import (
    DomainSpec,
    ModuleNode,
    RepoKnowledgeGraph,
    SymbolNode,
    UpstreamDeltaCorpus,
)
from ...models.validation import GateResult
from ..base import MutationTarget

_TS_EXPORT_RE = re.compile(
    r"^\s*export\s+(?:async\s+)?(?:function|class|const|interface|type)\s+([A-Za-z_][A-Za-z0-9_]*)",
    re.MULTILINE,
)
_TS_FORBIDDEN_RE = re.compile(r"\b(?:eval|Function)\s*\(|child_process|fetch\s*\(")


class ZodAdapter:
    """Executable TypeScript RepositoryAdapter for colinhacks/zod (pnpm / vitest)."""

    name: str = "zod"
    language: t.Literal["python", "typescript", "cpp"] = "typescript"
    allowed_source_prefixes: tuple[str, ...] = ("packages/", "src/")

    def resolve_base_commit(self, repo_path: Path, ref: str) -> str:
        return resolve_commit_sha(repo_path, ref)

    def domain_catalog(self) -> list[DomainSpec]:
        return [
            DomainSpec(
                domain_id="Z1",
                name="Schema Primitives & Refinements",
                description="TypeScript schema validators, transforms, and custom refinements.",
                primary_files=["src/types.ts", "packages/zod/src/v4/classic/schemas.ts"],
                extension_hooks=["ZodType", "ZodString", "refine", "superRefine"],
                mechanism_classes=["TYPE_CONVERSION"],
                regression_blast_radius="medium",
            ),
            DomainSpec(
                domain_id="Z2",
                name="Error Formatting & Localization",
                description="ZodError formatting, issue trees, and custom error maps.",
                primary_files=["src/ZodError.ts", "packages/zod/src/v4/core/errors.ts"],
                extension_hooks=["ZodError", "formatError"],
                mechanism_classes=["HELP_FORMATTING"],
                regression_blast_radius="low",
            ),
        ]

    def extract_upstream_novelty_corpus(
        self, repo_path: Path, base_commit: str
    ) -> UpstreamDeltaCorpus:
        return build_upstream_delta_corpus(repo_path, base_commit)

    def build_knowledge_graph(
        self, worktree: Path, repo_path: Path, base_commit: str, base_tag: str | None = None
    ) -> RepoKnowledgeGraph:
        modules: list[ModuleNode] = []
        exports: list[str] = []
        hasher = hashlib.sha256()
        for root_name in ("src", "packages"):
            root = worktree / root_name
            if not root.is_dir():
                continue
            for ts_file in sorted(root.rglob("*.ts"))[:120]:
                if "__tests__" in ts_file.parts or ts_file.name.endswith(".test.ts"):
                    continue
                rel = ts_file.relative_to(worktree).as_posix()
                text = ts_file.read_text(encoding="utf-8", errors="replace")
                hasher.update(rel.encode("utf-8") + text.encode("utf-8"))
                syms = [
                    SymbolNode(
                        qualname=m.group(1),
                        file_path=rel,
                        kind="function",
                        start_line=text[: m.start()].count("\n") + 1,
                        end_line=text[: m.start()].count("\n") + 1,
                        signature=m.group(0).strip(),
                        is_public=True,
                        is_eager_module=True,
                    )
                    for m in _TS_EXPORT_RE.finditer(text)
                ]
                exports.extend(s.qualname for s in syms)
                modules.append(
                    ModuleNode(
                        path=rel,
                        load_mode="eager",
                        symbols=syms,
                        line_count=len(text.splitlines()),
                    )
                )

        return RepoKnowledgeGraph(
            repo_name="colinhacks/zod",
            repo_url="https://github.com/colinhacks/zod.git",
            base_commit=base_commit,
            base_tag=base_tag,
            license="MIT",
            modules=modules,
            public_exports=sorted(set(exports)),
            domains=self.domain_catalog(),
            upstream_corpus=self.extract_upstream_novelty_corpus(repo_path, base_commit),
            graph_sha256=hasher.hexdigest(),
        )

    def run_repo_static_gates(
        self, worktree: Path, changed_files: list[str], knowledge_graph: RepoKnowledgeGraph
    ) -> list[GateResult]:
        t0 = time.perf_counter()
        diags: list[str] = []
        for rel in changed_files:
            if not rel.startswith(self.allowed_source_prefixes):
                diags.append(f"Out-of-scope file: {rel}")
                continue
            fp = worktree / rel
            if not fp.is_file():
                diags.append(f"Missing file: {rel}")
                continue
            src = fp.read_text(encoding="utf-8", errors="replace")
            if _TS_FORBIDDEN_RE.search(src):
                diags.append(f"Forbidden dynamic/network call in {rel}")
        return [
            GateResult(
                gate_name="zod_ts_hygiene_and_scope",
                passed=len(diags) == 0,
                duration_sec=round(time.perf_counter() - t0, 4),
                summary="TypeScript scope & security hygiene passed"
                if not diags
                else f"{len(diags)} TypeScript gate issue(s)",
                diagnostics=diags,
            )
        ]

    def ast_mutation_targets(self, worktree: Path, patch_text: str) -> list[MutationTarget]:
        targets: list[MutationTarget] = []
        for hunk in extract_changed_hunks(patch_text):
            if hunk.file_path.endswith((".ts", ".tsx")) and hunk.added_lines:
                targets.append(
                    MutationTarget(file_path=hunk.file_path, added_lines=tuple(hunk.added_lines))
                )
        return targets


ZodAdapterStub = ZodAdapter
