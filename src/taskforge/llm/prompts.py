"""Structured prompts for every TaskForge agent role (Ideator, Contract, Solution, Blind Tests, Auditor, Repair)."""

from __future__ import annotations

import json

from ..models.knowledge import DomainSpec, RepoKnowledgeGraph
from ..models.task_spec import BehavioralContract, TaskSpec
from ..models.validation import MutantResult


def build_ideator_prompts(
    *,
    domain: DomainSpec,
    knowledge_graph: RepoKnowledgeGraph,
    existing_specs: list[TaskSpec],
    rejection_feedback: list[str] | None = None,
) -> tuple[str, str]:
    system = (
        "You are a Principal Benchmark Architect for pallets/click 8.5.1.\n"
        "Your job is to design a realistic, high-value, substantively NEW feature-development task "
        "(NOT a bug fix, NOT an upstream-already-implemented PR, NOT trivial cosmetic change) "
        "grounded strictly in pallets/click 8.5.1's real architecture.\n\n"
        "HARD CLICK 8.5.1 INVARIANTS YOU MUST RESPECT:\n"
        f"- Unix startup eager-import allowlist (26 modules): {knowledge_graph.allowed_eager_imports_unix}\n"
        "- NEVER propose features that unconditionally mutate to_info_dict() on existing classes unless opt-in.\n"
        "- NEVER give an instance attribute/flag and a method on the same class the exact same Python name (e.g., use `enable_<feature>: bool` for the flag and `<verb>_<feature>(...)` for the method).\n"
        "- NEVER propose any feature overlapping post-8.5.1 upstream commits or PRs.\n"
        "- Every requirement MUST have a unique ID REQ-01..REQ-NN (6 to 12 clauses).\n"
        "- Slug must be lowercase kebab-case starting with `click-`.\n"
    )
    existing_summary = [
        {
            "slug": s.slug,
            "domain_id": s.domain_id,
            "mechanism_class": s.mechanism_class,
            "target_symbols": s.target_symbols,
            "title": s.contract.feature_title,
        }
        for s in existing_specs
    ]
    blocked_prs = [
        f"PR #{c.pr_number or 'N/A'}: {c.subject}"
        for c in knowledge_graph.upstream_corpus.blocked_commits[:30]
    ]
    feedback_section = ""
    if rejection_feedback:
        feedback_section = (
            "\nPREVIOUS CANDIDATE WAS REJECTED FOR THESE REASONS (YOU MUST FIX ALL OF THEM):\n"
            + "\n".join(f"- {r}" for r in rejection_feedback)
            + "\n"
        )

    user = (
        f"TARGET DOMAIN: {domain.domain_id} — {domain.name}\n"
        f"Description: {domain.description}\n"
        f"Primary files: {domain.primary_files}\n"
        f"Extension hooks: {domain.extension_hooks}\n"
        f"Allowed mechanism classes: {domain.mechanism_classes}\n"
        f"CLI surfaces: {domain.cli_surfaces}\n"
        f"Prohibited patterns: {domain.prohibited_patterns}\n\n"
        f"EXISTING ACCEPTED TASKS (MUST BE STRICTLY ORTHOGONAL):\n{json.dumps(existing_summary, indent=2)}\n\n"
        f"BLOCKED UPSTREAM POST-8.5.1 COMMITS (MUST NOT OVERLAP):\n"
        + "\n".join(f"- {p}" for p in blocked_prs)
        + feedback_section
        + "\nGenerate one complete TaskSpec JSON object with rich BehavioralContract clauses (REQ-01..REQ-08+)."
    )
    return system, user


