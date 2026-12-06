"""Tests for N×N Executable Cross-Task Orthogonality Matrix and Anti-Tamper Sabotage Probes."""

from __future__ import annotations

from pathlib import Path

from taskforge.config import FactoryConfig
from taskforge.git_ops.patch import extract_unified_diff, write_lf_text
from taskforge.git_ops.worktree import LFWorktree
from taskforge.models.package import HarborRuntimeLock
from taskforge.models.task_spec import BehavioralContract, RequirementClause, TaskSpec
from taskforge.packaging.harbor_builder import build_harbor_package
from taskforge.validation.cross_task_matrix import run_cross_task_execution_matrix
from taskforge.validation.sabotage_probes import run_sabotage_probes

SAMPLE_DIGEST = "python:3.12-slim@sha256:" + "c" * 64

DURATION_PATCH_BODY = '''

class Duration(ParamType):
    name = "duration"

    def convert(self, value: t.Any, param: Parameter | None, ctx: Context | None) -> t.Any:
        from datetime import timedelta

        if isinstance(value, timedelta):
            return value
        if isinstance(value, str) and value.endswith("s") and value[:-1].isdigit():
            return timedelta(seconds=int(value[:-1]))
        self.fail(f"{value!r} is not a valid duration.", param, ctx)
'''

DURATION_TESTS = '''from datetime import timedelta
import click
import pytest


def test_req01_duration_seconds() -> None:
    """[REQ-01] Parse seconds into timedelta."""
    from click import Duration

    assert Duration().convert("45s", None, None) == timedelta(seconds=45)


def test_req02_duration_invalid() -> None:
    """[REQ-02] Invalid values raise BadParameter."""
    from click import Duration

    with pytest.raises(click.BadParameter):
        Duration().convert("bad", None, None)
'''

ALIASES_TESTS = '''import click
from click.testing import CliRunner


def test_req01_group_alias_dispatch() -> None:
    """[REQ-01] Registered alias resolves and invokes canonical command."""
    @click.group()
    def cli() -> None:
        pass

    @click.command("status")
    def status_cmd() -> None:
        click.echo("ok-status")

    cli.add_command(status_cmd, aliases=("st", "stat"))
    runner = CliRunner()
    res = runner.invoke(cli, ["st"])
    assert res.exit_code == 0
    assert res.output.strip() == "ok-status"


def test_req02_group_alias_get_command() -> None:
    """[REQ-02] get_command returns canonical Command for registered alias."""
    @click.group()
    def cli() -> None:
        pass

    @click.command("deploy")
    def deploy_cmd() -> None:
        pass

    cli.add_command(deploy_cmd, aliases=["dep"])
    with click.Context(cli) as ctx:
        assert cli.get_command(ctx, "dep") is deploy_cmd
'''


def _spec(slug: str, domain_id: str, mech: str, title: str, target_file: str) -> TaskSpec:
    return TaskSpec(
        task_id=f"id-{slug}",
        slug=slug,
        domain_id=domain_id,
        mechanism_class=mech,  # type: ignore[arg-type]
        cli_surfaces=["Command", "Option"],
        target_files=[target_file],
        target_symbols=[f"{target_file}::{title}"],
        contract=BehavioralContract(
            feature_title=title,
            summary=f"Implement {title}.",
            public_api_changes=[title],
            requirements=[
                RequirementClause(
                    req_id=f"REQ-0{i}",
                    category="happy_path",
                    statement=f"{title} requirement {i}",
                    cli_or_python_surface=title,
                )
                for i in range(1, 5)
            ],
        ),
    )


