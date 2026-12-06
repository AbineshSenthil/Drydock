"""Rejection-sampling orthogonal portfolio planner."""

from __future__ import annotations

from dataclasses import dataclass, field

from ..config import FactoryConfig
from ..llm.client import LLMGateway
from ..llm.prompts import build_ideator_prompts
from ..models.knowledge import DomainSpec, RepoKnowledgeGraph
from ..models.task_spec import OrthogonalityScore, TaskSpec
from .diversity import score_candidate_orthogonality


@dataclass
class PlannedPortfolio:
    specs: list[TaskSpec] = field(default_factory=list)
    rejection_log: list[dict[str, object]] = field(default_factory=list)


class OrthogonalPlanner:
    """Plans a strictly diverse task portfolio across distinct domains with rejection sampling."""

    def __init__(
        self,
        *,
        gateway: LLMGateway,
        config: FactoryConfig,
        knowledge_graph: RepoKnowledgeGraph,
    ) -> None:
        self.gateway = gateway
        self.config = config
        self.knowledge_graph = knowledge_graph

    def _select_domains(self, count: int) -> list[DomainSpec]:
        by_id = {d.domain_id: d for d in self.knowledge_graph.domains}
        selected: list[DomainSpec] = []
        for did in self.config.selected_domains:
            if did in by_id:
                selected.append(by_id[did])
        for d in self.knowledge_graph.domains:
            if d not in selected:
                selected.append(d)
        return selected[:count]

    def plan_portfolio(
        self,
        *,
        count: int | None = None,
        existing_specs: list[TaskSpec] | None = None,
    ) -> PlannedPortfolio:
        target_count = count or self.config.task_count
        domains = self._select_domains(target_count)
        accepted: list[TaskSpec] = list(existing_specs or [])
        rejections: list[dict[str, object]] = []

        for domain in domains:
            if any(s.domain_id == domain.domain_id for s in accepted):
                continue

            feedback: list[str] = []
            best_candidate: TaskSpec | None = None
            best_score: OrthogonalityScore | None = None

            for attempt in range(1, self.config.diversity.max_rejection_retries + 2):
                system, user = build_ideator_prompts(
                    domain=domain,
                    knowledge_graph=self.knowledge_graph,
                    existing_specs=accepted,
                    rejection_feedback=feedback or None,
                )
                candidate = self.gateway.complete_structured(
                    schema=TaskSpec,
                    system=system,
                    user=user,
                    stage=f"ideate_{domain.domain_id}_try{attempt}",
                    task_slug=f"plan-{domain.domain_id.lower()}",
                    model=self.config.llm.spec_model,
                )
                # Ensure domain consistency
                if candidate.domain_id != domain.domain_id:
                    candidate = candidate.model_copy(update={"domain_id": domain.domain_id})

                score = score_candidate_orthogonality(
                    candidate=candidate,
                    accepted=accepted,
                    upstream_corpus=self.knowledge_graph.upstream_corpus,
                    settings=self.config.diversity,
                    evaluation_phase="pre_synthesis",
                )
                candidate = candidate.model_copy(update={"orthogonality": score})

                if best_score is None or score.composite_score > best_score.composite_score:
                    best_candidate = candidate
                    best_score = score

                if score.passed:
                    accepted.append(candidate)
                    break

                rejections.append(
                    {
                        "domain_id": domain.domain_id,
                        "attempt": attempt,
                        "candidate_slug": candidate.slug,
                        "composite_score": score.composite_score,
                        "reasons": score.rejection_reasons,
                    }
                )
                feedback = list(score.rejection_reasons)
            else:
                if best_candidate is not None:
                    raise RuntimeError(
                        f"Failed to plan orthogonal task for domain {domain.domain_id} after "
                        f"{self.config.diversity.max_rejection_retries + 1} attempts; "
                        f"last reasons: {feedback}"
                    )

        return PlannedPortfolio(specs=accepted, rejection_log=rejections)