ISSUE_REGISTERS: dict[str, str] = {
    "user_feature_request": (
        "Adopt a realistic **User Feature Request** engineering issue register: open with a concise "
        "real-world CLI developer pain point and concrete usage scenario before specifying exact API "
        "contracts, REQ-01..REQ-NN clauses, edge cases, and Click 8.5.1 invariants."
    ),
    "maintainer_rfc": (
        "Adopt a **Maintainer RFC Proposal** register: open with Motivation, Proposed Design & "
        "Architecture, and Public API Signatures before enumerating REQ-01..REQ-NN clauses, "
        "backward-compatibility guarantees, and non-goals."
    ),
    "ecosystem_compat": (
        "Adopt an **Ecosystem Compatibility Issue** register: frame the specification around "
        "interoperability with external shells, terminal standards, or downstream CLI tooling "
        "before specifying exact REQ-01..REQ-NN clauses, precedence tables, and invariants."
    ),
    "library_integration": (
        "Adopt a **Library Integration Spec** register: frame the specification as a formal "
        "downstream library integration contract with explicit input/output examples, REQ-01..REQ-NN "
        "clauses, error semantics, and strict typing constraints."
    ),
}


def build_instruction_prompts(
    *,
    task_spec: TaskSpec,
    knowledge_graph: RepoKnowledgeGraph,
    issue_register: str | None = None,
) -> tuple[str, str]:
    register_keys = list(ISSUE_REGISTERS.keys())
    if issue_register and issue_register in ISSUE_REGISTERS:
        chosen_register = issue_register
    else:
        idx = sum(ord(ch) for ch in task_spec.slug) % len(register_keys)
        chosen_register = register_keys[idx]
    register_directive = ISSUE_REGISTERS[chosen_register]

    system = (
        "You are a Technical Specification Writer authoring `instruction.md` for an autonomous coding agent.\n"
        f"STYLE REGISTER ({chosen_register}): {register_directive}\n"
        "RULES:\n"
        "1. Write crystal-clear, unambiguous, self-contained engineering requirements grounded in Click 8.5.1.\n"
        "2. Explicitly reference EVERY requirement ID (`REQ-01`, `REQ-02`, ...) from the BehavioralContract.\n"
        "3. Specify exact public API signatures, parameter names, defaults, exception classes, exit codes, "
        "edge cases, decorator forwarding (e.g., `@group.command(section=...)`), `bar_template` / `%(info)s` "
        "formatting separators when touching `ProgressBar`, and backward-compatibility guarantees.\n"
        "4. NEVER leak hidden test file names (`test_feature_...`), `pass_to_pass.json`, `fail_to_pass.json`, "
        "`solve.sh`, `solution.patch`, `grade.py`, or private helper function names.\n"
        "5. Return pure Markdown (no surrounding ```markdown fence)."
    )
    user = (
        f"Repository: {knowledge_graph.repo_name} @ {knowledge_graph.base_tag} ({knowledge_graph.base_commit})\n"
        f"TaskSpec:\n```json\n{task_spec.model_dump_json(indent=2)}\n```\n\n"
        "Author the complete `instruction.md` specification."
    )
    return system, user


