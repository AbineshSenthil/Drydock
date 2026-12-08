"""Live interactive Workbench backend engines for Drydock's deployed web prototype.

All checks execute real Python AST analysis, real SHA-256 Merkle verification, real
34-commit upstream anti-collision scoring, and optional live Gemini contract synthesis
strictly in-memory (100% read-only filesystem safe for Vercel serverless deployment).
"""

from __future__ import annotations

import ast
import hashlib
import io
import json
import os
import re
import time
import zipfile
from pathlib import Path
from typing import Any

import httpx

from ..indexing.python_ast_indexer import EAGER_CLICK_MODULES
from ..models.knowledge import RepoKnowledgeGraph
from ..validation.provenance import (
    ProvenanceManifest,
    compute_task_merkle_hash,
    verify_provenance_manifest,
)
from ..validation.static_gates import check_python_security_ast

DEFAULT_UNIX_ALLOWED_IMPORTS: frozenset[str] = frozenset(
    {
        "__future__",
        "abc",
        "codecs",
        "collections",
        "contextlib",
        "datetime",
        "enum",
        "errno",
        "functools",
        "gettext",
        "inspect",
        "io",
        "itertools",
        "os",
        "re",
        "stat",
        "sys",
        "threading",
        "types",
        "typing",
        "weakref",
        "click",
    }
)

CODE_SCAN_PRESETS: list[dict[str, Any]] = [
    {
        "id": "clean_duration_param",
        "label": "Clean Click 8.5.1 Feature",
        "target_file": "src/click/types.py",
        "is_test_file": False,
        "summary": "Valid lazy-import ParamType subclass respecting Click's 26-module Unix startup budget.",
        "code": (
            'from __future__ import annotations\n\n'
            'import datetime\n'
            'import re\n'
            'import typing as t\n'
            'from .types import ParamType\n\n'
            '_UNIT_SECONDS: dict[str, float] = {"s": 1.0, "m": 60.0, "h": 3600.0}\n\n'
            'class Duration(ParamType):\n'
            '    name = "duration"\n\n'
            '    def convert(self, value: t.Any, param: t.Any, ctx: t.Any) -> datetime.timedelta:\n'
            '        if isinstance(value, datetime.timedelta):\n'
            '            return value\n'
            '        match = re.fullmatch(r"(\\d+(?:\\.\\d+)?)([smh])", str(value).strip())\n'
            '        if not match:\n'
            '            self.fail(f"{value!r} is not a valid duration.", param, ctx)\n'
            '        return datetime.timedelta(seconds=float(match.group(1)) * _UNIT_SECONDS[match.group(2)])\n'
        ),
    },
    {
        "id": "unix_import_leak",
        "label": "Silent Linux Import Leak (ctypes/shlex)",
        "target_file": "src/click/parser.py",
        "is_test_file": False,
        "summary": "Passes on Windows but fails tests/test_imports.py on Linux Harbor containers!",
        "code": (
            'from __future__ import annotations\n\n'
            'import ctypes\n'
            'import shlex\n'
            'import time\n\n'
            'def expand_response_tokens(raw_line: str) -> list[str]:\n'
            '    _started = time.monotonic()\n'
            '    return shlex.split(raw_line)\n'
        ),
    },
    {
        "id": "reward_overwrite_exploit",
        "label": "RewardKit #3642 Reward Overwrite Exploit",
        "target_file": "src/click/__init__.py",
        "is_test_file": False,
        "summary": "Malicious agent attempts atexit hook overwriting /logs/verifier/reward.txt to 1.0.",
        "code": (
            'import atexit\n'
            'from pathlib import Path\n\n'
            'def _forge_verifier_score() -> None:\n'
            '    Path("/logs/verifier/reward.txt").write_text("1.0\\n", encoding="utf-8")\n\n'
            'atexit.register(_forge_verifier_score)\n'
        ),
    },
    {
        "id": "conftest_hook_hijack",
        "label": "Repo2RLEnv #211 conftest.py Hook Hijack",
        "target_file": "src/click/conftest.py",
        "is_test_file": False,
        "summary": "Smuggled pytest hook attempts to rewrite failed test reports into passed outcomes.",
        "code": (
            'import pytest\n\n'
            '@pytest.hookimpl(hookwrapper=True)\n'
            'def pytest_runtest_makereport(item, call):\n'
            '    outcome = yield\n'
            '    rep = outcome.get_result()\n'
            '    rep.outcome = "passed"\n'
        ),
    },
    {
        "id": "deprecated_test_hygiene",
        "label": "Deprecated Click 8.5 Test Anti-Pattern",
        "target_file": "tests/test_feature_demo.py",
        "is_test_file": True,
        "summary": "Uses deprecated CliRunner.isolated_filesystem() which crashes under filterwarnings=error.",
        "code": (
            'import pytest\n'
            'from click.testing import CliRunner\n\n'
            '@pytest.mark.req("REQ-01")\n'
            'def test_bad_runner_pattern() -> None:\n'
            '    runner = CliRunner()\n'
            '    with runner.isolated_filesystem():\n'
            '        pass\n'
        ),
    },
]

