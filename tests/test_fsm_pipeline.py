"""Phase 4 end-to-end FSM test: runs all 12 states on real local pallets/click @ 8.5.1."""

from __future__ import annotations

import json
from pathlib import Path

from taskforge.config import FactoryConfig, LLMSettings, ValidationSettings
from taskforge.llm.client import LLMGateway
from taskforge.models.package import HarborRuntimeLock
from taskforge.models.state import TaskLifecycleState
from taskforge.models.task_spec import BehavioralContract, RequirementClause, TaskSpec
from taskforge.orchestrator.engine import TaskForgeEngine
from taskforge.orchestrator.state_store import StateStore
from taskforge.synthesis.contract_builder import render_instruction_from_contract
from taskforge.synthesis.solution_builder import FileSearchReplace, SolutionEditPlan

GOLDEN_SPEC = TaskSpec(
    task_id="golden-d4-duration",
    slug="click-duration-param-type",
    domain_id="D4",
    mechanism_class="TYPE_CONVERSION",
    cli_surfaces=["ParamType", "Option", "Argument"],
    target_files=["src/click/types.py", "src/click/__init__.py"],
    target_symbols=["src/click/types.py::Duration"],
    difficulty="hard",
    contract=BehavioralContract(
        feature_title="Duration ParamType",
        summary=(
            "Add a `Duration` ParamType to Click that parses human-friendly duration strings "
            "(such as `500ms`, `30s`, `2m`, `1h30m`, `1d`) into `datetime.timedelta` objects."
        ),
        public_api_changes=["click.Duration", "click.types.Duration"],
        requirements=[
            RequirementClause(
                req_id="REQ-01",
                category="api_signature",
                statement="Export `Duration(allow_zero=False)` on `click` and `click.types` with `name = 'duration'`.",
                cli_or_python_surface="click.Duration",
            ),
            RequirementClause(
                req_id="REQ-02",
                category="happy_path",
                statement="Convert compound positive duration strings using `ms`, `s`, `m`, `h`, `d` into `datetime.timedelta`.",
                cli_or_python_surface="click.Duration.convert",
            ),
            RequirementClause(
                req_id="REQ-03",
                category="edge_case",
                statement="Pass existing `datetime.timedelta` instances through unchanged and reject zero unless `allow_zero=True`.",
                cli_or_python_surface="click.Duration.convert",
            ),
            RequirementClause(
                req_id="REQ-04",
                category="error_handling",
                statement="Reject empty, negative, or malformed duration strings with `click.BadParameter` (exit code 2).",
                cli_or_python_surface="click.Duration.convert",
                expected_exception="click.BadParameter",
                expected_exit_code=2,
            ),
        ],
        non_goals=["Do not modify DateTime or existing to_info_dict schemas."],
        invariants_preserved=["Obey Click 26-module Unix eager import allowlist (lazy datetime import)."],
    ),
)

DURATION_CLASS_CODE = '''

class Duration(ParamType):
    """Convert human-friendly duration strings (e.g. ``1h30m``, ``500ms``) to ``timedelta``."""

    name = "duration"

    def __init__(self, allow_zero: bool = False) -> None:
        self.allow_zero = allow_zero

    def convert(
        self,
        value: t.Any,
        param: Parameter | None,
        ctx: Context | None,
    ) -> t.Any:
        from datetime import timedelta
        import re

        if isinstance(value, timedelta):
            if value < timedelta(0) or (value == timedelta(0) and not self.allow_zero):
                self.fail("Duration must be greater than zero.", param, ctx)
            return value

        if not isinstance(value, str):
            self.fail(f"{value!r} is not a valid duration.", param, ctx)

        raw = value.strip()
        if not raw:
            self.fail("Duration cannot be empty.", param, ctx)

        token_re = re.compile(r"(\\d+)(ms|s|m|h|d)")
        pos = 0
        total_ms = 0
        unit_ms = {
            "ms": 1,
            "s": 1000,
            "m": 60_000,
            "h": 3_600_000,
            "d": 86_400_000,
        }
        for match in token_re.finditer(raw):
            if match.start() != pos:
                self.fail(f"{value!r} is not a valid duration.", param, ctx)
            amount = int(match.group(1))
            unit = match.group(2)
            total_ms += amount * unit_ms[unit]
            pos = match.end()

        if pos != len(raw):
            self.fail(f"{value!r} is not a valid duration.", param, ctx)
        if total_ms == 0 and not self.allow_zero:
            self.fail("Duration must be greater than zero.", param, ctx)

        return timedelta(milliseconds=total_ms)
'''