def build_solution_prompts(
    *,
    task_spec: TaskSpec,
    instruction_md: str,
    knowledge_graph: RepoKnowledgeGraph,
    source_excerpts: dict[str, str],
    repair_feedback: str | None = None,
) -> tuple[str, str]:
    system = (
        "You are a Staff Python Engineer implementing the reference oracle solution for pallets/click 8.5.1.\n"
        "HARD CONSTRAINTS:\n"
        "1. Modify ONLY files under `src/click/` (never touch `tests/` or `pyproject.toml`).\n"
        "2. Obey Click's 26-module Unix eager-import allowlist: NEVER add top-level imports outside "
        f"{knowledge_graph.allowed_eager_imports_unix} in eager modules (use lazy imports inside functions/methods!).\n"
        "3. Preserve Python 3.10+ typing compatibility (use `from __future__ import annotations`, `t.Any`, "
        "and matching `@t.overload` signatures whenever adding new Literal keys or keyword arguments to "
        "overloaded Click APIs such as `get_completion_class`, `prompt`, or `progressbar`) "
        "so `mypy` and `pyright --verifytypes click` pass with zero errors. NEVER add speculative `# type: ignore[...]` "
        "comments unless specifically required by a mypy error (Click runs with `warn_unused_ignores=True`).\n"
        "4. Preserve exact `to_info_dict()` schemas on existing classes when the new feature is not enabled; "
        "if modifying `CliRunner.isolation()`, ALWAYS reset any new runner state in the `finally:` block.\n"
        "   In Click 8.5.1 `Command.parse_args`, `ctx.params` holds the `UNSET` sentinel until AFTER the `UNSET -> None` conversion loop — "
        "always run post-parse hooks/constraints AFTER `UNSET` values are converted to `None`!\n"
        "   In Click 8.5.1 `Context.__init__`, `Command.context_settings` is unpacked directly as keyword arguments into `Context.__init__` "
        "— declare new context settings as explicit keyword parameters with defaults on `Context.__init__` (NEVER reference an undefined `context_settings` local variable!).\n"
        "   Always use `raise ... from e` inside `except` blocks (Ruff B904) and descriptive loop variable names (never `l`, Ruff E741).\n"
        "   Check user-provided parameters cleanly with `ctx.get_parameter_source(name) in (ParameterSource.COMMANDLINE, ParameterSource.ENVIRONMENT)` "
        "(avoid redundant dead guards like `source is not None` or `val != ()` that create untestable branches).\n"
        "5. Zero external network calls, zero dynamic `eval`/`exec`, zero deprecation warnings.\n"
        "6. Double-check EVERY stdlib name you reference (such as `re`, `datetime`, `collections`, etc.) is "
        "actually imported in that file (top-level only if in the 26-module allowlist; otherwise lazily inside the function/method!).\n"
        "7. NEVER write placeholder comments like 'omitted for brevity' and NEVER drop existing `**attrs: t.Any` / `**extra: t.Any` kwargs or modify/delete existing unrelated sibling classes, methods, docstrings, or multiline shell templates (`_SOURCE_BASH`, `_SOURCE_FISH`, `_SOURCE_POWERSHELL`, `BashComplete`, `ZshComplete`, `FishComplete`, `PowerShellComplete`, or base `ShellComplete.get_completions`); "
        "when adding a new subclass (e.g., `NushellComplete`), place its `_SOURCE_*` constant and class cleanly right above `_available_shells` without touching any other class! "
        "Keep every `search` block SHORT (3-12 verbatim Python code lines directly copied from the excerpt above — anchor on clean `def`/`class`/dict lines like `_available_shells`).\n"
        "8. Output a JSON object with `edits` (`{file_path, search, replace}`) and/or `new_files` (`{file_path, content}`)."
    )
    excerpts_text = "\n\n".join(
        f"=== FILE: {path} ===\n```python\n{content}\n```"
        for path, content in source_excerpts.items()
    )
    repair_block = (
        f"\nREPAIR DIAGNOSTICS FROM PREVIOUS ATTEMPT (FIX EVERY ITEM):\n{repair_feedback}\n"
        if repair_feedback
        else ""
    )
    user = (
        f"SPECIFICATION (`instruction.md`):\n{instruction_md}\n\n"
        f"BEHAVIORAL CONTRACT:\n```json\n{task_spec.contract.model_dump_json(indent=2)}\n```\n\n"
        f"CURRENT SOURCE EXCERPTS:\n{excerpts_text}\n"
        f"{repair_block}\n"
        "Return a JSON object with `edits` (list of `{file_path, search, replace}` exact edits or "
        "`new_files` `{file_path, content}`) implementing every requirement cleanly."
    )
    return system, user