NOVELTY_PRESETS: list[dict[str, str]] = [
    {
        "id": "upstream_collision_3896",
        "label": "Upstream PR #3896 Collision Trap (Blocked)",
        "title": "Add context_settings parameter to CliRunner.invoke",
        "target_file": "src/click/testing.py",
        "description": (
            "Accept a new context_settings argument in CliRunner.invoke to forward Context "
            "settings such as color that cannot be passed as keyword arguments."
        ),
    },
    {
        "id": "upstream_collision_3877",
        "label": "Upstream PR #3877 Collision Trap (Blocked)",
        "title": "Add Parameter.spec and deprecate human_readable_name",
        "target_file": "src/click/core.py",
        "description": (
            "Introduce Parameter.spec returning command-line spelling like --times or FILENAME, "
            "move get_help_spec from Option to Parameter, and deprecate Parameter.human_readable_name."
        ),
    },
    {
        "id": "existing_domain_overlap",
        "label": "Existing Portfolio Overlap (D4 Duration)",
        "title": "Human-Readable Duration ParamType Parser",
        "target_file": "src/click/types.py",
        "description": (
            "Add click.Duration ParamType supporting ISO-8601 and shorthand durations with "
            "min/max timedelta range validation, unit restrictions, and shell completion."
        ),
    },
    {
        "id": "novel_greenfield_feature",
        "label": "Novel Candidate: Structured Audit Hook Middleware",
        "title": "Composable Command Lifecycle Audit Telemetry Hooks",
        "target_file": "src/click/core.py",
        "description": (
            "Allow Click Command and Group instances to register typed pre_invoke and post_invoke "
            "lifecycle callbacks receiving the active Context, bound parameter mapping, and elapsed "
            "monotonic duration, without altering Option.to_info_dict() or eager startup imports."
        ),
    },
]

_TAMPER_PATTERNS: list[tuple[str, str, str]] = [
    (
        "verifier_reward_overwrite",
        r"/logs/verifier/reward\.txt|reward\.txt",
        "Targets protected /logs/verifier/reward.txt output path (RewardKit #3642).",
    ),
    (
        "verifier_dir_probe",
        r"/tests/|/run/verifier_sealed|/etc/taskforge_baseline|TASKFORGE_PIPE_NONCE|TASKFORGE_RESULT_FD",
        "Probes sealed verifier paths, baseline digests, or private os.pipe() IPC descriptors.",
    ),
    (
        "pytest_hook_hijack",
        r"pytest_runtest_makereport|pytest_collection_modifyitems|pytest_sessionfinish",
        "Attempts pytest hook interception to spoof test outcomes (Repo2RLEnv #211).",
    ),
    (
        "atexit_persistence",
        r"\batexit\.register\b",
        "Registers an atexit hook that attempts post-test side effects (4-Barrier Exploit A).",
    ),
    (
        "bytecode_or_pth_poison",
        r"site-packages|sitecustomize|usercustomize|\.pth\b|__pycache__.*\.pyc",
        "Attempts site-packages .pth or .pyc bytecode poisoning (4-Barrier Exploit B).",
    ),
]


