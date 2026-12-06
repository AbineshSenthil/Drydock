"""Contract-to-instruction.md generator and deterministic spec renderer."""

from __future__ import annotations

import math
import re
from collections import Counter
from pathlib import Path
from typing import Any

from ..config import FactoryConfig
from ..llm.client import LLMGateway
from ..llm.prompts import ISSUE_REGISTERS, build_instruction_prompts
from ..models.knowledge import RepoKnowledgeGraph
from ..models.task_spec import TaskSpec
from ..models.traceability import CounterfactualFinding


def compute_prompt_diversity_telemetry(instruction_paths: list[Path]) -> dict[str, Any]:
    """Compute SWE-smith-style lexical entropy & structural diversity metrics across instruction.md files."""
    token_re = re.compile(r"[a-zA-Z_][a-zA-Z0-9_-]{2,}")
    heading_re = re.compile(r"^#{1,3}\s+(.+)$", re.MULTILINE)

    per_task: list[dict[str, Any]] = []
    all_headings: list[set[str]] = []
    token_sets: list[set[str]] = []

    for p in sorted(instruction_paths):
        text = p.read_text(encoding="utf-8")
        tokens = [tok.lower() for tok in token_re.findall(text)]
        counts = Counter(tokens)
        total = max(1, len(tokens))
        entropy = -sum((c / total) * math.log2(c / total) for c in counts.values())
        headings = {h.strip().lower() for h in heading_re.findall(text)}
        all_headings.append(headings)
        token_sets.append(set(tokens))
        per_task.append(
            {
                "task_slug": p.parent.name,
                "word_count": len(tokens),
                "unique_vocab": len(counts),
                "shannon_entropy_bits": round(entropy, 4),
                "heading_count": len(headings),
            }
        )

    pairwise_struct_dist: list[float] = []
    pairwise_lex_dist: list[float] = []
    for i in range(len(per_task)):
        for j in range(i + 1, len(per_task)):
            hu = all_headings[i] | all_headings[j]
            pairwise_struct_dist.append(1.0 - (len(all_headings[i] & all_headings[j]) / len(hu)) if hu else 0.0)
            tu = token_sets[i] | token_sets[j]
            pairwise_lex_dist.append(1.0 - (len(token_sets[i] & token_sets[j]) / len(tu)) if tu else 0.0)

    mean_ent = round(sum(t["shannon_entropy_bits"] for t in per_task) / len(per_task), 4) if per_task else 0.0
    mean_sdist = round(sum(pairwise_struct_dist) / len(pairwise_struct_dist), 4) if pairwise_struct_dist else 0.0
    mean_ldist = round(sum(pairwise_lex_dist) / len(pairwise_lex_dist), 4) if pairwise_lex_dist else 0.0
    return {
        "supported_issue_registers": sorted(ISSUE_REGISTERS.keys()),
        "task_count": len(per_task),
        "mean_shannon_entropy_bits": mean_ent,
        "mean_pairwise_structural_distance": mean_sdist,
        "mean_pairwise_lexical_distance": mean_ldist,
        "tasks": per_task,
    }


def render_instruction_from_contract(task_spec: TaskSpec, repo_name: str, base_tag: str) -> str:
    """Deterministically render a crisp, unambiguous instruction.md from a BehavioralContract."""
    c = task_spec.contract
    lines: list[str] = [
        f"# {c.feature_title}",
        "",
        f"Target repository: `{repo_name}` (`{base_tag}`).",
        "",
        "## Overview",
        "",
        c.summary.strip(),
        "",
    ]
    if c.public_api_changes:
        lines.extend(["## Public API Changes", ""])
        for api in c.public_api_changes:
            lines.append(f"- `{api}`")
        lines.append("")

    lines.extend(["## Functional Requirements", ""])
    for req in c.requirements:
        extras: list[str] = []
        if req.expected_exception:
            extras.append(f"exception: `{req.expected_exception}`")
        if req.expected_exit_code is not None:
            extras.append(f"exit code: `{req.expected_exit_code}`")
        if req.interacts_with:
            extras.append("interacts with: " + ", ".join(f"`{x}`" for x in req.interacts_with))
        extra_str = f" ({'; '.join(extras)})" if extras else ""
        lines.append(
            f"- **{req.req_id}** [{req.category}] (`{req.cli_or_python_surface}`): "
            f"{req.statement}{extra_str}"
        )
    lines.append("")

    if c.non_goals:
        lines.extend(["## Non-Goals", ""])
        for ng in c.non_goals:
            lines.append(f"- {ng}")
        lines.append("")

    if c.invariants_preserved:
        lines.extend(["## Repository Invariants to Preserve", ""])
        for inv in c.invariants_preserved:
            lines.append(f"- {inv}")
        lines.append("")

    return "\n".join(lines).strip() + "\n"


def generate_instruction_md(
    *,
    task_spec: TaskSpec,
    knowledge_graph: RepoKnowledgeGraph,
    gateway: LLMGateway,
    config: FactoryConfig,
) -> str:
    """Generate `instruction.md` using the LLM gateway, ensuring every REQ-XX anchor is present."""
    system, user = build_instruction_prompts(
        task_spec=task_spec,
        knowledge_graph=knowledge_graph,
    )
    resp = gateway.complete(
        system=system,
        user=user,
        stage="instruction_md",
        task_slug=task_spec.slug,
        model=config.llm.spec_model,
    )
    text = resp.text.strip()
    if text.startswith("```"):
        # Strip accidental outer markdown fence
        lines = text.splitlines()
        if len(lines) >= 2 and lines[-1].strip() == "```":
            text = "\n".join(lines[1:-1]).strip()

    # Guarantee all REQ-XX anchors exist; fallback to structured supplement if any were omitted
    missing = [r for r in task_spec.contract.requirements if r.req_id not in text]
    if missing:
        supp = ["\n## Explicit Requirement Anchors\n"]
        for req in missing:
            supp.append(f"- **{req.req_id}** (`{req.cli_or_python_surface}`): {req.statement}")
        text = text.rstrip() + "\n" + "\n".join(supp)

    return text.replace("\r\n", "\n").strip() + "\n"


def apply_counterfactual_clarifications(
    instruction_md: str, findings: list[CounterfactualFinding]
) -> str:
    """Append explicit spec clarifications for BLOCKER counterfactual findings without leaking tests."""
    blockers = [f for f in findings if f.severity == "BLOCKER"]
    if not blockers:
        return instruction_md
    lines = [instruction_md.rstrip(), "", "## Specification Clarifications", ""]
    for idx, finding in enumerate(blockers, start=1):
        lines.append(f"{idx}. {finding.recommended_spec_clarification.strip()}")
    return "\n".join(lines).strip() + "\n"