def build_blind_test_prompts(
    *,
    task_spec: TaskSpec,
    instruction_md: str,
    feature_test_filename: str,
    repair_feedback: str | None = None,
) -> tuple[str, str]:
    """Dual-blind test synthesizer: receives ONLY instruction.md + BehavioralContract (NEVER solution.patch!)."""
    system = (
        "You are an Independent Verification Engineer writing acceptance tests strictly from the specification.\n"
        "You are INTENTIONALLY BLIND to any reference implementation patch.\n\n"
        "MANDATORY TEST ENGINEERING RULES:\n"
        "1. Every test function MUST include a docstring tag `[REQ-XX]` (e.g. `\"\"\"[REQ-01] Verify ...\"\"\"`) "
        "mapping explicitly to one or more requirement IDs from the specification, and EVERY `REQ-XX` MUST be covered! "
        "NEVER use `@pytest.mark.req(...)` or any custom unregistered pytest mark (Click enforces `filterwarnings=['error']`, "
        "so unregistered marks crash pytest collection with PytestUnknownMarkWarning!).\n"
        "2. Import any newly added Click symbols INSIDE each test function (NOT at module top-level), "
        "so the baseline unmodified codebase fails at test-call time rather than pytest collection time.\n"
        "3. NEVER use deprecated `CliRunner.isolated_filesystem()` (use pytest's `tmp_path` fixture instead).\n"
        "4. Use `click.testing.CliRunner` and clean isolated fixtures; never leak global state across tests "
        "(must pass under `pytest-randomly` with any seed!). Always pass `context_settings={...}` on `@click.command(context_settings=...)` "
        "(NEVER pass `context_settings=` to `CliRunner.invoke(...)`!). When tests create temporary files via `tmp_path` "
        "and reference them inside response/config files (including nested `@f2.txt` recursion tests!), ALWAYS call "
        "`monkeypatch.chdir(tmp_path)` and write relative filenames like `'@args.txt'` / `'@f2.txt'` (NEVER write raw `f'@{f2}'` "
        "which breaks when temp paths contain spaces/backslashes, and NEVER wrap `runner.invoke` argv elements in literal quotes!).\n"
        "5. Every test function — INCLUDING backward-compatibility tests — MUST explicitly assert at least one NEW API attribute, "
        "parameter, method, or class introduced by this feature so that 100% of F2P tests fail (`0/N`) on unmodified Click 8.5.1! "
        "ALWAYS check new attributes on an INSTANCE (e.g., `ctx = click.Context(cli); assert ctx.enable_response_files is False`), "
        "NEVER via `hasattr(click.Context, ...)` on the class (instance attributes set in `__init__` are not class attributes!). "
        "NEVER monkeypatch OR subclass the method under test itself (e.g., subclassing `NushellComplete` to override `get_completions` "
        "bypasses `NushellComplete.get_completions`!); to test exception handling inside a subclass override, monkeypatch the "
        "BASE class method (`ShellComplete.get_completions`) or a command callback instead! "
        "Whenever you monkeypatch any helper/base method (such as `get_completions(args, incomplete)`), ALWAYS accept `lambda *a, **kw: ...` "
        "so your mock never raises `TypeError: takes 0 positional arguments`!\n"
        "6. Zero network calls, zero `subprocess`, zero real secrets, zero flaky timing assertions.\n"
        "7. Match CLI error messages case-insensitively (`in result.output.lower()`) unless exact casing "
        "is explicitly mandated in `instruction.md`; remember Click's base `ParamType.to_info_dict()` uses "
        "`param_type` and `name` keys (NOT `type`). Never overfit abstract-base-class implementation details "
        "(prefer `hasattr(Base, 'method')` and `issubclass(Sub, Base)` over assuming `abc.ABC`). For retry/abort "
        "tests (e.g., `max_retries`), ALWAYS include trailing valid input on stdin so EOF cannot mask a broken "
        "retry counter; for explicit UTF-8 file tests, monkeypatch `builtins.open`/`io.open` default encoding to "
        "`'ascii'` when `encoding is None` rather than spawning `subprocess`.\n"
        "8. Write thorough happy-path, edge-case, error-handling, interaction, backward-compat, AND at least one "
        "deterministic-seeded (`random.Random(2026)`) property/metamorphic invariant test (`def test_property_...`) "
        "(8 to 20 well-focused test functions total).\n"
        "9. Return ONLY valid Python source code inside a single ```python ... ``` code block."
    )
    repair_block = (
        f"\nDIAGNOSTICS TO ADDRESS:\n{repair_feedback}\n" if repair_feedback else ""
    )
    user = (
        f"TARGET TEST FILE: tests/{feature_test_filename}\n\n"
        f"SPECIFICATION (`instruction.md`):\n{instruction_md}\n\n"
        f"REQUIREMENTS SUMMARY:\n```json\n{task_spec.contract.model_dump_json(indent=2)}\n```\n"
        f"{repair_block}\n"
        "Write the complete, deterministic, self-contained pytest module."
    )
    return system, user