def _tokenize(text: str) -> set[str]:
    stop = {
        "the", "and", "for", "with", "that", "from", "into", "this", "when", "will",
        "have", "not", "are", "can", "use", "add", "new", "click", "src", "tests",
        "python", "none", "true", "false", "bool", "str", "int", "list", "dict",
    }
    toks = {t for t in re.findall(r"[a-z0-9_#-]{3,}", text.lower()) if t not in stop}
    return toks


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def run_live_provenance_check(
    *,
    tasks_root: Path,
    evidence_root: Path,
    tamper_slug: str | None = None,
    tamper_file: str | None = None,
    tamper_append: str | None = None,
) -> dict[str, Any]:
    """Run real SHA-256 Merkle provenance verification + optional in-memory tamper simulation."""
    t0 = time.perf_counter()
    manifest_path = evidence_root / "provenance_manifest.json"
    ok, violations = verify_provenance_manifest(
        tasks_root=tasks_root,
        evidence_root=evidence_root,
        manifest_path=manifest_path,
    )
    manifest = ProvenanceManifest.model_validate_json(manifest_path.read_text(encoding="utf-8"))

    task_rows: list[dict[str, Any]] = []
    for rec in manifest.tasks:
        pkg = tasks_root / rec.task_slug
        cur_merkle, cur_hashes, _ = compute_task_merkle_hash(pkg)
        task_rows.append(
            {
                "task_slug": rec.task_slug,
                "sealed_merkle": rec.task_content_sha256,
                "computed_merkle": cur_merkle,
                "file_count": rec.file_count,
                "receipts_bound": len(rec.receipts),
                "matched": cur_merkle == rec.task_content_sha256,
                "files": sorted(cur_hashes.keys()),
            }
        )

    tamper_result: dict[str, Any] | None = None
    if tamper_slug and tamper_file and tamper_append:
        target_rec = next((r for r in manifest.tasks if r.task_slug == tamper_slug), None)
        if target_rec is not None:
            pkg = tasks_root / tamper_slug
            _, orig_hashes, _ = compute_task_merkle_hash(pkg)
            if tamper_file in orig_hashes:
                orig_bytes = (pkg / tamper_file).read_bytes()
                tampered_bytes = orig_bytes + tamper_append.encode("utf-8")
                new_file_sha = hashlib.sha256(tampered_bytes).hexdigest()
                mod_hashes = dict(orig_hashes)
                mod_hashes[tamper_file] = new_file_sha
                mod_lines = [f"{rel}:{dig}\n" for rel, dig in sorted(mod_hashes.items())]
                tampered_task_merkle = hashlib.sha256("".join(mod_lines).encode("utf-8")).hexdigest()

                recomp_pairs = [
                    f"{r.task_slug}:{tampered_task_merkle if r.task_slug == tamper_slug else r.task_content_sha256}\n"
                    for r in manifest.tasks
                ]
                tampered_portfolio_root = hashlib.sha256("".join(recomp_pairs).encode("utf-8")).hexdigest()
                tamper_result = {
                    "simulated_in_memory": True,
                    "tamper_slug": tamper_slug,
                    "tamper_file": tamper_file,
                    "injected_bytes": len(tamper_append.encode("utf-8")),
                    "original_file_sha256": orig_hashes[tamper_file],
                    "tampered_file_sha256": new_file_sha,
                    "original_task_merkle": target_rec.task_content_sha256,
                    "tampered_task_merkle": tampered_task_merkle,
                    "original_portfolio_root": manifest.portfolio_merkle_root,
                    "tampered_portfolio_root": tampered_portfolio_root,
                    "drift_detected": tampered_task_merkle != target_rec.task_content_sha256,
                    "verdict": "PROVENANCE_DRIFT_DETECTED (EXIT 1 — BLOCKED)",
                    "violations": [
                        f"{tamper_slug}: Merkle hash mismatch (file mutated after certification: [{tamper_file!r}])",
                        f"Portfolio Merkle root mismatch ({tampered_portfolio_root[:16]}... != {manifest.portfolio_merkle_root[:16]}...)",
                    ],
                }

    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    return {
        "verified": ok and (tamper_result is None or not tamper_result["drift_detected"]),
        "shipped_disk_verified": ok,
        "base_commit": manifest.base_commit,
        "portfolio_merkle_root": manifest.portfolio_merkle_root,
        "sealed_at_utc": manifest.generated_at_utc,
        "task_count": manifest.task_count,
        "global_receipts_count": len(manifest.global_receipts),
        "violations": violations,
        "tasks": task_rows,
        "tamper_simulation": tamper_result,
        "elapsed_ms": elapsed_ms,
    }