GOLDEN_FEATURE_TESTS = '''from datetime import timedelta
import click
import pytest
from click.testing import CliRunner


def test_req01_export_and_name() -> None:
    """[REQ-01] Duration is exported on click and click.types with name='duration'."""
    from click import Duration
    from click.types import Duration as TypesDuration

    assert Duration is TypesDuration
    d = Duration()
    assert d.name == "duration"
    assert d.allow_zero is False
    assert Duration(allow_zero=True).allow_zero is True


def test_req02_compound_units_and_cli() -> None:
    """[REQ-02] Compound ms/s/m/h/d strings convert accurately to timedelta."""
    from click import Duration

    d = Duration()
    assert d.convert("500ms", None, None) == timedelta(milliseconds=500)
    assert d.convert("30s", None, None) == timedelta(seconds=30)
    assert d.convert("2m", None, None) == timedelta(minutes=2)
    assert d.convert("1h30m", None, None) == timedelta(hours=1, minutes=30)
    assert d.convert("1d2h500ms", None, None) == timedelta(days=1, hours=2, milliseconds=500)

    @click.command()
    @click.option("--timeout", type=Duration())
    def cli(timeout: timedelta) -> None:
        click.echo(str(int(timeout.total_seconds())))

    res = CliRunner().invoke(cli, ["--timeout", "1m30s"])
    assert res.exit_code == 0
    assert res.output.strip() == "90"


def test_req03_timedelta_passthrough_and_allow_zero() -> None:
    """[REQ-03] Existing timedelta passes through and allow_zero controls zero durations."""
    from click import Duration

    td = timedelta(seconds=15)
    assert Duration().convert(td, None, None) is td

    with pytest.raises(click.BadParameter):
        Duration().convert("0s", None, None)
    with pytest.raises(click.BadParameter):
        Duration().convert(timedelta(0), None, None)
    with pytest.raises(click.BadParameter):
        Duration(allow_zero=True).convert(timedelta(seconds=-1), None, None)

    assert Duration(allow_zero=True).convert("0s", None, None) == timedelta(0)
    assert Duration(allow_zero=True).convert(timedelta(0), None, None) == timedelta(0)


def test_req04_invalid_inputs_raise_bad_parameter() -> None:
    """[REQ-04] Empty, non-string, trailing garbage, and negative inputs fail with exit code 2."""
    from click import Duration

    d = Duration()
    for bad in ("", "   ", "-5s", "10x", "1h_30m", "abc10s", "10sabc", 12345):
        with pytest.raises(click.BadParameter):
            d.convert(bad, None, None)

    @click.command()
    @click.option("--timeout", type=Duration())
    def cli(timeout: timedelta) -> None:
        click.echo(str(timeout))

    res = CliRunner().invoke(cli, ["--timeout", "bad"])
    assert res.exit_code == 2
'''


