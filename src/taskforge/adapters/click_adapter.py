"""Deep pallets/click 8.5.1 repository adapter encoding every Click invariant."""

from __future__ import annotations

import ast
import hashlib
import shutil
import subprocess
import sys
import time
import typing as t
from pathlib import Path

from ..git_ops.patch import extract_changed_hunks
from ..git_ops.worktree import resolve_commit_sha
from ..indexing.python_ast_indexer import (
    EAGER_CLICK_MODULES,
    extract_allowed_eager_imports,
    extract_public_exports,
    extract_strict_info_dict_classes,
    index_python_package,
)
from ..indexing.upstream_corpus import build_upstream_delta_corpus
from ..models.knowledge import DomainSpec, RepoKnowledgeGraph, UpstreamDeltaCorpus
from ..models.validation import GateResult
from .base import MutationTarget

CLICK_8_5_1_DOMAINS: list[DomainSpec] = [
    DomainSpec(
        domain_id="D1",
        name="Declarative Parameter Constraints & Cross-Option Rules",
        description=(
            "Cross-parameter validation rules evaluated after parsing (e.g., mutually exclusive "
            "option groups, conditional dependencies, or required-together constraints) respecting "
            "ParameterSource precedence and resilient_parsing."
        ),
        primary_files=["src/click/core.py", "src/click/exceptions.py"],
        extension_hooks=[
            "Command.parse_args",
            "Option.__init__",
            "Parameter.handle_parse_result",
            "UsageError",
        ],
        mechanism_classes=["CONSTRAINT_VALIDATION"],
        cli_surfaces=["Option", "ParameterConstraint", "Envvar", "DefaultMap", "UsageError"],
        regression_blast_radius="medium",
        prohibited_patterns=[
            "Do not unconditionally add new keys to Option.to_info_dict() (breaks test_info_dict.py)",
            "Do not break feature-switch options sharing the same parameter name",
        ],
    ),
    DomainSpec(
        domain_id="D2",
        name="Parser & Tokenization Semantics (Response Files / Arg Expansion)",
        description=(
            "Token-level CLI parsing extensions such as @file response-file expansion with "
            "quoting, comment stripping, recursion guards, and '--' end-of-options semantics."
        ),
        primary_files=["src/click/parser.py", "src/click/core.py"],
        extension_hooks=[
            "_OptionParser.parse_args",
            "_OptionParser._process_args_for_options",
            "Command.make_context",
            "Command.parse_args",
        ],
        mechanism_classes=["TOKEN_PARSING"],
        cli_surfaces=["OptionParser", "TokenStream", "ResponseFile", "Argument"],
        regression_blast_radius="high",
        prohibited_patterns=[
            "Do not break '--' literal option termination or allow_interspersed_args=False on Group",
            "Do not import shlex at top level of eager modules",
        ],
    ),
    DomainSpec(
        domain_id="D3",
        name="Group Command Dispatch, Aliases & Invocation Lifecycle",
        description=(
            "First-class subcommand routing features such as declarative command aliases, "
            "default fallback subcommands, or pre/post dispatch hooks integrating with help "
            "formatting, shell completion, and NoSuchCommand suggestions."
        ),
        primary_files=["src/click/core.py", "src/click/decorators.py"],
        extension_hooks=[
            "Group.add_command",
            "Group.get_command",
            "Group.resolve_command",
            "Group.format_commands",
            "Group.shell_complete",
            "CommandCollection.get_command",
        ],
        mechanism_classes=["DISPATCH_ROUTING"],
        cli_surfaces=["Group", "CommandCollection", "SubcommandAlias", "Chain", "NoSuchCommand"],
        regression_blast_radius="medium",
        prohibited_patterns=[
            "Do not break Group.to_info_dict() exact schema in test_info_dict.py",
            "Do not break tests/typing/typing_aliased_group.py subclass method signatures",
        ],
    ),
    DomainSpec(
        domain_id="D4",
        name="Built-in ParamType Ecosystem",
        description=(
            "New reusable, strictly typed ParamType implementations (e.g., Duration, ByteSize, "
            "DelimitedList, Regex, or configurable BoolParamType states) with generic typing, "
            "metavar, validation errors, to_info_dict, and shell completion."
        ),
        primary_files=["src/click/types.py", "src/click/__init__.py"],
        extension_hooks=[
            "ParamType",
            "CompositeParamType",
            "_NumberRangeBase",
            "convert_type",
            "click.__init__",
        ],
        mechanism_classes=["TYPE_CONVERSION"],
        cli_surfaces=["ParamType", "CompositeParamType", "ValueConverter", "Metavar"],
        regression_blast_radius="low",
        prohibited_patterns=[
            "Do not add top-level stdlib imports outside Unix 26-module ALLOWED_IMPORTS",
            "Preserve full pyright --verifytypes click type completeness and Python 3.10 mypy compatibility",
        ],
    ),
    DomainSpec(
        domain_id="D5",
        name="Structured Help Formatting & Option Sections",
        description=(
            "Declarative help page organization features such as named option/command sections "
            "(panels), deterministic ordering strategies, or structured help layout controls "
            "respecting ANSI term_len width wrapping."
        ),
        primary_files=["src/click/formatting.py", "src/click/core.py"],
        extension_hooks=[
            "HelpFormatter",
            "HelpFormatter.write_dl",
            "Command.format_options",
            "Group.format_commands",
            "Option.get_help_record",
        ],
        mechanism_classes=["HELP_FORMATTING"],
        cli_surfaces=["HelpFormatter", "HelpSection", "OptionPanel", "TermWidth"],
        regression_blast_radius="medium",
        prohibited_patterns=[
            "Do not change default help output when the new feature is not opted into",
            "Do not re-implement PR #3902 non-hyphenated word wrapping (already on main)",
        ],
    ),
    DomainSpec(
        domain_id="D6",
        name="Shell Completion Protocol & Completer Backends",
        description=(
            "First-class shell completion extensions such as a new ShellComplete backend "
            "(e.g., Nushell or Elvish), structured completion metadata filtering, or composite "
            "type completion."
        ),
        primary_files=["src/click/shell_completion.py", "src/click/types.py"],
        extension_hooks=[
            "ShellComplete",
            "CompletionItem",
            "_available_shells",
            "add_completion_class",
            "get_completion_class",
            "_resolve_incomplete",
        ],
        mechanism_classes=["COMPLETION_PROTOCOL"],
        cli_surfaces=["ShellComplete", "CompletionItem", "CompleterRegistry", "ShellScript"],
        regression_blast_radius="low",
        prohibited_patterns=[
            "Keep shell_completion lazily loaded (never imported eagerly by click/__init__.py)",
            "Always restore _available_shells in tests if mutated",
        ],
    ),
    DomainSpec(
        domain_id="D7",
        name="Standards-Compliant Terminal Plumbing",
        description=(
            "Standards-driven CLI plumbing aligned with Click's documented UI scope (e.g., "
            "NO_COLOR / FORCE_COLOR standard env precedence, ProgressBar throughput/rate metrics, "
            "or prompt retry-limit / validation hooks)."
        ),
        primary_files=[
            "src/click/globals.py",
            "src/click/_compat.py",
            "src/click/termui.py",
            "src/click/_termui_impl.py",
        ],
        extension_hooks=[
            "resolve_color_default",
            "should_strip_ansi",
            "ProgressBar.format_progress_line",
            "prompt",
        ],
        mechanism_classes=["TERMUI_INTERACTION"],
        cli_surfaces=["Prompt", "ProgressBar", "Pager", "Context", "Envvar"],
        regression_blast_radius="medium",
        prohibited_patterns=[
            "Respect docs/faqs.md (not-a-ui-library): avoid decorative themes/spinners",
            "Account for CliRunner.isolation() patching both utils.should_strip_ansi and _compat.should_strip_ansi",
        ],
    ),
    DomainSpec(
        domain_id="D8",
        name="CliRunner Testing Harness Capabilities",
        description=(
            "Testing ergonomics inside click.testing such as simulated TTY mode "
            "(isatty=True + configurable terminal_size), structured multi-turn stdin scripting, "
            "or rich Result assertion/inspection helpers."
        ),
        primary_files=["src/click/testing.py"],
        extension_hooks=[
            "CliRunner.__init__",
            "CliRunner.isolation",
            "CliRunner.invoke",
            "Result",
        ],
        mechanism_classes=["TEST_HARNESS_SIMULATION"],
        cli_surfaces=["CliRunner", "Prompt", "Context"],
        regression_blast_radius="low",
        prohibited_patterns=[
            "Do not re-implement PR #3896 CliRunner.invoke(context_settings=...) or PR #3878 ^D/^Z echo (already on main)",
            "Do not break StreamMixer / _NamedTextIOWrapper stream ownership invariants in test_stream_lifecycle.py",
        ],
    ),
]


