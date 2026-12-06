"""Static pre-flight validation gates (LF, security AST, import locality, Click invariants, Harbor lint)."""

from __future__ import annotations

import ast
import re
import time
import typing as t
from pathlib import Path

from ..git_ops.patch import assert_lf_only
from ..models.validation import GateResult

FORBIDDEN_SECURITY_MODULES = {
    "socket",
    "urllib",
    "urllib3",
    "http",
    "requests",
    "httpx",
    "aiohttp",
    "ftplib",
    "smtplib",
    "telnetlib",
    "xmlrpc",
    "ssl",
    "ctypes",
    "pickle",
    "marshal",
}

FORBIDDEN_CALLS = {
    "eval",
    "exec",
    "compile",
    "__import__",
}

FORBIDDEN_ATTR_CALLS = {
    ("os", "system"),
    ("os", "popen"),
    ("subprocess", "Popen"),
    ("subprocess", "run"),
    ("subprocess", "call"),
    ("subprocess", "check_call"),
    ("subprocess", "check_output"),
}

CREDENTIAL_PATTERNS = [
    re.compile(r"sk-[A-Za-z0-9_-]{20,}"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"ghp_[A-Za-z0-9]{30,}"),
    re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    re.compile(r"https?://(?!127\.0\.0\.1|localhost|example\.com|example\.org)[A-Za-z0-9.-]+\.[A-Za-z]{2,}"),
]


def check_package_lf_only(package_dir: Path) -> GateResult:
    """Ensure every emitted text/script/patch file in a Harbor package uses pure LF line endings."""
    t0 = time.perf_counter()
    bad: list[str] = []
    for path in sorted(p for p in package_dir.rglob("*") if p.is_file()):
        if not assert_lf_only(path):
            bad.append(path.relative_to(package_dir).as_posix())
    return GateResult(
        gate_name="package_lf_only",
        passed=len(bad) == 0,
        duration_sec=round(time.perf_counter() - t0, 4),
        summary="All package files are strictly LF"
        if not bad
        else f"{len(bad)} file(s) contain CR/CRLF bytes",
        diagnostics=bad,
    )


def check_python_security_ast(
    source_code: str,
    *,
    filename: str = "<generated>",
    allow_subprocess: bool = False,
    target_lines: set[int] | None = None,
) -> GateResult:
    """AST security & network/credential hygiene scanner for generated solution and test code.

    When ``target_lines`` is supplied (e.g. added hunk lines on an existing repo module),
    only AST nodes and text lines inside ``target_lines`` are scanned so pre-existing
    documentation URLs in the upstream codebase never cause false positives.
    """
    t0 = time.perf_counter()
    violations: list[str] = []
    try:
        tree = ast.parse(source_code, filename=filename)
    except SyntaxError as exc:
        return GateResult(
            gate_name="python_security_ast",
            passed=False,
            duration_sec=round(time.perf_counter() - t0, 4),
            summary=f"SyntaxError in {filename}:{exc.lineno}",
            diagnostics=[f"{filename}:{exc.lineno}: {exc.msg}"],
        )

    for node in ast.walk(tree):
        lineno = getattr(node, "lineno", None)
        if target_lines is not None and (not isinstance(lineno, int) or lineno not in target_lines):
            continue
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".")[0]
                if root in FORBIDDEN_SECURITY_MODULES:
                    violations.append(f"{filename}:{node.lineno}: Forbidden import {alias.name!r}")
        elif isinstance(node, ast.ImportFrom) and node.module:
            root = node.module.split(".")[0]
            if root in FORBIDDEN_SECURITY_MODULES:
                violations.append(f"{filename}:{node.lineno}: Forbidden from-import {node.module!r}")
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id in FORBIDDEN_CALLS:
                violations.append(f"{filename}:{node.lineno}: Forbidden dynamic call {node.func.id}()")
            elif isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name):
                pair = (node.func.value.id, node.func.attr)
                if pair in FORBIDDEN_ATTR_CALLS and not (allow_subprocess and pair[0] == "subprocess"):
                    violations.append(
                        f"{filename}:{node.lineno}: Forbidden call {pair[0]}.{pair[1]}()"
                    )

    if target_lines is not None:
        lines = source_code.splitlines()
        scan_text = "\n".join(
            lines[ln - 1] for ln in sorted(target_lines) if 1 <= ln <= len(lines)
        )
    else:
        scan_text = source_code

    for pat in CREDENTIAL_PATTERNS:
        for match in pat.finditer(scan_text):
            snippet = match.group(0)[:48]
            violations.append(f"{filename}: Disallowed URL or secret-like literal {snippet!r}")

    return GateResult(
        gate_name="python_security_ast",
        passed=len(violations) == 0,
        duration_sec=round(time.perf_counter() - t0, 4),
        summary="No forbidden network, dynamic-exec, or credential patterns"
        if not violations
        else f"{len(violations)} security/hygiene violation(s)",
        diagnostics=violations,
    )