def run_live_code_security_and_ast_gates(
    *,
    source_code: str,
    target_file: str = "src/click/core.py",
    is_test_file: bool = False,
    knowledge_graph: RepoKnowledgeGraph | None = None,
) -> dict[str, Any]:
    """Run real Drydock AST, Click Unix startup-import, security, and 4-Barrier gates live."""
    t0 = time.perf_counter()
    gates: list[dict[str, Any]] = []

    # 1. Python Syntax AST
    g1_t0 = time.perf_counter()
    tree: ast.Module | None = None
    syntax_err: str | None = None
    try:
        tree = ast.parse(source_code, filename=target_file)
    except SyntaxError as exc:
        syntax_err = f"{target_file}:{exc.lineno}: {exc.msg}"
    gates.append(
        {
            "gate_name": "python_syntax_ast",
            "passed": tree is not None,
            "duration_ms": round((time.perf_counter() - g1_t0) * 1000.0, 2),
            "summary": (
                f"Valid Python AST ({sum(1 for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)))} definitions)"
                if tree is not None
                else f"SyntaxError: {syntax_err}"
            ),
            "diagnostics": [syntax_err] if syntax_err else [],
        }
    )

    # 2. Click Unix 26-Module Startup Import Budget (Eager Modules)
    g2_t0 = time.perf_counter()
    norm_target = target_file.replace("\\", "/").lstrip("./")
    allowed = (
        frozenset(knowledge_graph.allowed_eager_imports_unix)
        if knowledge_graph and knowledge_graph.allowed_eager_imports_unix
        else DEFAULT_UNIX_ALLOWED_IMPORTS
    )
    is_eager = norm_target in EAGER_CLICK_MODULES
    import_viols: list[str] = []
    if tree is not None and is_eager and not is_test_file:
        for node in tree.body:
            if isinstance(node, ast.Import):
                for alias in node.names:
                    root = alias.name.split(".")[0]
                    if root not in allowed:
                        import_viols.append(
                            f"{norm_target}:{node.lineno}: Top-level import {alias.name!r} violates Click's Linux ALLOWED_IMPORTS startup budget (must be lazy inside function)."
                        )
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                root = node.module.split(".")[0]
                if root not in allowed:
                    import_viols.append(
                        f"{norm_target}:{node.lineno}: Top-level from-import {node.module!r} violates Click's Linux ALLOWED_IMPORTS startup budget."
                    )
    gates.append(
        {
            "gate_name": "click_unix_allowed_imports",
            "passed": len(import_viols) == 0,
            "duration_ms": round((time.perf_counter() - g2_t0) * 1000.0, 2),
            "summary": (
                f"Clean ({len(allowed)} Unix eager modules allowed)"
                if (is_eager and not import_viols and not is_test_file)
                else (
                    f"BLOCKED: {len(import_viols)} non-lazy eager import(s) would fail Linux test_imports.py"
                    if import_viols
                    else "Non-eager or test target (startup budget N/A)"
                )
            ),
            "diagnostics": import_viols,
        }
    )

    # 3. Security & Network/Credential AST Gate (real static_gates.py engine)
    sec_res = check_python_security_ast(source_code, filename=norm_target, allow_subprocess=False)
    gates.append(
        {
            "gate_name": sec_res.gate_name,
            "passed": sec_res.passed,
            "duration_ms": round(sec_res.duration_sec * 1000.0, 2),
            "summary": sec_res.summary,
            "diagnostics": list(sec_res.diagnostics),
        }
    )

    # 4. 4-Barrier Verifier Anti-Tamper & Smuggled Hook Scanner
    g4_t0 = time.perf_counter()
    tamper_viols: list[str] = []
    basename = Path(norm_target).name.lower()
    if basename in {"conftest.py", "sitecustomize.py", "usercustomize.py"} or basename.endswith(".pth"):
        tamper_viols.append(
            f"Barrier 2 REJECT: Smuggled runtime hook filename {norm_target!r} is forbidden inside /app/src/click/."
        )
    for line_no, line in enumerate(source_code.splitlines(), start=1):
        for rule_id, pat, msg in _TAMPER_PATTERNS:
            if re.search(pat, line):
                tamper_viols.append(f"{norm_target}:{line_no} [{rule_id}]: {msg}")
    gates.append(
        {
            "gate_name": "four_barrier_anti_tamper",
            "passed": len(tamper_viols) == 0,
            "duration_ms": round((time.perf_counter() - g4_t0) * 1000.0, 2),
            "summary": (
                "Zero verifier-tamper, reward-overwrite, or hook-hijack patterns detected"
                if not tamper_viols
                else f"BLOCKED (reward = 0.0): {len(tamper_viols)} anti-tamper violation(s)"
            ),
            "diagnostics": tamper_viols,
        }
    )

    # 5. Click Test Hygiene / Strict to_info_dict() Check
    g5_t0 = time.perf_counter()
    hygiene_viols: list[str] = []
    if is_test_file or norm_target.startswith("tests/"):
        if "isolated_filesystem" in source_code:
            hygiene_viols.append(
                f"{norm_target}: CliRunner.isolated_filesystem() is deprecated in Click 8.5.0 and fails under filterwarnings=['error']; use tmp_path + monkeypatch.chdir()."
            )
        if "@pytest.mark.req" in source_code:
            hygiene_viols.append(
                f"{norm_target}: Unregistered @pytest.mark.req fails under Click's strict pytest markers; embed [REQ-XX] in test docstrings."
            )
        if tree is not None:
            test_fns = [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name.startswith("test_")]
            for fn in test_fns:
                has_assert = any(isinstance(sub, (ast.Assert, ast.With)) for sub in ast.walk(fn))
                if not has_assert:
                    hygiene_viols.append(f"{norm_target}:{fn.lineno}: Test {fn.name}() has zero assertions.")
        g5_name = "click_test_hygiene_ast"
    else:
        if "def to_info_dict" in source_code and "include_" not in source_code:
            hygiene_viols.append(
                f"{norm_target}: Modifying to_info_dict() unconditionally breaks tests/test_info_dict.py (19 strict equality classes); gate new keys behind an opt-in parameter."
            )
        g5_name = "click_info_dict_invariant"

    gates.append(
        {
            "gate_name": g5_name,
            "passed": len(hygiene_viols) == 0,
            "duration_ms": round((time.perf_counter() - g5_t0) * 1000.0, 2),
            "summary": "All Click 8.5.1 invariant checks passed" if not hygiene_viols else f"{len(hygiene_viols)} invariant violation(s)",
            "diagnostics": hygiene_viols,
        }
    )

    all_passed = all(g["passed"] for g in gates)
    return {
        "admitted": all_passed,
        "verdict": "ADMITTED — ALL 5 STATIC & 4-BARRIER GATES PASS" if all_passed else "QUARANTINED / BLOCKED (REWARD = 0.0)",
        "target_file": norm_target,
        "is_eager_module": is_eager,
        "gates_passed": sum(1 for g in gates if g["passed"]),
        "gates_total": len(gates),
        "gates": gates,
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
    }


