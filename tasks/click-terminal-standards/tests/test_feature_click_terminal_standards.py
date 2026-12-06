"""Acceptance tests for terminal color standards, ProgressBar throughput metrics, and prompt retry limits."""

from __future__ import annotations

import inspect
import time

import click
from click.testing import CliRunner


def _clear_color_env(monkeypatch) -> None:
    for var in ("NO_COLOR", "FORCE_COLOR", "CLICOLOR", "CLICOLOR_FORCE"):
        monkeypatch.delenv(var, raising=False)


def test_req_01_02_03_resolve_color_default_precedence(monkeypatch):
    """[REQ-01] [REQ-02] [REQ-03] Verify NO_COLOR, FORCE_COLOR, CLICOLOR_FORCE, and CLICOLOR precedence."""
    from click.globals import resolve_color_default

    _clear_color_env(monkeypatch)

    # Explicit bool always wins over env vars
    monkeypatch.setenv("NO_COLOR", "1")
    assert resolve_color_default(True) is True
    assert resolve_color_default(False) is False
    assert resolve_color_default(None) is False

    # Empty NO_COLOR presence also disables color
    monkeypatch.setenv("NO_COLOR", "")
    assert resolve_color_default(None) is False

    # FORCE_COLOR overrides NO_COLOR when non-empty and non-zero
    monkeypatch.setenv("FORCE_COLOR", "1")
    assert resolve_color_default(None) is True

    # FORCE_COLOR="0" or "" does NOT force color over NO_COLOR
    monkeypatch.setenv("FORCE_COLOR", "0")
    assert resolve_color_default(None) is False
    monkeypatch.setenv("FORCE_COLOR", "")
    assert resolve_color_default(None) is False
    monkeypatch.delenv("FORCE_COLOR")

    # CLICOLOR_FORCE overrides NO_COLOR when non-empty and non-zero
    monkeypatch.setenv("CLICOLOR_FORCE", "1")
    assert resolve_color_default(None) is True
    monkeypatch.setenv("CLICOLOR_FORCE", "0")
    assert resolve_color_default(None) is False

    # CLICOLOR="0" disables color; CLICOLOR="1" falls through to context/None
    _clear_color_env(monkeypatch)
    monkeypatch.setenv("CLICOLOR", "0")
    assert resolve_color_default(None) is False
    monkeypatch.setenv("CLICOLOR", "1")
    assert resolve_color_default(None) is None


def test_req_01_08_resolve_color_context_fallback(monkeypatch):
    """[REQ-01] [REQ-08] Verify active Context.color fallback when no color env vars are set."""
    from click.globals import resolve_color_default

    _clear_color_env(monkeypatch)
    assert resolve_color_default(None) is None

    @click.command()
    def cli():
        pass

    with click.Context(cli, color=True):
        assert resolve_color_default(None) is True
        monkeypatch.setenv("NO_COLOR", "1")
        assert resolve_color_default(None) is False
        monkeypatch.delenv("NO_COLOR")

    with click.Context(cli, color=None):
        assert resolve_color_default(None) is None


def test_req_04_05_06_progressbar_throughput_and_zero_safety(monkeypatch):
    """[REQ-04] [REQ-05] [REQ-06] Verify ProgressBar speed, format_speed, show_throughput, and zero-division safety."""
    from click._termui_impl import ProgressBar

    pb = ProgressBar(
        iterable=None,
        length=100,
        show_pos=True,
        show_percent=False,
        show_eta=False,
        show_throughput=True,
        item_show_func=lambda _item: "ITEM",
        bar_template="%(label)s  [%(bar)s]  %(info)s",
    )
    assert pb.show_throughput is True

    # Zero items processed -> speed 0.0, format_speed "", no extra blank info separator
    pb.pos = 0
    assert pb.speed == 0.0
    assert pb.format_speed() == ""
    zero_line = pb.format_progress_line()
    assert "it/s" not in zero_line
    assert "0/100  ITEM" in zero_line
    assert "0/100    ITEM" not in zero_line

    # Exact elapsed == 0.0 -> speed 0.0 (no ZeroDivisionError)
    monkeypatch.setattr(time, "time", lambda: 1000.0)
    pb.pos = 5
    pb.start = 1000.0
    assert pb.speed == 0.0
    assert pb.format_speed() == ""

    # Sub-1s elapsed AND pos == 1 -> positive speed (> 0), kills boundary shifts on 0->1
    pb.pos = 1
    pb.start = 999.5
    assert pb.speed == 2.0
    assert pb.format_speed() == "2.0 it/s"

    # Sub-1.0 speed (0 < speed < 1) -> still rendered in format_progress_line (kills speed > 1)
    pb.pos = 1
    pb.start = 998.0
    assert pb.speed == 0.5
    assert pb.format_speed() == "0.5 it/s"
    line = pb.format_progress_line()
    assert "0.5 it/s" in line

    # Also verify click.progressbar() forwards show_throughput
    with click.progressbar(length=10, show_throughput=True) as bar:
        assert bar.show_throughput is True
        bar.start = 999.0
        bar.pos = 5
        assert "5.0 it/s" in bar.format_progress_line()