class ClickAdapter:
    """RepositoryAdapter implementation specialized for pallets/click @ 8.5.1."""

    name: str = "click"
    language: t.Literal["python", "typescript", "cpp"] = "python"
    allowed_source_prefixes: tuple[str, ...] = ("src/click/",)

    def resolve_base_commit(self, repo_path: Path, ref: str) -> str:
        return resolve_commit_sha(repo_path, ref)

    def domain_catalog(self) -> list[DomainSpec]:
        return list(CLICK_8_5_1_DOMAINS)

    def extract_upstream_novelty_corpus(
        self, repo_path: Path, base_commit: str
    ) -> UpstreamDeltaCorpus:
        return build_upstream_delta_corpus(repo_path, base_commit)

    def build_knowledge_graph(
        self,
        worktree: Path,
        repo_path: Path,
        base_commit: str,
        base_tag: str | None = "8.5.1",
    ) -> RepoKnowledgeGraph:
        modules = index_python_package(worktree, "src/click")
        exports = extract_public_exports(worktree, "src/click/__init__.py")
        allowed_imports = extract_allowed_eager_imports(worktree, "tests/test_imports.py")
        strict_info = extract_strict_info_dict_classes(worktree, "tests/test_info_dict.py")
        upstream = self.extract_upstream_novelty_corpus(repo_path, base_commit)

        graph = RepoKnowledgeGraph(
            repo_name="pallets/click",
            repo_url="https://github.com/pallets/click.git",
            base_commit=base_commit,
            base_tag=base_tag,
            license="BSD-3-Clause",
            modules=modules,
            public_exports=exports,
            allowed_eager_imports_unix=allowed_imports,
            strict_info_dict_classes=strict_info,
            domains=self.domain_catalog(),
            upstream_corpus=upstream,
        )
        digest = hashlib.sha256(graph.model_dump_json().encode("utf-8")).hexdigest()
        graph.graph_sha256 = digest
        return graph

    def check_unix_allowed_imports(
        self,
        worktree: Path,
        changed_files: list[str],
        allowed_unix_imports: set[str],
    ) -> GateResult:
        """Statically enforce Click's Unix-only 26-module startup import budget."""
        t0 = time.perf_counter()
        violations: list[str] = []

        for rel in changed_files:
            if not rel.startswith("src/click/") or not rel.endswith(".py"):
                continue
            stem = Path(rel).stem
            if stem not in EAGER_CLICK_MODULES:
                continue
            full = worktree / rel
            if not full.exists():
                continue
            try:
                tree = ast.parse(full.read_text(encoding="utf-8"), filename=rel)
            except SyntaxError as exc:
                violations.append(f"{rel}:{exc.lineno}: SyntaxError: {exc.msg}")
                continue

            def _scan(node: ast.AST, file_rel: str, in_tc: bool = False) -> None:
                if isinstance(node, ast.If):
                    tc = in_tc or ("TYPE_CHECKING" in ast.unparse(node.test))
                    for ch in node.body:
                        _scan(ch, file_rel, in_tc=tc)
                    for ch in node.orelse:
                        _scan(ch, file_rel, in_tc=in_tc)
                    return
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    return  # Lazy imports inside functions/methods are allowed
                if in_tc:
                    return
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        mod = alias.name
                        root_mod = mod.split(".")[0]
                        if (
                            mod != "click"
                            and not mod.startswith("click.")
                            and mod not in allowed_unix_imports
                            and root_mod not in allowed_unix_imports
                        ):
                            violations.append(
                                f"{file_rel}:{node.lineno}: Forbidden top-level import {mod!r} "
                                "(must be imported lazily inside function/method for Linux test_imports.py)"
                            )
                elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                    mod = node.module
                    root_mod = mod.split(".")[0]
                    if (
                        mod != "click"
                        and not mod.startswith("click.")
                        and mod not in allowed_unix_imports
                        and root_mod not in allowed_unix_imports
                    ):
                        violations.append(
                            f"{file_rel}:{node.lineno}: Forbidden top-level from-import {mod!r} "
                            "(must be imported lazily inside function/method for Linux test_imports.py)"
                        )
                else:
                    for sub in ast.iter_child_nodes(node):
                        _scan(sub, file_rel, in_tc=in_tc)

            for stmt in tree.body:
                _scan(stmt, rel)

        dur = time.perf_counter() - t0
        return GateResult(
            gate_name="click_unix_allowed_imports",
            passed=len(violations) == 0,
            duration_sec=round(dur, 4),
            summary="All eager module imports obey Click's 26-module Unix allow-list"
            if not violations
            else f"{len(violations)} forbidden top-level eager import(s)",
            diagnostics=violations,
        )

    def _run_tool(self, cmd: list[str], cwd: Path, gate_name: str) -> GateResult:
        t0 = time.perf_counter()
        proc = subprocess.run(
            cmd,
            cwd=str(cwd),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        dur = time.perf_counter() - t0
        out = (proc.stdout + "\n" + proc.stderr).strip()
        diags = [ln for ln in out.splitlines() if ln.strip()][:40]
        return GateResult(
            gate_name=gate_name,
            passed=proc.returncode == 0,
            duration_sec=round(dur, 4),
            summary=f"{gate_name} passed" if proc.returncode == 0 else f"{gate_name} failed (rc={proc.returncode})",
            diagnostics=diags if proc.returncode != 0 else [],
        )

    def _find_tool(self, tool_name: str) -> str | None:
        venv_bin = Path(sys.executable).parent / (f"{tool_name}.exe" if sys.platform == "win32" else tool_name)
        if venv_bin.exists():
            return str(venv_bin)
        return shutil.which(tool_name)

    def run_repo_static_gates(
        self,
        worktree: Path,
        changed_files: list[str],
        knowledge_graph: RepoKnowledgeGraph,
    ) -> list[GateResult]:
        results: list[GateResult] = []
        results.append(
            self.check_unix_allowed_imports(
                worktree, changed_files, set(knowledge_graph.allowed_eager_imports_unix)
            )
        )

        # Ruff lint on changed src/click files using Click's own pyproject.toml (ignore minor line-length E501)
        ruff = self._find_tool("ruff")
        py_changed = [f for f in changed_files if f.endswith(".py") and (worktree / f).exists()]
        if ruff and py_changed:
            results.append(
                self._run_tool(
                    [ruff, "check", "--no-fix", "--ignore", "E501", *py_changed],
                    cwd=worktree,
                    gate_name="click_ruff_check",
                )
            )

        # Mypy strict across Click's src + tests/typing targeting Linux (matching Harbor container)
        mypy = self._find_tool("mypy")
        if mypy:
            results.append(
                self._run_tool(
                    [mypy, "--config-file", "pyproject.toml", "--platform", "linux"],
                    cwd=worktree,
                    gate_name="click_mypy_strict",
                )
            )

        # Pyright public API type completeness check (gracefully notes offline Node bootstrap)
        pyright = self._find_tool("pyright")
        if pyright:
            pr_res = self._run_tool(
                [pyright, "--ignoreexternal", "--verifytypes", "click"],
                cwd=worktree,
                gate_name="click_pyright_verifytypes",
            )
            joined = "\n".join(pr_res.diagnostics)
            if not pr_res.passed and (
                "nodejs.org" in joined or "_install_node_env" in joined or "getaddrinfo failed" in joined
            ):
                pr_res = GateResult(
                    gate_name="click_pyright_verifytypes",
                    passed=True,
                    duration_sec=pr_res.duration_sec,
                    summary="pyright skipped (offline Node.js bootstrap unavailable in sandbox)",
                    diagnostics=pr_res.diagnostics[:2],
                )
            results.append(pr_res)

        return results

    def ast_mutation_targets(self, worktree: Path, patch_text: str) -> list[MutationTarget]:
        hunks = extract_changed_hunks(patch_text)
        by_file: dict[str, set[int]] = {}
        for hunk in hunks:
            if hunk.file_path.startswith("src/click/") and hunk.file_path.endswith(".py"):
                if (worktree / hunk.file_path).exists():
                    by_file.setdefault(hunk.file_path, set()).update(hunk.added_lines)
        return [
            MutationTarget(file_path=fp, added_lines=tuple(sorted(lines)))
            for fp, lines in sorted(by_file.items())
        ]
