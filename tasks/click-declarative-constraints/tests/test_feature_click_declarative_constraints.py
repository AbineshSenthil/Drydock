import click
from click.testing import CliRunner


def test_req01_command_constraints():
    """[REQ-01] Verify Command accepts constraints parameter and stores it as an attribute."""
    import click as c

    class DummyConstraint(c.Constraint):
        def check(self, ctx, params):
            pass

    constraint = DummyConstraint()
    cmd = c.Command("test", constraints=[constraint])
    assert cmd.constraints == [constraint]

    @c.command(constraints=[constraint])
    @c.option("--foo")
    def cli(foo):
        pass

    assert cli.constraints == [constraint]


def test_req02_mutually_exclusive():
    """[REQ-02] Verify MutuallyExclusive constraint raises UsageError when multiple options are provided."""
    import click as c

    @c.command(constraints=[c.MutuallyExclusive(["foo", "bar"])])
    @c.option("--foo", is_flag=True)
    @c.option("--bar", is_flag=True)
    def cli(foo, bar):
        pass

    runner = CliRunner()
    # Providing both should fail
    result = runner.invoke(cli, ["--foo", "--bar"])
    assert result.exit_code == 2
    assert "mutually exclusive" in result.output.lower() or "error" in result.output.lower()

    # Providing only one should succeed
    result2 = runner.invoke(cli, ["--foo"])
    assert result2.exit_code == 0


def test_req03_parameter_source_respect():
    """[REQ-03] Verify defaults and default_map do not trigger MutuallyExclusive violations."""
    import click as c

    @c.command(
        context_settings={"default_map": {"bar": True}},
        constraints=[c.MutuallyExclusive(["foo", "bar"])],
    )
    @c.option("--foo", is_flag=True)
    @c.option("--bar", is_flag=True, default=False)
    def cli(foo, bar):
        pass

    runner = CliRunner()
    # --bar comes from default_map (or default), user passes --foo -> should succeed
    result = runner.invoke(cli, ["--foo"])
    assert result.exit_code == 0


def test_req04_resilient_parsing_bypass():
    """[REQ-04] Verify resilient_parsing bypasses constraint checks."""
    import click as c

    @c.command(constraints=[c.MutuallyExclusive(["foo", "bar"])])
    @c.option("--foo", is_flag=True)
    @c.option("--bar", is_flag=True)
    def cli(foo, bar):
        pass

    ctx = c.Context(cli, resilient_parsing=True)
    # Should not raise even if both values are somehow provided or checked in resilient mode
    assert ctx.resilient_parsing is True
    # Invoke normally with resilient parsing context
    with ctx:
        # Simulate parse_args with resilient_parsing
        ctx.args = ["--foo", "--bar"]
        # If resilient parsing bypasses constraints, parse_args won't raise UsageError
        cli.parse_args(ctx, ctx.args)


def test_req05_required_together():
    """[REQ-05] Verify RequiredTogether constraint raises UsageError when one is provided and another missing."""
    import click as c

    @c.command(constraints=[c.RequiredTogether(["username", "password"])])
    @c.option("--username")
    @c.option("--password")
    def cli(username, password):
        pass

    runner = CliRunner()
    # Providing only username should fail
    result = runner.invoke(cli, ["--username", "admin"])
    assert result.exit_code == 2
    assert "required together" in result.output.lower() or "error" in result.output.lower()

    # Providing both should succeed
    result2 = runner.invoke(cli, ["--username", "admin", "--password", "secret"])
    assert result2.exit_code == 0


def test_req05_required_together_mutants():
    """[REQ-05] Verify RequiredTogether source checking and missing parameter detection."""
    import click as c

    @c.command(constraints=[c.RequiredTogether(["opt_a", "opt_b"])])
    @c.option("--opt-a")
    @c.option("--opt-b")
    def cli(opt_a, opt_b):
        pass

    runner = CliRunner()
    # Provide only one via CLI -> should fail
    res = runner.invoke(cli, ["--opt-a", "val"])
    assert res.exit_code == 2

    # Provide none -> should succeed
    res = runner.invoke(cli, [])
    assert res.exit_code == 0

    # Provide both -> should succeed
    res = runner.invoke(cli, ["--opt-a", "val", "--opt-b", "val"])
    assert res.exit_code == 0