def test_req_07_prompt_max_retries_validation_errors():
    """[REQ-07] Verify prompt max_retries aborts after consecutive invalid inputs and succeeds within limit."""

    @click.command()
    def cmd_one():
        val = click.prompt("Number", type=int, max_retries=1)
        click.echo(f"OK={val}")

    @click.command()
    def cmd_two():
        val = click.prompt("Number", type=int, max_retries=2)
        click.echo(f"OK={val}")

    runner = CliRunner()

    # max_retries=1: 1 invalid input aborts even though a valid value follows in stdin
    r_fail1 = runner.invoke(cmd_one, input="bad\n42\n")
    assert r_fail1.exit_code != 0
    assert "OK=42" not in r_fail1.output
    assert "aborted" in r_fail1.output.lower()

    # max_retries=1: valid on 1st try succeeds
    r_ok1 = runner.invoke(cmd_one, input="42\n")
    assert r_ok1.exit_code == 0
    assert "OK=42" in r_ok1.output

    # max_retries=2: 1 invalid + 1 valid succeeds
    r_ok2 = runner.invoke(cmd_two, input="bad\n99\n")
    assert r_ok2.exit_code == 0
    assert "OK=99" in r_ok2.output

    # max_retries=2: 2 invalid inputs aborts even though a valid value follows in stdin
    r_fail2 = runner.invoke(cmd_two, input="bad1\nbad2\n99\n")
    assert r_fail2.exit_code != 0
    assert "OK=99" not in r_fail2.output
    assert "aborted" in r_fail2.output.lower()


def test_req_07_prompt_max_retries_confirmation_mismatch():
    """[REQ-07] Verify prompt max_retries also counts confirmation_prompt mismatches before aborting."""

    @click.command()
    def cmd_confirm():
        val = click.prompt("Secret", confirmation_prompt=True, max_retries=2)
        click.echo(f"SECRET={val}")

    runner = CliRunner()

    # 1 mismatch then 1 matching pair succeeds
    r_ok = runner.invoke(cmd_confirm, input="abc\nxyz\ngood\ngood\n")
    assert r_ok.exit_code == 0
    assert "SECRET=good" in r_ok.output

    # 2 consecutive mismatches aborts even though matching pair follows in stdin
    r_fail = runner.invoke(cmd_confirm, input="a\nb\nc\nd\ngood\ngood\n")
    assert r_fail.exit_code != 0
    assert "SECRET=good" not in r_fail.output
    assert "aborted" in r_fail.output.lower()


def test_req_08_backward_compatibility(monkeypatch):
    """[REQ-08] Verify default show_throughput=False, prompt without max_retries, and API signatures."""
    from click._termui_impl import ProgressBar

    _clear_color_env(monkeypatch)
    sig = inspect.signature(click.prompt)
    assert "max_retries" in sig.parameters
    assert sig.parameters["max_retries"].default is None

    pb = ProgressBar(
        iterable=None,
        length=10,
        bar_template="%(label)s  [%(bar)s]  %(info)s",
    )
    assert pb.show_throughput is False
    pb.start = time.time() - 1.0
    pb.pos = 5
    assert "it/s" not in pb.format_progress_line()

    @click.command()
    def cmd_default():
        val = click.prompt("Num", type=int)
        click.echo(f"VAL={val}")

    runner = CliRunner()
    res = runner.invoke(cmd_default, input="bad1\nbad2\nbad3\n7\n")
    assert res.exit_code == 0
    assert "VAL=7" in res.output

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