def build_counterfactual_auditor_prompts(
    *,
    instruction_md: str,
    contract: BehavioralContract,
    feature_test_code: str,
) -> tuple[str, str]:
    system = (
        "You are an Adversarial Spec-Sufficiency Auditor.\n"
        "Compare `instruction.md` against the generated acceptance tests (`test_feature_*.py`).\n"
        "Identify ANY test assertion that relies on an undocumented behavior, exact error wording, "
        "default value, return type, or edge case NOT explicitly specified in `instruction.md`.\n"
        "Mark genuine ambiguities that could cause a valid independent implementation to fail as `BLOCKER`, "
        "and minor clarifications as `WARNING`. If the spec is fully sufficient, return an empty findings list."
    )
    user = (
        f"INSTRUCTION.MD:\n{instruction_md}\n\n"
        f"CONTRACT:\n```json\n{contract.model_dump_json(indent=2)}\n```\n\n"
        f"ACCEPTANCE TESTS:\n```python\n{feature_test_code}\n```\n\n"
        "Audit every test assertion for undocumented assumptions."
    )
    return system, user


def build_mutation_strengthen_prompts(
    *,
    instruction_md: str,
    contract: BehavioralContract,
    feature_test_code: str,
    survived_mutants: list[MutantResult],
    repair_feedback: str | None = None,
) -> tuple[str, str]:
    system = (
        "You are a Mutation-Guided Test Hardening Engineer.\n"
        "Some subtle behavioral mutations in the implementation survived the current acceptance test suite.\n"
        "KEEP ALL existing test functions intact and passing, and ADD targeted, specification-grounded test functions "
        "to kill the surviving behavioral mutants (including: (a) adding an extra UNRELATED option to commands so name-matching flips "
        "like `param.name == target` -> `!=` are caught, (b) testing options whose values come from defaults vs CLI/envvar, "
        "(c) testing 0, 1, and all options provided, custom error messages, and boundary values, and "
        "(d) if survived mutants are inside a method like `get_completion_args()`, directly call that method with real env vars/inputs "
        "such as empty buffer, trailing space `'prog sub '`, and multi-word partial `'prog sub1 sub2 pa'` rather than mocking it away, "
        "(e) for index/slice `BOUNDARY_SHIFT` (e.g., `1 -> 2`), pass 3+ words/elements so index 1 vs index 2 differs, and "
        "(f) for optional-field `BRANCH_NEGATE` inside an aggregator method, assert output on a mixed list containing BOTH a populated field AND a `None`/empty field!).\n"
        "HARD RULES FOR EVERY NEW TEST FUNCTION:\n"
        "1. Put `[REQ-XX]` in the docstring (NEVER `@pytest.mark.req`).\n"
        "2. Import newly added Click symbols INSIDE each test function (NOT at module top-level).\n"
        "3. Every test function MUST exercise/assert at least one NEW API symbol so baseline unmodified Click fails 100% (nop=0.0).\n"
        "4. NEVER use deprecated `runner.isolated_filesystem()` (use `tmp_path`).\n"
        "5. Return the COMPLETE updated pytest module inside a single ```python ... ``` code block."
    )
    mut_summary = [
        {
            "mutant_id": m.mutant_id,
            "operator": m.operator,
            "file": m.file_path,
            "line": m.line_number,
            "original": m.original_snippet,
            "mutated": m.mutated_snippet,
            "mapped_req_ids": m.mapped_req_ids,
        }
        for m in survived_mutants[:25]
    ]
    fb_block = f"\nPREVIOUS HARDENING ATTEMPT ERRORS (FIX THESE):\n{repair_feedback}\n" if repair_feedback else ""
    user = (
        f"SPECIFICATION:\n{instruction_md}\n\n"
        f"CURRENT TEST FILE:\n```python\n{feature_test_code}\n```\n\n"
        f"SURVIVED MUTANTS ({len(survived_mutants)} total, showing up to 25):\n```json\n{json.dumps(mut_summary, indent=2)}\n```"
        f"{fb_block}\n"
        "Strengthen the test file to kill these surviving mutants while keeping all existing tests passing and nop=0.0."
    )
    return system, user


