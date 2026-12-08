"""Dual-blind acceptance test synthesizer (architecturally blind to solution.patch)."""

from __future__ import annotations

from ..config import FactoryConfig
from ..llm.client import LLMGateway
from ..llm.prompts import build_blind_test_prompts, build_mutation_strengthen_prompts
from ..llm.structured import extract_python_code_block
from ..models.task_spec import TaskSpec
from ..models.validation import MutantResult


def _clean_generated_python(code: str) -> str:
    """Strip trailing whitespace and enforce single LF newline so ruff W291-W293 never false-blocks."""
    lines = [line.rstrip(" \t") for line in code.replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    return "\n".join(lines).rstrip("\n") + "\n"


def synthesize_blind_tests(
    *,
    task_spec: TaskSpec,
    instruction_md: str,
    feature_test_filename: str,
    gateway: LLMGateway,
    config: FactoryConfig,
    repair_feedback: str | None = None,
) -> str:
    """Generate acceptance tests strictly from specification + contract (NEVER reads solution.patch)."""
    system, user = build_blind_test_prompts(
        task_spec=task_spec,
        instruction_md=instruction_md,
        feature_test_filename=feature_test_filename,
        repair_feedback=repair_feedback,
    )
    resp = gateway.complete(
        system=system,
        user=user,
        stage="blind_test_synth" if not repair_feedback else "blind_test_repair",
        task_slug=task_spec.slug,
        model=config.llm.repair_model if repair_feedback else config.llm.test_model,
        use_cache=(repair_feedback is None),
    )
    return _clean_generated_python(extract_python_code_block(resp.text))


def strengthen_tests_for_mutants(
    *,
    task_spec: TaskSpec,
    instruction_md: str,
    feature_test_code: str,
    survived_mutants: list[MutantResult],
    gateway: LLMGateway,
    config: FactoryConfig,
    round_index: int = 1,
    repair_feedback: str | None = None,
) -> str:
    """Mutation-guided test hardening round targeting survived behavioral mutants."""
    system, user = build_mutation_strengthen_prompts(
        instruction_md=instruction_md,
        contract=task_spec.contract,
        feature_test_code=feature_test_code,
        survived_mutants=survived_mutants,
        repair_feedback=repair_feedback,
    )
    resp = gateway.complete(
        system=system,
        user=user,
        stage=f"mutation_strengthen_r{round_index}",
        task_slug=task_spec.slug,
        model=config.llm.test_model,
        use_cache=(repair_feedback is None),
    )
    return _clean_generated_python(extract_python_code_block(resp.text))