def test_end_to_end_fsm_certifies_golden_click_task(
    click_repo_path: Path, click_base_commit: str, tmp_path: Path
) -> None:
    def _mock_responder(stage: str, system: str, user: str) -> str:
        if stage == "instruction_md":
            return render_instruction_from_contract(GOLDEN_SPEC, "pallets/click", "8.5.1")
        if stage.startswith("solution_"):
            plan = SolutionEditPlan(
                rationale="Add Duration ParamType to src/click/types.py and export in src/click/__init__.py",
                edits=[
                    FileSearchReplace(
                        file_path="src/click/types.py",
                        search="UNPROCESSED: t.Final[UnprocessedParamType] = UnprocessedParamType()",
                        replace=(
                            "UNPROCESSED: t.Final[UnprocessedParamType] = UnprocessedParamType()"
                            + DURATION_CLASS_CODE
                        ),
                    ),
                    FileSearchReplace(
                        file_path="src/click/__init__.py",
                        search="from .types import DateTime as DateTime",
                        replace=(
                            "from .types import DateTime as DateTime\n"
                            "from .types import Duration as Duration"
                        ),
                    ),
                ],
            )
            return plan.model_dump_json()
        if stage.startswith("blind_test_"):
            return f"```python\n{GOLDEN_FEATURE_TESTS}\n```"
        if stage == "counterfactual_audit":
            return json.dumps({"findings": []})
        raise AssertionError(f"Unexpected mock LLM stage: {stage}")

    cfg = FactoryConfig(
        repo_path=str(click_repo_path),
        base_ref="8.5.1",
        base_commit=click_base_commit,
        task_count=1,
        validation=ValidationSettings(
            min_mutation_score=0.80,
            max_mutants=12,
            docker_workers=4,
            max_strengthen_rounds=0,
            random_order_seeds=[42, 1337, 9001],
        ),
        llm=LLMSettings(provider="mock", cache_dir=str(tmp_path / "llm_cache")),
    )
    lock = HarborRuntimeLock(
        harbor_version="0.25.0",
        schema_version="1.4",
        verifier_mode="separate",
        python_312_slim_digest="python:3.12-slim@sha256:" + "b" * 64,
    )
    store = StateStore(tmp_path / "state.db")
    gw = LLMGateway(cfg.llm, mock_responder=_mock_responder)

    engine = TaskForgeEngine(
        config=cfg,
        repo_path=click_repo_path,
        gateway=gw,
        state_store=store,
        output_root=tmp_path / "tasks",
        evidence_root=tmp_path / "evidence",
        runtime_lock=lock,
        use_docker=False,
        run_heavy_typecheck_gates=False,
    )

    report = engine.execute_portfolio(
        count=1,
        run_id="test-e2e-run",
        profile_name="unit_test",
        prebuilt_specs=[GOLDEN_SPEC],
        # Run real Click P2P baseline test fast during unit test
        p2p_override=["tests/test_imports.py::test_light_imports"],
    )

    bundle = report.tasks[0]
    failed_gates = [(g.gate_name, g.summary, g.diagnostics) for g in bundle.gates if not g.passed]
    assert report.all_passed is True, (
        f"lint={bundle.harbor_lint_passed}, nop={bundle.harbor_nop_reward}, "
        f"oracle={bundle.harbor_oracle_reward}, ro={bundle.random_order_seeds_passed}, "
        f"trace={bundle.traceability.passed if bundle.traceability else None}, "
        f"mut={bundle.mutation.model_dump(exclude={'mutants'}) if bundle.mutation else None}, "
        f"failed_gates={failed_gates}"
    )
    assert report.certified_count == 1
    assert bundle.certified is True
    assert bundle.harbor_lint_passed is True
    assert bundle.harbor_nop_reward == 0.0
    assert bundle.harbor_oracle_reward == 1.0
    assert bundle.random_order_seeds_passed == [42, 1337, 9001]
    assert bundle.traceability is not None and bundle.traceability.passed is True
    assert bundle.mutation is not None and bundle.mutation.passed is True
    assert bundle.mutation.mutation_score >= 0.80

    # Verify SQLite WAL checkpoint reached CERTIFIED & evidence files exist
    task_rec = store.get_task("test-e2e-run", GOLDEN_SPEC.slug)
    assert task_rec is not None
    assert task_rec.state == TaskLifecycleState.CERTIFIED
    assert (tmp_path / "evidence" / "test-e2e-run" / "PORTFOLIO_AUDIT_REPORT.md").exists()
    assert (tmp_path / "tasks" / GOLDEN_SPEC.slug / "task.toml").exists()

    # Verify --resume skips already-CERTIFIED task idempotently
    report_resumed = engine.execute_portfolio(
        count=1,
        run_id="test-e2e-run",
        profile_name="unit_test",
        prebuilt_specs=[GOLDEN_SPEC],
        p2p_override=["tests/test_imports.py::test_light_imports"],
    )
    assert report_resumed.certified_count == 1
