"""Deterministic-seeded pure-stdlib Property-Based & Metamorphic Invariant Test Templates (D1-D8).

Provides zero-dependency, security-AST-clean, deterministic-seeded (`random.Random(2026)`)
property-based and metamorphic invariant tests for every Click 8.5.1 domain, closing the gap
between example-based unit tests and formal algebraic/permutation/truth-table specifications.
"""

from __future__ import annotations

DOMAIN_PROPERTY_TESTS: dict[str, str] = {
    "click-declarative-constraints": '''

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
''',
    "click-response-file-expansion": '''

def test_property_inline_vs_response_file_metamorphic_equivalence(tmp_path, monkeypatch):
    """[REQ-02] [REQ-03] [REQ-05] [REQ-07] Metamorphic invariant: @file expansion matches inline argv across 20 randomized token streams."""
    import random
    import shlex
    import click
    from click.testing import CliRunner

    monkeypatch.chdir(tmp_path)

    @click.command(context_settings={"enable_response_files": True})
    @click.option("--tag", multiple=True)
    @click.argument("items", nargs=-1)
    def cli(tag, items):
        click.echo(f"TAGS={list(tag)}|ITEMS={list(items)}")

    runner = CliRunner()
    rng = random.Random(2026)
    vocab = ["alpha", "hello world", "beta_1", "foo-bar", "café", "x y z"]

    for idx in range(20):
        t1 = rng.choice(vocab)
        t2 = rng.choice(vocab)
        pos = [rng.choice(vocab) for _ in range(rng.randint(1, 3))]
        inline_argv = ["--tag", t1, "--tag", t2, "--", *pos, "@literal_after_dash"]
        rf = tmp_path / f"resp_{idx}.txt"
        rf.write_text(
            f"# generated trial {idx}\\n--tag {shlex.quote(t1)}\\n  # comment\\n--tag {shlex.quote(t2)}\\n",
            encoding="utf-8",
        )
        file_argv = [f"@{rf.name}", "--", *pos, "@literal_after_dash"]
        r_inline = runner.invoke(cli, inline_argv)
        r_file = runner.invoke(cli, file_argv)
        assert r_inline.exit_code == 0
        assert r_file.exit_code == 0
        assert r_file.output == r_inline.output
''',
    "click-group-fallback-routing": '''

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
        assert r1.output == r2.output == f"FALLBACK:[{token!r}]\\n"

    # Exact subcommand, aliases, and --help NEVER get hijacked by fallback
    assert runner.invoke(cli, ["status"]).output == "EXPLICIT_STATUS\\n"
    assert runner.invoke(cli, ["st"]).output == "EXPLICIT_STATUS\\n"
    assert runner.invoke(cli, ["stat"]).output == "EXPLICIT_STATUS\\n"
    help_res = runner.invoke(cli, ["--help"])
    assert help_res.exit_code == 0
    assert "status (st, stat)" in help_res.output
''',
    "click-duration-param-type": '''

def test_property_duration_algebraic_additivity_and_commutativity():
    """[REQ-02] [REQ-03] [REQ-08] Algebraic invariant: compound shorthand and ISO-8601 durations satisfy commutativity and additivity across 30 randomized combinations."""
    import datetime
    import random
    import click

    dur = click.Duration()
    rng = random.Random(2026)
    unit_scales = [("w", 604800), ("d", 86400), ("h", 3600), ("m", 60), ("s", 1)]

    for _ in range(30):
        chosen = rng.sample(unit_scales, k=rng.randint(2, 4))
        pairs = [(rng.randint(1, 15), sym, sec) for sym, sec in chosen]
        expected_secs = sum(val * sec for val, _, sec in pairs)
        fwd = "".join(f"{val}{sym}" for val, sym, _ in pairs)
        rev = "".join(f"{val}{sym}" for val, sym, _ in reversed(pairs))

        td_fwd = dur.convert(fwd, None, None)
        td_rev = dur.convert(rev, None, None)
        td_sec = dur.convert(f"{expected_secs}s", None, None)
        assert td_fwd == td_rev == td_sec == datetime.timedelta(seconds=expected_secs)

        # Additivity check against single-component sum
        piece_sum = sum(
            (dur.convert(f"{val}{sym}", None, None) for val, sym, _ in pairs),
            datetime.timedelta(),
        )
        assert td_fwd == piece_sum

        # ISO-8601 metamorphic equivalence for (h, m, s)
        h, m, s = rng.randint(1, 12), rng.randint(1, 59), rng.randint(1, 59)
        assert dur.convert(f"PT{h}H{m}M{s}S", None, None) == dur.convert(f"{h}h{m}m{s}s", None, None)
''',
    "click-declarative-option-panels": '''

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
''',
    "click-nushell-completion-backend": '''

def test_property_nushell_json_escaping_invariants(monkeypatch):
    """[REQ-02] [REQ-04] Property invariant: format_completion and complete always produce valid round-tripping JSON across 30 adversarial strings."""
    import json
    import random
    import click
    from click.shell_completion import CompletionItem, NushellComplete

    @click.command()
    def cli():
        pass

    comp = NushellComplete(cli, {}, "prog", "_PROG_COMPLETE")
    rng = random.Random(2026)
    alphabet = ["a", "b", "c", "X", "Z", "0", "9", '"', "'", "\\\\", "\\n", "\\t", "{", "}", "[", "]", ":", ",", " ", "é", "🚀", "—"]

    items = []
    for idx in range(30):
        val = "".join(rng.choice(alphabet) for _ in range(rng.randint(3, 18)))
        help_txt = (
            None
            if idx % 3 == 0
            else ("" if idx % 3 == 1 else "".join(rng.choice(alphabet) for _ in range(rng.randint(4, 20))))
        )
        item = CompletionItem(val, help=help_txt)
        items.append(item)
        parsed = json.loads(comp.format_completion(item))
        assert parsed["value"] == val
        if help_txt:
            assert parsed["description"] == help_txt
        else:
            assert "description" not in parsed

    monkeypatch.setattr(comp, "get_completion_args", lambda: ([], ""))
    monkeypatch.setattr(comp, "get_completions", lambda *a, **kw: items)
    arr = json.loads(comp.complete())
    assert len(arr) == len(items)
    assert [row["value"] for row in arr] == [i.value for i in items]
''',
    "click-terminal-standards": '''

def test_property_exhaustive_color_precedence_cartesian_truth_table(monkeypatch):
    """[REQ-01] [REQ-02] [REQ-03] [REQ-08] Exhaustive 972-state Cartesian truth table over (explicit_color x ctx_color x NO_COLOR x FORCE_COLOR x CLICOLOR x CLICOLOR_FORCE)."""
    import itertools
    import click
    from click.globals import resolve_color_default

    @click.command()
    def cli():
        pass

    explicit_vals = [None, True, False]
    ctx_vals = [None, True, False]
    no_color_vals = [None, "", "1"]
    force_color_vals = [None, "", "0", "1"]
    clicolor_vals = [None, "0", "1"]
    clicolor_force_vals = [None, "0", "1"]

    checked = 0
    for exp_c, ctx_c, nc, fc, cc, ccf in itertools.product(
        explicit_vals, ctx_vals, no_color_vals, force_color_vals, clicolor_vals, clicolor_force_vals
    ):
        for name, val in (
            ("NO_COLOR", nc),
            ("FORCE_COLOR", fc),
            ("CLICOLOR", cc),
            ("CLICOLOR_FORCE", ccf),
        ):
            if val is None:
                monkeypatch.delenv(name, raising=False)
            else:
                monkeypatch.setenv(name, val)

        # Independent formal specification oracle
        if exp_c is not None:
            expected = exp_c
        elif (fc not in (None, "", "0")) or (ccf not in (None, "", "0")):
            expected = True
        elif nc is not None:
            expected = False
        elif cc == "0":
            expected = False
        elif ctx_c is not None:
            expected = ctx_c
        else:
            expected = None

        with click.Context(cli, color=ctx_c):
            actual = resolve_color_default(exp_c)
            assert actual is expected, (
                f"Truth-table mismatch for exp={exp_c}, ctx={ctx_c}, "
                f"NO_COLOR={nc!r}, FORCE_COLOR={fc!r}, CLICOLOR={cc!r}, CLICOLOR_FORCE={ccf!r}: "
                f"expected={expected}, actual={actual}"
            )
        checked += 1

    assert checked == 972
''',
    "click-scripted-stdin-sessions": '''

def test_property_scripted_session_multiturn_and_eof_invariants():
    """[REQ-01] [REQ-02] [REQ-03] [REQ-04] [REQ-07] Property invariant: randomized multi-turn scripts execute in exact sequence and restore CliRunner streams cleanly."""
    import random
    import re
    import sys
    import click
    from click.testing import CliRunner

    runner = CliRunner()
    rng = random.Random(2026)
    orig_stdin, orig_stdout, orig_stderr = sys.stdin, sys.stdout, sys.stderr

    for trial in range(15):
        n_turns = rng.randint(2, 5)
        answers = [f"ans_{trial}_{k}_{rng.randint(10, 99)}" for k in range(n_turns)]

        @click.command()
        def wizard(n=n_turns):
            collected = []
            for idx in range(n):
                collected.append(click.prompt(f"Step-{idx}"))
            click.echo("JOINED=" + "|".join(collected))

        script = []
        for idx, ans in enumerate(answers):
            mode = (trial + idx) % 3
            if mode == 0:
                matcher = f"Step-{idx}:"
            elif mode == 1:
                matcher = re.compile(rf"Step-{idx}:\\s*$")
            else:
                target = f"Step-{idx}:"
                matcher = lambda out, t=target: t in out
            script.append((matcher, ans))

        res = runner.invoke(wizard, script=script)
        res.assert_exit_code(0).assert_output_contains("JOINED=" + "|".join(answers))
        assert sys.stdin is orig_stdin and sys.stdout is orig_stdout and sys.stderr is orig_stderr
''',
}
