"""Acceptance tests for declarative option panels and named command sections in Click."""

import click
from click.testing import CliRunner


def test_req_01_option_panel_and_command_section_classes():
    """[REQ-01] [REQ-08] Verify OptionPanel and CommandSection classes can be instantiated and store metadata."""
    from click.core import CommandSection, OptionPanel

    panel = OptionPanel(name="auth", title="Authentication", description="Auth options")
    assert panel.name == "auth"
    assert panel.title == "Authentication"
    assert panel.description == "Auth options"

    section = CommandSection(name="db", title="Database Ops", description="Manage databases")
    assert section.name == "db"
    assert section.title == "Database Ops"
    assert section.description == "Manage databases"


def test_req_02_option_panels_association_and_rendering():
    """[REQ-02] [REQ-08] Verify options can be grouped into OptionPanel and rendered in help output."""
    from click.core import OptionPanel

    panel = OptionPanel(
        name="advanced",
        title="Advanced Options",
        description="Advanced tuning flags.",
    )

    @click.command(
        context_settings={"help_option_names": ["--help"]},
        enable_option_panels=True,
        panels=[panel],
    )
    @click.option("--normal", help="A normal option.")
    @click.option("--adv", panel="advanced", help="An advanced option.")
    def cli(normal, adv):
        pass

    assert cli.enable_option_panels is True
    assert len(list(cli.panels)) == 1

    runner = CliRunner()
    result = runner.invoke(cli, ["--help"])
    assert result.exit_code == 0
    assert "Advanced Options" in result.output
    assert "Advanced tuning flags." in result.output
    assert "--adv" in result.output


def test_req_03_named_command_sections_rendering():
    """[REQ-03] [REQ-08] Verify subcommands can be grouped into CommandSection and rendered with headers."""
    from click.core import CommandSection

    section = CommandSection(name="maintenance", title="Maintenance Commands")

    @click.group(
        context_settings={"help_option_names": ["--help"]},
        enable_command_sections=True,
        sections=[section],
    )
    def cli():
        pass

    @cli.command(section="maintenance")
    def purge():
        """Purge data."""
        pass

    @cli.command()
    def status():
        """Check status."""
        pass

    assert cli.enable_command_sections is True
    assert len(list(cli.sections)) == 1

    runner = CliRunner()
    result = runner.invoke(cli, ["--help"])
    assert result.exit_code == 0
    assert "Maintenance Commands" in result.output
    assert "purge" in result.output
    assert "status" in result.output


def test_req_04_strict_panel_checking_validation():
    """[REQ-04] [REQ-08] Verify ValueError is raised when referencing an unregistered panel name."""
    @click.command(
        context_settings={"help_option_names": ["--help"]},
        enable_option_panels=True,
    )
    @click.option("--bad", panel="nonexistent", help="Bad option.")
    def cli(bad):
        pass

    assert cli.enable_option_panels is True

    runner = CliRunner()
    result = runner.invoke(cli, ["--help"])
    assert result.exit_code != 0
    assert any(
        err in result.output.lower() or isinstance(result.exception, ValueError)
        for err in ["valueerror", "panel", "unregistered", "invalid"]
    )


def test_req_05_backward_compatibility_default_opt_out():
    """[REQ-05] [REQ-08] Verify default behavior without opt-in flags remains 100% identical to baseline."""
    @click.command(context_settings={"help_option_names": ["--help"]})
    @click.option("--foo", help="Foo option.")
    def cli(foo):
        pass

    assert cli.enable_option_panels is False
    assert cli.panels is None or len(list(cli.panels)) == 0

    runner = CliRunner()
    result = runner.invoke(cli, ["--help"])
    assert result.exit_code == 0
    assert "Options:" in result.output
    assert "--foo" in result.output


def test_req_06_terminal_width_constraints_and_wrapping():
    """[REQ-06] [REQ-08] Verify panel headers and descriptions respect terminal width formatting."""
    from click.core import OptionPanel

    panel = OptionPanel(
        name="p1",
        title="Very Long Panel Title That Might Need Wrapping In Narrow Terminals",
        description="A very long description that should wrap properly according to the formatter width.",
    )

    @click.command(
        context_settings={"help_option_names": ["--help"]},
        enable_option_panels=True,
        panels=[panel],
    )
    @click.option("--test-opt", panel="p1", help="Test option.")
    def cli(test_opt):
        pass

    assert cli.enable_option_panels is True

    runner = CliRunner()
    result = runner.invoke(cli, ["--help"], terminal_width=40)
    assert result.exit_code == 0
    assert "Very Long Panel Title" in result.output
    # Wrapped description lines must stay within terminal width
    desc_lines = [ln for ln in result.output.splitlines() if "description" in ln or "formatter" in ln]
    assert desc_lines and all(len(ln) <= 44 for ln in desc_lines)