def build_alt_solution_prompts(
    *,
    instruction_md: str,
    knowledge_graph: RepoKnowledgeGraph,
    source_excerpts: dict[str, str],
    primary_style_hint: str = "",
    repair_feedback: str | None = None,
) -> tuple[str, str]:
    """Prompt an independent engineer to implement a structurally distinct Dual-Oracle (`SOLUTION=2`)."""
    system = (
        "You are an Independent Staff Python Engineer implementing an ALTERNATIVE valid reference solution "
        "(`SOLUTION=2`) for pallets/click 8.5.1 strictly from `instruction.md`.\n"
        "GOAL: Satisfy 100% of the public API contract and requirements using a STRUCTURALLY DISTINCT "
        "internal implementation compared to a naive/inline approach — for example, decompose core logic "
        "into clean private module-level helper functions or an internal dataclass/helper table with different "
        "control flow, while preserving identical external behavior, signatures, defaults, exceptions, and "
        "Click 8.5.1 invariants.\n\n"
        "HARD CONSTRAINTS:\n"
        "1. Modify ONLY files under `src/click/` (never touch `tests/` or `pyproject.toml`).\n"
        "2. Obey Click's 26-module Unix eager-import allowlist: NEVER add top-level imports outside "
        f"{knowledge_graph.allowed_eager_imports_unix} in eager modules (use lazy imports inside functions/methods!).\n"
        "3. Preserve Python 3.10+ typing compatibility (`from __future__ import annotations`, `mypy`, `pyright --verifytypes click`).\n"
        "4. Preserve exact `to_info_dict()` schemas on existing classes when the feature is disabled.\n"
        "5. NEVER delete existing Click classes, methods, functions, or multiline templates.\n"
        "6. Keep every `search` block SHORT (3-12 verbatim Python lines copied from the excerpt).\n"
        "7. Output a JSON object with `rationale`, `edits` (`{file_path, search, replace}`), and/or `new_files`."
    )
    excerpts_text = "\n\n".join(
        f"=== FILE: {path} ===\n```python\n{content}\n```"
        for path, content in source_excerpts.items()
    )
    style_note = (
        f"\nARCHITECTURAL DIFFERENTIATION DIRECTIVE:\n{primary_style_hint}\n"
        if primary_style_hint
        else (
            "\nARCHITECTURAL DIFFERENTIATION DIRECTIVE:\n"
            "Factor the implementation using distinct private helper functions/classes (prefixed with `_alt_` or "
            "cleanly modularized helpers) and an alternative control-flow decomposition so AST structure differs "
            "meaningfully while remaining 100% idiomatic Click Python.\n"
        )
    )
    repair_block = (
        f"\nREPAIR DIAGNOSTICS FROM PREVIOUS ATTEMPT (FIX EVERY ITEM):\n{repair_feedback}\n"
        if repair_feedback
        else ""
    )
    user = (
        f"SPECIFICATION (`instruction.md`):\n{instruction_md}\n\n"
        f"{style_note}\n"
        f"CURRENT SOURCE EXCERPTS:\n{excerpts_text}\n"
        f"{repair_block}\n"
        "Return a SolutionEditPlan JSON implementing the full specification via a cleanly distinct internal structure."
    )
    return system, user
