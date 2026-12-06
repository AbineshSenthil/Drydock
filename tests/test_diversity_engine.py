"""Phase 3 tests: 6-axis orthogonal diversity scorer, TF-IDF cosine, and upstream anti-collision."""

from __future__ import annotations

from taskforge.config import DiversitySettings
from taskforge.models.knowledge import UpstreamCommitRecord, UpstreamDeltaCorpus
from taskforge.models.task_spec import BehavioralContract, RequirementClause, TaskSpec
from taskforge.planning.diversity import (
    compute_portfolio_distance_matrices,
    score_candidate_orthogonality,
)


def _make_spec(
    slug: str,
    domain_id: str,
    mechanism: str,
    surfaces: list[str],
    symbols: list[str],
    title: str,
    summary: str,
) -> TaskSpec:
    return TaskSpec(
        task_id=f"id-{slug}",
        slug=slug,
        domain_id=domain_id,
        mechanism_class=mechanism,  # type: ignore[arg-type]
        cli_surfaces=surfaces,
        target_files=[s.split("::")[0] for s in symbols],
        target_symbols=symbols,
        contract=BehavioralContract(
            feature_title=title,
            summary=summary,
            public_api_changes=[title],
            requirements=[
                RequirementClause(
                    req_id=f"REQ-0{i}",
                    category="happy_path",
                    statement=f"{summary} clause {i}",
                    cli_or_python_surface=surfaces[0],
                )
                for i in range(1, 5)
            ],
        ),
    )


def test_orthogonal_tasks_pass_all_six_axes() -> None:
    corpus = UpstreamDeltaCorpus(
        base_commit="cf19179e8e2fd54c601378cec9e0d21bb12b6fb1",
        blocked_commits=[
            UpstreamCommitRecord(
                sha="a" * 40,
                ref="origin/main",
                date="2026-09-01",
                subject="Add context_settings parameter to CliRunner.invoke (#3896)",
                pr_number="3896",
                changed_files=["src/click/testing.py"],
            )
        ],
        corpus_documents=["Add context_settings parameter to CliRunner.invoke src/click/testing.py"],
    )
    settings = DiversitySettings()

    t1 = _make_spec(
        slug="click-duration-param-type",
        domain_id="D4",
        mechanism="TYPE_CONVERSION",
        surfaces=["ParamType", "Option"],
        symbols=["src/click/types.py::Duration"],
        title="Duration ParamType",
        summary="Convert compound duration strings like 1h30m into datetime.timedelta.",
    )
    t2 = _make_spec(
        slug="click-group-command-aliases",
        domain_id="D3",
        mechanism="DISPATCH_ROUTING",
        surfaces=["Group", "HelpFormatter", "ShellComplete"],
        symbols=["src/click/core.py::Group.add_command", "src/click/core.py::Group.get_command"],
        title="Declarative Subcommand Aliases",
        summary="Register subcommand aliases on Group with help display and completion dispatch.",
    )

    s1 = score_candidate_orthogonality(candidate=t1, accepted=[], upstream_corpus=corpus, settings=settings)
    assert s1.passed is True
    assert s1.composite_score >= 0.85

    s2 = score_candidate_orthogonality(candidate=t2, accepted=[t1], upstream_corpus=corpus, settings=settings)
    assert s2.passed is True
    assert s2.domain_distance == 1.0
    assert s2.symbol_jaccard_distance == 1.0
    assert s2.mechanism_distance == 1.0

    sym_m, sem_m = compute_portfolio_distance_matrices([t1, t2])
    assert sym_m[t1.slug][t2.slug] == 1.0
    assert sem_m[t1.slug][t2.slug] > 0.65


def test_duplicate_domain_and_upstream_pr_collision_rejected() -> None:
    corpus = UpstreamDeltaCorpus(
        base_commit="cf19179e8e2fd54c601378cec9e0d21bb12b6fb1",
        blocked_commits=[
            UpstreamCommitRecord(
                sha="b" * 40,
                ref="origin/main",
                date="2026-09-02",
                subject="Add context_settings parameter to CliRunner.invoke (#3896)",
                pr_number="3896",
                changed_files=["src/click/testing.py"],
            )
        ],
        corpus_documents=["Add context_settings parameter to CliRunner.invoke src/click/testing.py"],
    )
    settings = DiversitySettings()

    colliding = _make_spec(
        slug="click-clirunner-context-settings",
        domain_id="D8",
        mechanism="TEST_HARNESS_SIMULATION",
        surfaces=["CliRunner", "Context"],
        symbols=["src/click/testing.py::CliRunner.invoke"],
        title="CliRunner context_settings",
        summary="Pass context_settings directly into CliRunner.invoke calls.",
    )
    score = score_candidate_orthogonality(
        candidate=colliding,
        accepted=[],
        upstream_corpus=corpus,
        settings=settings,
    )
    assert score.passed is False
    assert score.upstream_novelty_distance == 0.0
    assert any("upstream commit" in r.lower() for r in score.rejection_reasons)
