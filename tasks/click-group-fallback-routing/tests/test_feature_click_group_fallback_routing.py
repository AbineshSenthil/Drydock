import pytest
import click

def test_group_init_params():
    """[REQ-01] [REQ-04] Verify Group accepts default_command and aliases in constructor."""
    from click import Group
    
    aliases = {"status": ["st", "stat"]}
    group = Group(name="test", default_command="run", aliases=aliases)
    
    assert group.default_command == "run"
    assert group.aliases == aliases

def test_resolve_command_alias():
    """[REQ-05] Verify alias resolution works."""
    from click import Group, Command, Context

    def callback(): pass
    cmd = Command("status", callback=callback)
    group = Group(commands={"status": cmd}, aliases={"status": ["st"]})
    
    ctx = Context(group)
    name, found_cmd, args = group.resolve_command(ctx, ["st"])
    
    assert name == "status"
    assert found_cmd == cmd

def test_resolve_command_fallback():
    """[REQ-02] Verify default_command routes unknown command."""
    from click import Group, Command, Context

    def callback(): pass
    default = Command("run", callback=callback)
    group = Group(commands={"run": default}, default_command="run")
    
    ctx = Context(group)
    name, found_cmd, args = group.resolve_command(ctx, ["unknown-cmd"])
    
    assert name == "run"
    assert found_cmd == default

def test_resolve_command_args_passed_to_fallback():
    """[REQ-03] Verify unknown command string is passed to default command."""
    from click import Group, Command, Context

    # The spec says: return (default_command, default_cmd, args)
    # where args is returned intact without stripping args[0]
    default = Command("run", callback=lambda: None)
    group = Group(commands={"run": default}, default_command="run")
    
    ctx = Context(group)
    name, found_cmd, args = group.resolve_command(ctx, ["unknown-cmd", "--flag"])
    
    assert name == "run"
    assert args == ["unknown-cmd", "--flag"]

def test_resolve_command_priority():
    """[REQ-05] Verify priority: Exact > Alias > Fallback."""
    from click import Group, Command, Context

    def cb(): pass
    cmd_exact = Command("exact", callback=cb)
    cmd_alias = Command("alias", callback=cb)
    cmd_default = Command("default", callback=cb)
    
    group = Group(
        commands={"exact": cmd_exact, "alias": cmd_alias, "default": cmd_default},
        aliases={"alias": ["target"]},
        default_command="default"
    )
    
    ctx = Context(group)
    
    # 1. Exact
    name, cmd, _ = group.resolve_command(ctx, ["exact"])
    assert name == "exact"
    
    # 2. Alias
    name, cmd, _ = group.resolve_command(ctx, ["target"])
    assert name == "alias"
    
    # 3. Fallback
    name, cmd, _ = group.resolve_command(ctx, ["unknown"])
    assert name == "default"

def test_format_commands_help():
    """[REQ-06] Verify help output displays aliases."""
    from click import Group, Command, Context, HelpFormatter

    group = Group(
        commands={"status": Command("status")},
        aliases={"status": ["st", "stat"]}
    )
    
    ctx = Context(group)
    formatter = HelpFormatter()
    group.format_commands(ctx, formatter)
    
    output = formatter.getvalue()
    assert "status (st, stat)" in output

def test_resolve_command_missing_default_raises():
    """[REQ-07] Verify RuntimeError if default_command is missing."""
    from click import Group, Context

    group = Group(name="mygroup", default_command="missing")
    ctx = Context(group)
    
    # Spec: RuntimeError(f"Default command '{self.default_command}' not found in group '{self.name or ctx.info_name}'.")
    with pytest.raises(RuntimeError) as excinfo:
        group.resolve_command(ctx, ["unknown"])
    
    assert "default command 'missing' not found" in str(excinfo.value).lower()

def test_shell_complete_aliases():
    """[REQ-08] Verify shell completion includes aliases."""
    from click import Group, Command, Context

    group = Group(
        commands={"status": Command("status")},
        aliases={"status": ["st", "stat"]}
    )
    
    ctx = Context(group)
    completions = group.shell_complete(ctx, "st")
    
    values = [c.value for c in completions]
    assert "status" in values
    assert "st" in values
    assert "stat" in values

def test_shell_complete_no_fallback_suggestion():
    """[REQ-08] Verify shell completion does not suggest fallback as literal completion."""
    from click import Group, Command, Context

    group = Group(
        commands={"run": Command("run")},
        default_command="run"
    )
    
    ctx = Context(group)
    completions = group.shell_complete(ctx, "un")
    
    values = [c.value for c in completions]
    assert "run" not in values

def test_to_info_dict_invariant():
    """[REQ-06] Verify to_info_dict does not leak new attributes."""
    from click import Group, Context
    
    group = Group(default_command="run", aliases={"a": ["b"]})
    info = group.to_info_dict(Context(group))
    
    assert "default_command" not in info
    assert "aliases" not in info

def test_property_fallback_routing_and_precedence_invariants():
    """[REQ-01] [REQ-02] [REQ-03] [REQ-05] Property invariant: exact subcommands, aliases, and --help always outrank fallback routing across 20 random probes."""
    import random
    import click
    from click.testing import CliRunner

    @click.group(default_command="run", aliases={"status": ["st", "stat"]})
    def cli():
        pass

    @cli.command("run")
    @click.argument("args", nargs=-1)
    def run_cmd(args):
        click.echo(f"FALLBACK:{list(args)}")

    @cli.command("status")
    def status_cmd():
        click.echo("EXPLICIT_STATUS")

    runner = CliRunner()
    rng = random.Random(2026)
    for i in range(20):
        token = f"unknown_{rng.randint(100, 999)}_{i}"
        # Unknown token routes idempotently to fallback command with intact args
        r1 = runner.invoke(cli, [token])
        r2 = runner.invoke(cli, [token])
        assert r1.exit_code == 0 and r2.exit_code == 0
        assert r1.output == r2.output == f"FALLBACK:[{token!r}]\n"

    # Exact subcommand, aliases, and --help NEVER get hijacked by fallback
    assert runner.invoke(cli, ["status"]).output == "EXPLICIT_STATUS\n"
    assert runner.invoke(cli, ["st"]).output == "EXPLICIT_STATUS\n"
    assert runner.invoke(cli, ["stat"]).output == "EXPLICIT_STATUS\n"
    help_res = runner.invoke(cli, ["--help"])
    assert help_res.exit_code == 0
    assert "status (st, stat)" in help_res.output
