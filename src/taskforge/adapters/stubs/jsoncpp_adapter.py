"""Executable RepositoryAdapter for open-source-parsers/jsoncpp (C++17 / CMake / ctest)."""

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

_CPP_DECL_RE = re.compile(
    r"^\s*(?:class|struct)\s+(?:JSON_API\s+)?([A-Za-z_][A-Za-z0-9_]*)",
    re.MULTILINE,
)
_CPP_FORBIDDEN_RE = re.compile(r"\b(?:system|popen|execv|execl|socket)\s*\(")


class JsonCppAdapter:
    """Executable C++ RepositoryAdapter for open-source-parsers/jsoncpp (CMake / ctest)."""

    name: str = "jsoncpp"
    language: t.Literal["python", "typescript", "cpp"] = "cpp"
    allowed_source_prefixes: tuple[str, ...] = ("include/json/", "src/lib_json/")

    def resolve_base_commit(self, repo_path: Path, ref: str) -> str:
        return resolve_commit_sha(repo_path, ref)

    def domain_catalog(self) -> list[DomainSpec]:
        return [
            DomainSpec(
                domain_id="J1",
                name="CharReader Parsing Modes & Extensions",
                description="JSON reader strict/lenient tokenization and comment/trailing-comma policies.",
                primary_files=["include/json/reader.h", "src/lib_json/json_reader.cpp"],
                extension_hooks=["CharReaderBuilder", "OurCharReader"],
                mechanism_classes=["TOKEN_PARSING"],
                regression_blast_radius="high",
            ),
            DomainSpec(
                domain_id="J2",
                name="Value Traversal & JSON Pointer Extensions",
                description="RFC 6901 JSON Pointer resolution, path probing, and StreamWriter controls.",
                primary_files=["include/json/value.h", "src/lib_json/json_value.cpp"],
                extension_hooks=["Value", "Path", "StreamWriterBuilder"],
                mechanism_classes=["VALIDATION_CONSTRAINT"],
                regression_blast_radius="medium",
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
        for prefix in ("include/json", "src/lib_json"):
            root = worktree / prefix
            if not root.is_dir():
                continue
            for fp in sorted(root.rglob("*")):
                if fp.suffix not in {".h", ".hpp", ".cpp"}:
                    continue
                rel = fp.relative_to(worktree).as_posix()
                text = fp.read_text(encoding="utf-8", errors="replace")
                hasher.update(rel.encode("utf-8") + text.encode("utf-8"))
                syms = [
                    SymbolNode(
                        qualname=m.group(1),
                        file_path=rel,
                        kind="class",
                        start_line=text[: m.start()].count("\n") + 1,
                        end_line=text[: m.start()].count("\n") + 1,
                        signature=m.group(0).strip(),
                        is_public=True,
                        is_eager_module=True,
                    )
                    for m in _CPP_DECL_RE.finditer(text)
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
            repo_name="open-source-parsers/jsoncpp",
            repo_url="https://github.com/open-source-parsers/jsoncpp.git",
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
            if _CPP_FORBIDDEN_RE.search(src):
                diags.append(f"Forbidden shell/network syscall in {rel}")
        return [
            GateResult(
                gate_name="jsoncpp_cpp_hygiene_and_scope",
                passed=len(diags) == 0,
                duration_sec=round(time.perf_counter() - t0, 4),
                summary="C++ header/source scope & security hygiene passed"
                if not diags
                else f"{len(diags)} C++ gate issue(s)",
                diagnostics=diags,
            )
        ]

    def ast_mutation_targets(self, worktree: Path, patch_text: str) -> list[MutationTarget]:
        targets: list[MutationTarget] = []
        for hunk in extract_changed_hunks(patch_text):
            if hunk.file_path.endswith((".h", ".hpp", ".cpp")) and hunk.added_lines:
                targets.append(
                    MutationTarget(file_path=hunk.file_path, added_lines=tuple(hunk.added_lines))
                )
        return targets


JsonCppAdapterStub = JsonCppAdapter