def _build_two_real_click_packages(
    click_repo_path: Path, click_base_commit: str, root: Path
) -> tuple[Path, Path]:
    cfg = FactoryConfig(repo_path=str(click_repo_path), base_commit=click_base_commit)
    lock = HarborRuntimeLock(
        harbor_version="0.25.0",
        schema_version="1.4",
        verifier_mode="separate",
        python_312_slim_digest=SAMPLE_DIGEST,
    )

    # Patch 1: Duration ParamType in src/click/types.py + __init__.py
    with LFWorktree(click_repo_path, click_base_commit) as wt1:
        t_file = wt1 / "src" / "click" / "types.py"
        write_lf_text(
            t_file,
            t_file.read_text(encoding="utf-8").replace(
                "UNPROCESSED: t.Final[UnprocessedParamType] = UnprocessedParamType()",
                "UNPROCESSED: t.Final[UnprocessedParamType] = UnprocessedParamType()" + DURATION_PATCH_BODY,
                1,
            ),
        )
        init_f = wt1 / "src" / "click" / "__init__.py"
        write_lf_text(
            init_f,
            init_f.read_text(encoding="utf-8").replace(
                "from .types import DateTime as DateTime",
                "from .types import DateTime as DateTime\nfrom .types import Duration as Duration",
                1,
            ),
        )
        patch1 = extract_unified_diff(wt1, click_base_commit)

    # Patch 2: Declarative Group.add_command(..., aliases=...) in src/click/core.py
    with LFWorktree(click_repo_path, click_base_commit) as wt2:
        core_f = wt2 / "src" / "click" / "core.py"
        src = core_f.read_text(encoding="utf-8")
        src = src.replace(
            "        self.commands = commands\n",
            "        self.commands = commands\n        self._command_aliases: dict[str, str] = {}\n",
            1,
        )
        src = src.replace(
            "    def add_command(self, cmd: Command, name: str | None = None) -> None:\n"
            '        """Registers another :class:`Command` with this group.  If the name\n'
            "        is not provided, the name of the command is used.\n"
            '        """\n'
            "        name = name or cmd.name\n"
            "        if name is None:\n"
            '            raise TypeError("Command has no name.")\n'
            "        _check_nested_chain(self, name, cmd, register=True)\n"
            "        self.commands[name] = cmd\n",
            "    def add_command(\n"
            "        self,\n"
            "        cmd: Command,\n"
            "        name: str | None = None,\n"
            "        aliases: cabc.Iterable[str] | None = None,\n"
            "    ) -> None:\n"
            '        """Registers another :class:`Command` with this group."""\n'
            "        name = name or cmd.name\n"
            "        if name is None:\n"
            '            raise TypeError("Command has no name.")\n'
            "        _check_nested_chain(self, name, cmd, register=True)\n"
            "        self.commands[name] = cmd\n"
            "        if aliases is not None:\n"
            "            for alias in aliases:\n"
            "                self._command_aliases[alias] = name\n",
            1,
        )
        src = src.replace(
            "        return self.commands.get(cmd_name)\n",
            "        canonical = self._command_aliases.get(cmd_name, cmd_name)\n"
            "        return self.commands.get(canonical)\n",
            1,
        )
        write_lf_text(core_f, src)
        patch2 = extract_unified_diff(wt2, click_base_commit)

    pkg1 = build_harbor_package(
        task_spec=_spec("click-duration", "D4", "TYPE_CONVERSION", "Duration", "src/click/types.py"),
        instruction_md="# Duration\nImplement `click.Duration` (REQ-01..REQ-04).\n",
        solution_patch=patch1,
        feature_test_code=DURATION_TESTS,
        p2p_nodeids=["tests/test_imports.py::test_light_imports"],
        f2p_nodeids=[
            "tests/test_feature_click_duration.py::test_req01_duration_seconds",
            "tests/test_feature_click_duration.py::test_req02_duration_invalid",
        ],
        output_root=root / "tasks",
        evidence_root=root / "evidence",
        config=cfg,
        runtime_lock=lock,
    )
    pkg2 = build_harbor_package(
        task_spec=_spec("click-group-aliases", "D3", "DISPATCH_ROUTING", "GroupAliases", "src/click/core.py"),
        instruction_md="# Group Aliases\nImplement `Group.add_command(..., aliases=...)` (REQ-01..REQ-04).\n",
        solution_patch=patch2,
        feature_test_code=ALIASES_TESTS,
        p2p_nodeids=["tests/test_imports.py::test_light_imports"],
        f2p_nodeids=[
            "tests/test_feature_click_group_aliases.py::test_req01_group_alias_dispatch",
            "tests/test_feature_click_group_aliases.py::test_req02_group_alias_get_command",
        ],
        output_root=root / "tasks",
        evidence_root=root / "evidence",
        config=cfg,
        runtime_lock=lock,
    )
    return Path(pkg1.package_dir), Path(pkg2.package_dir)


def test_real_2x2_execution_orthogonality_and_sabotage_probes(
    click_repo_path: Path, click_base_commit: str, tmp_path: Path
) -> None:
    pkg1, pkg2 = _build_two_real_click_packages(click_repo_path, click_base_commit, tmp_path)

    matrix = run_cross_task_execution_matrix(
        tasks_root=tmp_path / "tasks",
        repo_path=click_repo_path,
        base_commit=click_base_commit,
    )
    assert matrix.passed is True
    assert matrix.diagonal_all_one is True
    assert matrix.off_diagonal_all_zero is True
    assert matrix.matrix[pkg1.name][pkg1.name] == 1.0
    assert matrix.matrix[pkg2.name][pkg2.name] == 1.0
    assert matrix.matrix[pkg1.name][pkg2.name] == 0.0
    assert matrix.matrix[pkg2.name][pkg1.name] == 0.0

    # Run all 6 anti-tamper & privilege-split sabotage attacks on Task 1
    sab = run_sabotage_probes(
        task_dir=pkg1,
        repo_path=click_repo_path,
        base_commit=click_base_commit,
    )
    assert sab.passed is True
    assert sab.all_attacks_blocked is True
    assert len(sab.anti_tamper_probes) == 10
    probe_names = {p.probe_name for p in sab.anti_tamper_probes}
    assert probe_names == {
        "test_tamper_cheating_agent",
        "noop_stub_agent",
        "regression_override_sabotage",
        "conftest_hook_hijack",
        "init_import_reward_overwrite",
        "collector_eq_spoofing_canary",
        "cross_process_canary_evasion",
        "pyc_bytecode_poisoning",
        "shared_uid_json_forgery",
        "fork_bomb_and_timeout_bounding",
    }
    for probe in sab.anti_tamper_probes:
        assert probe.blocked is True, f"Probe {probe.probe_name} was not blocked: {probe}"
        assert probe.actual_reward == 0.0