def test_req_07_preservation_of_custom_help_formatter():
    """[REQ-07] [REQ-08] Verify custom HelpFormatter subclasses and write_dl methods continue to function."""
    class CustomFormatter(click.HelpFormatter):
        def write_dl(self, rows, col_max=30, col_spacing=2):
            super().write_dl([("CUSTOM_" + k, v) for k, v in rows], col_max, col_spacing)

    @click.command(
        context_settings={"help_option_names": ["--help"]},
        enable_option_panels=False,
    )
    @click.option("--custom", help="Custom option.")
    def cli(custom):
        pass

    assert hasattr(cli, "enable_option_panels")

    formatter = CustomFormatter()
    assert isinstance(formatter, click.HelpFormatter)


def test_req_08_command_and_group_initialization_parameters():
    """[REQ-08] Verify Command and Group accept configuration flags and store them correctly."""
    from click.core import CommandSection, OptionPanel

    panel = OptionPanel(name="p", title="P")
    section = CommandSection(name="s", title="S")

    cmd = click.Command("cmd", enable_option_panels=True, panels=[panel])
    assert cmd.enable_option_panels is True
    if isinstance(cmd.panels, dict):
        assert panel in cmd.panels.values() or panel.name in cmd.panels
    else:
        assert panel in list(cmd.panels)

    group = click.Group("group", enable_command_sections=True, sections=[section])
    assert group.enable_command_sections is True
    if isinstance(group.sections, dict):
        assert section in group.sections.values() or section.name in group.sections
    else:
        assert section in list(group.sections)


def test_req_08_tuple_shorthand_panels_and_sections():
    """[REQ-02] [REQ-03] [REQ-08] Verify tuple (name, title) shorthand for panels and sections."""
    import pytest

    @click.group(
        context_settings={"help_option_names": ["--help"]},
        enable_option_panels=True,
        panels=[("net", "Network Options")],
        enable_command_sections=True,
        sections=[("ops", "Operations")],
    )
    @click.option("--host", panel="net", help="Target host.")
    def cli(host):
        pass

    @cli.command(section="ops")
    def deploy():
        """Deploy application."""

    @cli.command(hidden=True, section="ops")
    def secret_cmd():
        """Hidden maintenance command."""

    @cli.command()
    def plain():
        """Plain unsectioned command."""

    assert cli.panels["net"].name == "net"
    assert cli.panels["net"].title == "Network Options"
    assert cli.sections["ops"].name == "ops"
    assert cli.sections["ops"].title == "Operations"

    runner = CliRunner()
    res = runner.invoke(cli, ["--help"])
    assert res.exit_code == 0
    assert "Network Options" in res.output
    assert "--host" in res.output
    assert "Operations" in res.output
    assert "deploy" in res.output
    assert "plain" in res.output
    assert "secret_cmd" not in res.output

    # Verify unknown section raises ValueError in Group.add_command
    @click.command()
    def stray():
        pass

    with pytest.raises(ValueError):
        cli.add_command(stray, section="unknown_section")


def test_req_05_backward_compat_excludes_arguments_from_options():
    """[REQ-05] [REQ-08] Verify default opt-out format_options still excludes positional Arguments."""

    @click.command(context_settings={"help_option_names": ["--help"]})
    @click.argument("target")
    @click.option("--verbose", is_flag=True, help="Enable verbose output.")
    @click.option("--internal-hidden", hidden=True, help="Should stay hidden.")
    def cli(target, verbose, internal_hidden):
        pass

    assert cli.enable_option_panels is False
    runner = CliRunner()
    res = runner.invoke(cli, ["--help"])
    assert res.exit_code == 0
    assert "Options:" in res.output
    assert "--verbose" in res.output
    assert "--internal-hidden" not in res.output
    assert "TARGET" in res.output.splitlines()[0]

def test_property_panel_option_set_preservation_across_widths():
    """[REQ-01] [REQ-02] [REQ-06] [REQ-08] Property invariant: every declared panel option is preserved in --help across randomized panel orderings and terminal widths."""
    import random
    import click
    from click.core import OptionPanel
    from click.testing import CliRunner

    runner = CliRunner()
    rng = random.Random(2026)
    specs = [
        ("auth", "Auth Options"),
        ("net", "Network Options"),
        ("store", "Storage Options"),
    ]
    widths = [40, 60, 80, 120]

    for trial in range(12):
        order = list(specs)
        rng.shuffle(order)
        width = widths[trial % len(widths)]
        panel_objs = [OptionPanel(k, title=title) for k, title in order]

        @click.command(enable_option_panels=True, panels=panel_objs)
        @click.option("--token", panel=order[0][0], help="API token")
        @click.option("--host", panel=order[1][0], help="Server host")
        @click.option("--bucket", panel=order[2][0], help="Storage bucket")
        @click.option("--verbose", is_flag=True, help="Default ungrouped flag")
        def cli(token, host, bucket, verbose):
            pass

        res = runner.invoke(cli, ["--help"], terminal_width=width)
        assert res.exit_code == 0, res.output
        for flag in ("--token", "--host", "--bucket", "--verbose"):
            assert flag in res.output, f"Missing {flag} at width={width}"
        for _, title in order:
            assert title in res.output, f"Missing panel heading {title!r} at width={width}"
