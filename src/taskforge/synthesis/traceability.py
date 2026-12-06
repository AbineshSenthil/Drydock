"""Bidirectional AST spec-to-test traceability, spec-leakage detection, and counterfactual auditing."""

from __future__ import annotations

import ast
import re

from pydantic import BaseModel, Field

from ..config import FactoryConfig
from ..llm.client import LLMGateway
from ..llm.prompts import build_counterfactual_auditor_prompts
from ..models.task_spec import BehavioralContract
from ..models.traceability import (
    CounterfactualFinding,
    RequirementMapping,
    TraceabilityReport,
)

_REQ_RE = re.compile(r"\bREQ-(\d{2})\b")
_FUNC_REQ_RE = re.compile(r"req[_-]?(\d{2})", re.IGNORECASE)

SPEC_LEAKAGE_TOKENS = (
    "test_feature_",
    "pass_to_pass.json",
    "fail_to_pass.json",
    "solution.patch",
    "solve.sh",
    "grade.py",
    "_taskforge_nodeid_collector",
    "/logs/verifier",
    "/tests/test.sh",
)


class CounterfactualAuditResponse(BaseModel):
    findings: list[CounterfactualFinding] = Field(default_factory=list)


def scan_instruction_leakage(instruction_md: str) -> list[str]:
    """Detect forbidden harness/solution/test-file tokens leaked into `instruction.md`."""
    lower = instruction_md.lower()
    return [tok for tok in SPEC_LEAKAGE_TOKENS if tok.lower() in lower]


def extract_instruction_req_anchors(instruction_md: str) -> dict[str, list[str]]:
    """Map each `REQ-XX` found in `instruction.md` to the exact lines referencing it."""
    anchors: dict[str, list[str]] = {}
    for lineno, line in enumerate(instruction_md.splitlines(), start=1):
        for match in _REQ_RE.finditer(line):
            req_id = f"REQ-{match.group(1)}"
            anchors.setdefault(req_id, []).append(f"L{lineno}: {line.strip()[:120]}")
    return anchors


def _count_assertions(fn_node: ast.FunctionDef | ast.AsyncFunctionDef) -> int:
    count = 0
    for node in ast.walk(fn_node):
        if isinstance(node, ast.Assert):
            count += 1
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Attribute) and node.func.attr in {
                "raises",
                "warns",
                "approx",
                "fail",
            }:
                count += 1
    return count


def _extract_test_req_tags(
    fn_node: ast.FunctionDef | ast.AsyncFunctionDef, source_lines: list[str]
) -> set[str]:
    tags: set[str] = set()

    # 1. Function name pattern: test_req01_...
    for match in _FUNC_REQ_RE.finditer(fn_node.name):
        tags.add(f"REQ-{match.group(1)}")

    # 2. Decorators: @pytest.mark.req("REQ-01", "REQ-02")
    for dec in fn_node.decorator_list:
        dec_src = ast.unparse(dec)
        for match in _REQ_RE.finditer(dec_src):
            tags.add(f"REQ-{match.group(1)}")

    # 3. Docstring and body comments inside the function span
    doc = ast.get_docstring(fn_node) or ""
    for match in _REQ_RE.finditer(doc):
        tags.add(f"REQ-{match.group(1)}")

    start = max(1, fn_node.lineno) - 1
    end = min(len(source_lines), fn_node.end_lineno or fn_node.lineno)
    for line in source_lines[start:end]:
        for match in _REQ_RE.finditer(line):
            tags.add(f"REQ-{match.group(1)}")

    return tags