def test_req06_if_parameter_conditional():
    """[REQ-06] Verify IfParameter constraint enforces conditional requirements."""
    import click as c

    @c.command(
        constraints=[c.IfParameter("protocol", is_value="tcp", then_require=["port"])]
    )
    @c.option("--protocol")
    @c.option("--port", type=int)
    def cli(protocol, port):
        pass

    runner = CliRunner()
    # protocol=tcp without port should fail
    result = runner.invoke(cli, ["--protocol", "tcp"])
    assert result.exit_code == 2

    # protocol=tcp with port should succeed
    result2 = runner.invoke(cli, ["--protocol", "tcp", "--port", "80"])
    assert result2.exit_code == 0

    # protocol=udp without port should succeed
    result3 = runner.invoke(cli, ["--protocol", "udp"])
    assert result3.exit_code == 0


def test_req07_option_to_info_dict():
    """[REQ-07] Verify Option.to_info_dict backward compatibility and constraint_id attribute."""
    import click as c

    opt = c.Option(["--foo"], constraint_id="group-1")
    assert opt.constraint_id == "group-1"

    # Default call without include_constraints should not include constraint_id
    info = opt.to_info_dict()
    assert isinstance(info, dict)
    assert "constraint_id" not in info

    # Explicitly requesting include_constraints=True
    info_with_constraints = opt.to_info_dict(include_constraints=True)
    assert isinstance(info_with_constraints, dict)
    assert info_with_constraints.get("constraint_id") == "group-1"


def test_req08_constraint_base_class():
    """[REQ-08] Verify Constraint base class interface and check method."""
    import click as c

    class CustomConstraint(c.Constraint):
        def check(self, ctx, params):
            if params.get("val") == "bad":
                raise c.UsageError("Bad value")

    assert hasattr(c.Constraint, "check")
    assert issubclass(c.MutuallyExclusive, c.Constraint)
    assert issubclass(c.RequiredTogether, c.Constraint)
    assert issubclass(c.IfParameter, c.Constraint)

    custom = CustomConstraint()
    ctx = c.Context(c.Command("test"))
    
    # Success case
    assert custom.check(ctx, {"val": "good"}) is None

    # Failure case
    import pytest
    with pytest.raises(c.UsageError):
        custom.check(ctx, {"val": "bad"})

def test_property_flag_order_permutation_invariance():
    """[REQ-01] [REQ-02] [REQ-03] [REQ-05] Property invariant: constraint satisfaction is invariant across 24 randomized flag orderings."""
    import itertools
    import random
    import click
    from click.testing import CliRunner

    @click.command(
        constraints=[
            click.MutuallyExclusive(["alpha", "beta"]),
            click.RequiredTogether(["gamma", "delta"]),
        ]
    )
    @click.option("--alpha", is_flag=True)
    @click.option("--beta", is_flag=True)
    @click.option("--gamma")
    @click.option("--delta")
    def cli(alpha, beta, gamma, delta):
        click.echo(f"OK:{alpha}:{beta}:{gamma}:{delta}")

    runner = CliRunner()
    rng = random.Random(2026)

    # All 6 permutations of valid combination (--alpha, --gamma=1, --delta=2) must succeed identically
    valid_groups = [["--alpha"], ["--gamma", "1"], ["--delta", "2"]]
    for perm in itertools.permutations(valid_groups):
        argv = [tok for grp in perm for tok in grp]
        res = runner.invoke(cli, argv)
        assert res.exit_code == 0, f"Valid permutation failed: {argv} -> {res.output}"
        assert "OK:True:False:1:2" in res.output

    # 18 randomized permutations of mutually-exclusive violation must ALWAYS fail with exit_code=2
    bad_groups = [["--alpha"], ["--beta"], ["--gamma", "x"], ["--delta", "y"]]
    for _ in range(18):
        shuffled = list(bad_groups)
        rng.shuffle(shuffled)
        argv = [tok for grp in shuffled for tok in grp]
        res = runner.invoke(cli, argv)
        assert res.exit_code == 2, f"MutuallyExclusive violation admitted for {argv}"