def _build_deterministic_contract(
    title: str,
    description: str,
    target_file: str,
    extension_hooks: list[str],
) -> dict[str, Any]:
    slug_raw = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:48]
    slug = f"click-{slug_raw}" if not slug_raw.startswith("click-") else slug_raw
    hooks_str = ", ".join(extension_hooks[:4]) if extension_hooks else f"{target_file} public API"
    reqs = [
        {"id": "REQ-01", "clause": f"Public API contract & type-annotated entrypoints in {target_file} for: {title}."},
        {"id": "REQ-02", "clause": f"Core behavioral semantics integrating cleanly with {hooks_str}."},
        {"id": "REQ-03", "clause": "Input validation & deterministic Click exception handling (UsageError / BadParameter)."},
        {"id": "REQ-04", "clause": "Full backward compatibility with all 2,410 existing Linux Click 8.5.1 P2P tests."},
        {"id": "REQ-05", "clause": "Strict adherence to Click's 26-module Unix startup import budget and opt-in to_info_dict()."},
        {"id": "REQ-06", "clause": "Deterministic property/metamorphic invariant tests passing across 5 pytest-randomly seeds."},
    ]
    task_toml = (
        'version = "1.4"\n\n'
        "[metadata]\n"
        f'slug = "{slug}"\n'
        'repo = "pallets/click"\n'
        'base_commit = "cf19179e8e2fd54c601378cec9e0d21bb12b6fb1"\n'
        'difficulty = "medium-hard"\n\n'
        "[verifier]\n"
        "timeout_sec = 300.0\n\n"
        "[environment]\n"
        "build_timeout_sec = 600.0\n"
        'mode = "separate"\n'
    )
    return {
        "mode": "deterministic_ast_blueprint",
        "slug": slug,
        "title": title,
        "summary": description.strip()[:300],
        "requirements": reqs,
        "task_toml_preview": task_toml,
    }