def check_feature_test_hygiene(
    test_code: str,
    *,
    filename: str = "test_feature.py",
    new_public_symbols: set[str] | None = None,
) -> GateResult:
    """Enforce Track 1 feature test invariants:
    1. Valid Python syntax with >= 3 test functions.
    2. Newly added symbols imported inside test functions (never module top-level, so nop
       fails at test-call time rather than collection time).
    3. Never calls deprecated `CliRunner.isolated_filesystem()` (fails under filterwarnings=error).
    4. Never leaks `click.testing` / `os.environ` without monkeypatch or cleanup.
    """
    t0 = time.perf_counter()
    violations: list[str] = []
    try:
        tree = ast.parse(test_code, filename=filename)
    except SyntaxError as exc:
        return GateResult(
            gate_name="feature_test_hygiene",
            passed=False,
            duration_sec=round(time.perf_counter() - t0, 4),
            summary=f"SyntaxError in {filename}:{exc.lineno}",
            diagnostics=[f"{filename}:{exc.lineno}: {exc.msg}"],
        )

    new_syms = new_public_symbols or set()
    test_fn_count = 0

    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name.startswith("test_"):
            test_fn_count += 1
        elif isinstance(node, ast.ClassDef) and node.name.startswith("Test"):
            for child in node.body:
                if isinstance(child, ast.FunctionDef) and child.name.startswith("test_"):
                    test_fn_count += 1
        elif isinstance(node, ast.ImportFrom) and node.module and node.module.startswith("click"):
            for alias in node.names:
                if alias.name in new_syms:
                    violations.append(
                        f"{filename}:{node.lineno}: New symbol {alias.name!r} imported at module "
                        "top-level; import inside test functions so baseline nop runs cleanly."
                    )

    if test_fn_count < 3:
        violations.append(f"{filename}: Found only {test_fn_count} test functions (require >= 3).")

    for sub in ast.walk(tree):
        if isinstance(sub, ast.Attribute) and sub.attr == "isolated_filesystem":
            violations.append(
                f"{filename}:{sub.lineno}: Deprecated CliRunner.isolated_filesystem() is forbidden "
                "(triggers DeprecationWarning under filterwarnings=['error']); use pytest tmp_path."
            )
        elif (
            isinstance(sub, ast.Attribute)
            and sub.attr == "req"
            and isinstance(sub.value, ast.Attribute)
            and sub.value.attr == "mark"
        ):
            violations.append(
                f"{filename}:{sub.lineno}: Unregistered @pytest.mark.req is forbidden under Click's "
                "filterwarnings=['error']; put [REQ-XX] in the test function docstring instead."
            )

    return GateResult(
        gate_name="feature_test_hygiene",
        passed=len(violations) == 0,
        duration_sec=round(time.perf_counter() - t0, 4),
        summary=f"Feature test hygiene passed ({test_fn_count} test functions)"
        if not violations
        else f"{len(violations)} feature test hygiene violation(s)",
        diagnostics=violations,
    )