def analyze_traceability(
    *,
    instruction_md: str,
    contract: BehavioralContract,
    feature_test_code: str,
    feature_test_filename: str,
    counterfactual_findings: list[CounterfactualFinding] | None = None,
) -> TraceabilityReport:
    """Compute exact bidirectional AST traceability between contract, instruction.md, and tests."""
    contract_req_ids = [r.req_id for r in contract.requirements]
    instruction_anchors = extract_instruction_req_anchors(instruction_md)
    leaked = scan_instruction_leakage(instruction_md)

    tree = ast.parse(feature_test_code, filename=feature_test_filename)
    source_lines = feature_test_code.splitlines()
    prefix = f"tests/{feature_test_filename}"

    req_to_tests: dict[str, list[str]] = {rid: [] for rid in contract_req_ids}
    req_to_assertions: dict[str, int] = {rid: 0 for rid in contract_req_ids}
    orphan_tests: list[str] = []
    test_nodes: list[tuple[str, ast.FunctionDef | ast.AsyncFunctionDef]] = []

    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test_"):
            test_nodes.append((f"{prefix}::{node.name}", node))
        elif isinstance(node, ast.ClassDef) and node.name.startswith("Test"):
            for child in node.body:
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) and child.name.startswith("test_"):
                    test_nodes.append((f"{prefix}::{node.name}::{child.name}", child))

    for nodeid, fn in test_nodes:
        tags = _extract_test_req_tags(fn, source_lines)
        assertions = _count_assertions(fn)
        valid_tags = [t for t in sorted(tags) if t in req_to_tests]
        if not valid_tags:
            orphan_tests.append(nodeid)
            continue
        for rid in valid_tags:
            req_to_tests[rid].append(nodeid)
            req_to_assertions[rid] += assertions

    mappings: list[RequirementMapping] = []
    covered_count = 0
    for rid in contract_req_ids:
        anchors = instruction_anchors.get(rid, [])
        tests = req_to_tests.get(rid, [])
        assertions = req_to_assertions.get(rid, 0)
        if not anchors:
            status = "UNDOCUMENTED_REQ"
        elif not tests or assertions == 0:
            status = "UNTESTED_REQ"
        else:
            status = "COVERED"
            covered_count += 1
        mappings.append(
            RequirementMapping(
                req_id=rid,
                instruction_anchors=anchors,
                test_node_ids=tests,
                assertion_count=assertions,
                status=status,  # type: ignore[arg-type]
            )
        )

    total_reqs = max(1, len(contract_req_ids))
    coverage_ratio = round(covered_count / total_reqs, 4)

    findings = list(counterfactual_findings or [])
    blocker_count = sum(1 for f in findings if f.severity == "BLOCKER")
    warning_count = sum(1 for f in findings if f.severity == "WARNING")
    orphan_penalty = min(0.25, 0.05 * len(orphan_tests))
    leak_penalty = 0.30 if leaked else 0.0
    cf_penalty = min(0.50, 0.25 * blocker_count + 0.05 * warning_count)

    sufficiency_score = round(
        max(0.0, min(1.0, coverage_ratio - orphan_penalty - leak_penalty - cf_penalty)),
        4,
    )
    passed = (
        coverage_ratio == 1.0
        and len(orphan_tests) == 0
        and len(leaked) == 0
        and blocker_count == 0
    )

    return TraceabilityReport(
        mappings=mappings,
        req_coverage_ratio=coverage_ratio,
        orphan_test_node_ids=orphan_tests,
        leaked_tokens_in_instruction=leaked,
        counterfactual_findings=findings,
        spec_sufficiency_score=sufficiency_score,
        passed=passed,
    )


def run_counterfactual_audit(
    *,
    task_slug: str,
    instruction_md: str,
    contract: BehavioralContract,
    feature_test_code: str,
    feature_test_filename: str,
    gateway: LLMGateway | None = None,
    config: FactoryConfig | None = None,
) -> TraceabilityReport:
    """Run static AST traceability plus optional LLM Counterfactual Spec-Sufficiency audit."""
    findings: list[CounterfactualFinding] = []
    if gateway is not None and config is not None:
        system, user = build_counterfactual_auditor_prompts(
            instruction_md=instruction_md,
            contract=contract,
            feature_test_code=feature_test_code,
        )
        resp = gateway.complete_structured(
            schema=CounterfactualAuditResponse,
            system=system,
            user=user,
            stage="counterfactual_audit",
            task_slug=task_slug,
            model=config.llm.auditor_model,
        )
        findings = resp.findings

    return analyze_traceability(
        instruction_md=instruction_md,
        contract=contract,
        feature_test_code=feature_test_code,
        feature_test_filename=feature_test_filename,
        counterfactual_findings=findings,
    )