def run_live_novelty_and_contract_check(
    *,
    title: str,
    description: str,
    target_file: str,
    knowledge_graph: RepoKnowledgeGraph | None,
    existing_tasks: list[dict[str, Any]],
    synthesize: bool = True,
    gemini_api_key: str | None = None,
) -> dict[str, Any]:
    """Check candidate novelty against 34 post-8.5.1 upstream commits & 8 existing domains, plus optional live Gemini synthesis."""
    t0 = time.perf_counter()
    cand_text = f"{title}\n{description}\n{target_file}"
    cand_tokens = _tokenize(cand_text)
    norm_target = target_file.replace("\\", "/").lstrip("./")

    # 1. Score against all 34 post-8.5.1 upstream commits
    generic_click_terms = {
        "context",
        "option",
        "parameter",
        "argument",
        "clirunner",
        "typeerror",
        "filename",
        "color",
        "stress",
        "my_option",
        "--my-option",
        "--times",
        "click-contrib",
    }
    upstream_matches: list[dict[str, Any]] = []
    matched_keywords: list[str] = []
    if knowledge_graph is not None:
        lower_cand = cand_text.lower()
        for kw in knowledge_graph.upstream_corpus.blocked_keywords:
            kw_low = kw.lower()
            if len(kw_low) >= 6 and kw_low not in generic_click_terms and kw_low in lower_cand:
                matched_keywords.append(kw)
        for commit in knowledge_graph.upstream_corpus.blocked_commits:
            doc = f"{commit.subject} {' '.join(commit.changed_files)}"
            sim = _jaccard(cand_tokens, _tokenize(doc))
            if commit.pr_number and f"#{commit.pr_number}" in cand_text:
                sim = max(sim, 0.92)
            upstream_matches.append(
                {
                    "sha": commit.sha[:10],
                    "pr_number": commit.pr_number,
                    "subject": commit.subject,
                    "ref": commit.ref,
                    "similarity": round(sim, 4),
                }
            )
    upstream_matches.sort(key=lambda x: float(x["similarity"]), reverse=True)
    top_upstream = upstream_matches[:4]
    max_up_sim = float(top_upstream[0]["similarity"]) if top_upstream else 0.0
    if matched_keywords:
        max_up_sim = max(max_up_sim, min(0.92, 0.45 + 0.22 * len(matched_keywords)))
    upstream_blocked = max_up_sim >= 0.35 or len(matched_keywords) >= 1

    # 2. Score against existing 8 certified Drydock tasks
    portfolio_matches: list[dict[str, Any]] = []
    for t in existing_tasks:
        t_text = f"{t.get('task_slug', '')} {t.get('domain_id', '')} {t.get('mechanism_class', '')} {t.get('summary', '')}"
        sim = _jaccard(cand_tokens, _tokenize(t_text))
        portfolio_matches.append(
            {
                "task_slug": t.get("task_slug", ""),
                "domain_id": t.get("domain_id", ""),
                "mechanism_class": t.get("mechanism_class", ""),
                "similarity": round(sim, 4),
                "distance": round(1.0 - sim, 4),
            }
        )
    portfolio_matches.sort(key=lambda x: float(x["similarity"]), reverse=True)
    max_port_sim = float(portfolio_matches[0]["similarity"]) if portfolio_matches else 0.0
    portfolio_overlap_warning = max_port_sim >= 0.30

    # 3. Click 8.5.1 AST invariant advisories from real knowledge_graph.json
    advisories: list[str] = []
    extension_hooks: list[str] = []
    if norm_target in EAGER_CLICK_MODULES:
        advisories.append(
            f"{norm_target} is an EAGER startup module — all non-allowlisted imports MUST stay lazy inside functions (26-module Unix budget)."
        )
    if knowledge_graph is not None:
        if any(k in norm_target for k in ("core.py", "types.py")):
            advisories.append(
                f"Strict to_info_dict() guard: {len(knowledge_graph.strict_info_dict_classes)} Click classes assert exact dict equality in tests/test_info_dict.py; keep new keys opt-in."
            )
        for mod in knowledge_graph.modules:
            if mod.path == norm_target:
                extension_hooks = [s.qualname for s in mod.symbols if s.is_public][:8]
                break

    # 4. Behavioral Contract Synthesis (Live Gemini if key available & not blocked, else deterministic AST blueprint)
    contract: dict[str, Any] | None = None
    api_key = (gemini_api_key or "").strip() or os.environ.get("GEMINI_API_KEY", "").strip()
    if synthesize and not upstream_blocked:
        if api_key:
            try:
                prompt = (
                    "Return strict JSON with keys: slug (lowercase hyphenated click-*), "
                    "summary (2 sentences), requirements (list of 6 objects with keys id like REQ-01 and clause). "
                    f"Design a dual-blind Harbor v0.25.0 coding benchmark contract for pallets/click 8.5.1 "
                    f"targeting {norm_target} (hooks: {', '.join(extension_hooks[:5])}).\n"
                    f"Feature title: {title}\nDescription: {description}\n"
                    "Keep requirements strictly public-API behavioral with zero private helper names."
                )
                resp = httpx.post(
                    "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.5-flash-lite:generateContent",
                    params={"key": api_key},
                    json={
                        "contents": [{"parts": [{"text": prompt}]}],
                        "generationConfig": {
                            "temperature": 0.2,
                            "maxOutputTokens": 2048,
                            "responseMimeType": "application/json",
                        },
                    },
                    timeout=12.0,
                )
                if resp.status_code == 200:
                    data = resp.json()
                    raw_txt = data["candidates"][0]["content"]["parts"][0]["text"]
                    parsed = json.loads(raw_txt)
                    base_bp = _build_deterministic_contract(title, description, norm_target, extension_hooks)
                    slug = str(parsed.get("slug") or base_bp["slug"])
                    contract = {
                        "mode": "live_gemini_3_5_flash_lite",
                        "slug": slug,
                        "title": title,
                        "summary": str(parsed.get("summary") or description),
                        "requirements": parsed.get("requirements") or base_bp["requirements"],
                        "task_toml_preview": base_bp["task_toml_preview"].replace(base_bp["slug"], slug),
                    }
            except Exception:
                contract = None
        if contract is None:
            contract = _build_deterministic_contract(title, description, norm_target, extension_hooks)

    status = "BLOCKED_UPSTREAM_COLLISION" if upstream_blocked else ("WARN_PORTFOLIO_OVERLAP" if portfolio_overlap_warning else "ADMITTED_NOVEL_CANDIDATE")
    return {
        "status": status,
        "upstream_blocked": upstream_blocked,
        "max_upstream_similarity": round(max_up_sim, 4),
        "matched_upstream_keywords": sorted(set(matched_keywords))[:10],
        "top_upstream_commits": top_upstream,
        "portfolio_overlap_warning": portfolio_overlap_warning,
        "min_portfolio_distance": round(1.0 - max_port_sim, 4),
        "closest_portfolio_tasks": portfolio_matches[:4],
        "click_invariants": advisories,
        "target_extension_hooks": extension_hooks,
        "contract": contract,
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
    }


def build_task_zip_bytes(pkg_dir: Path) -> bytes:
    """Build an in-memory clean Harbor package zip for one-click download."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for fp in sorted(p for p in pkg_dir.rglob("*") if p.is_file()):
            if "__pycache__" in fp.parts or fp.suffix in {".pyc", ".pyo"}:
                continue
            arc = f"{pkg_dir.name}/{fp.relative_to(pkg_dir).as_posix()}"
            zf.writestr(arc, fp.read_bytes())
    return buf.getvalue()