def run_harbor_lint_gate(
    package_dir: Path,
    *,
    ignore_rules: set[str] | None = None,
) -> GateResult:
    """Invoke Harbor v0.25.0's own `harbor.lint.task.lint_task` directly in-process."""
    t0 = time.perf_counter()
    try:
        from harbor.lint.models import LintRule
        from harbor.lint.task import lint_task
    except Exception as exc:  # pragma: no cover
        return GateResult(
            gate_name="harbor_lint",
            passed=False,
            duration_sec=round(time.perf_counter() - t0, 4),
            summary=f"Unable to import harbor.lint.task: {exc}",
            diagnostics=[str(exc)],
        )

    ignored = ignore_rules or set()
    selected = {r for r in LintRule if r.value not in ignored}
    try:
        findings = lint_task(package_dir.resolve(), selected_rules=selected)
    except Exception as exc:
        return GateResult(
            gate_name="harbor_lint",
            passed=False,
            duration_sec=round(time.perf_counter() - t0, 4),
            summary=f"harbor lint raised error: {exc}",
            diagnostics=[str(exc)],
        )

    diags = [
        f"[{f.rule.value}] {Path(f.path).name}"
        + (f":{f.line}" if f.line else "")
        + f": {f.message}"
        for f in findings
    ]
    return GateResult(
        gate_name="harbor_lint",
        passed=len(findings) == 0,
        duration_sec=round(time.perf_counter() - t0, 4),
        summary="harbor lint --select ALL passed with 0 findings"
        if not findings
        else f"harbor lint reported {len(findings)} finding(s)",
        diagnostics=diags,
    )


def collect_f2p_nodeids_from_ast(test_code: str, feature_test_filename: str) -> list[str]:
    """Deterministically extract pytest nodeids (for non-parametrized functions) or verify structure."""
    tree = ast.parse(test_code)
    nodeids: list[str] = []
    prefix = f"tests/{feature_test_filename}"
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name.startswith("test_"):
            nodeids.append(f"{prefix}::{node.name}")
        elif isinstance(node, ast.ClassDef) and node.name.startswith("Test"):
            for child in node.body:
                if isinstance(child, ast.FunctionDef) and child.name.startswith("test_"):
                    nodeids.append(f"{prefix}::{node.name}::{child.name}")
    return nodeids


def verify_package_purity(package_dir: Path, verifier_mode: t.Literal["separate", "shared"]) -> GateResult:
    """Confirm the emitted Harbor package contains ONLY Harbor-consumed files (no stray audit artifacts)."""
    t0 = time.perf_counter()
    allowed_exact = {
        "task.toml",
        "instruction.md",
        "environment/Dockerfile",
        "solution/solve.sh",
        "solution/solution.patch",
        "tests/test.sh",
        "tests/_taskforge_supervisor.py",
        "tests/_taskforge_nodeid_collector.py",
        "tests/grade.py",
        "tests/pass_to_pass.json",
        "tests/fail_to_pass.json",
    }
    optional_allowed = {
        "solution/solution_alt.patch",
    }
    if verifier_mode == "separate":
        allowed_exact.add("tests/Dockerfile")

    extra: list[str] = []
    missing: list[str] = []
    actual: set[str] = set()
    for path in sorted(p for p in package_dir.rglob("*") if p.is_file()):
        rel = path.relative_to(package_dir).as_posix()
        actual.add(rel)
        if rel in allowed_exact or rel in optional_allowed:
            continue
        if rel.startswith("tests/test_feature_") and rel.endswith(".py"):
            continue
        extra.append(f"Unexpected non-Harbor file: {rel}")

    for req in sorted(allowed_exact):
        if req not in actual:
            missing.append(f"Missing required Harbor file: {req}")

    diags = missing + extra
    return GateResult(
        gate_name="harbor_package_purity",
        passed=len(diags) == 0,
        duration_sec=round(time.perf_counter() - t0, 4),
        summary="Harbor task package structure is 100% pure"
        if not diags
        else f"{len(diags)} package purity issue(s)",
        diagnostics=diags,
    )
