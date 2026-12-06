import pytest


def test_cli_runner_invoke_script_parameter():
    """[REQ-01] Verify CliRunner.invoke accepts optional script parameter and Result has assertion methods."""
    from click.testing import CliRunner
    import click

    @click.command()
    def cli():
        click.echo("Hello")

    runner = CliRunner()
    result = runner.invoke(cli, script=[("Hello", "World")])
    assert result.exit_code == 0
    assert hasattr(result, "assert_output_contains")
    assert hasattr(result, "assert_exit_code")
    assert hasattr(result, "assert_output_matches")


def test_dynamic_scripted_stdin_interception():
    """[REQ-02] Verify script intercepts output and writes responses dynamically."""
    from click.testing import CliRunner
    import click

    @click.command()
    def cli():
        name = click.prompt("Your name")
        age = click.prompt("Your age", type=int)
        click.echo(f"Name: {name}, Age: {age}")

    runner = CliRunner()
    script = [
        ("Your name", "Alice"),
        ("Your age", "30"),
    ]
    result = runner.invoke(cli, script=script)
    assert result.exit_code == 0
    result.assert_output_contains("Name: Alice, Age: 30")


def test_unmatched_script_prompt_error_handling():
    """[REQ-03] Verify RuntimeError is raised if scripted prompts remain unmatched."""
    from click.testing import CliRunner
    import click

    @click.command()
    def cli():
        click.echo("Done")

    runner = CliRunner()
    script = [
        ("Prompt not appearing", "Response"),
    ]
    with pytest.raises(RuntimeError) as exc_info:
        runner.invoke(cli, script=script)
    assert "prompt not appearing" in str(exc_info.value).lower()
    assert "done" in str(exc_info.value).lower()


def test_result_assert_output_contains():
    """[REQ-04] Verify Result.assert_output_contains checks substring and returns self for fluent chaining."""
    from click.testing import CliRunner
    import click

    @click.command()
    def cli():
        click.echo("Welcome to Click testing harness")

    runner = CliRunner()
    result = runner.invoke(cli)
    res_chain = result.assert_output_contains("Click testing")
    assert res_chain is result

    with pytest.raises(AssertionError):
        result.assert_output_contains("NonexistentString")


def test_result_assert_exit_code():
    """[REQ-05] Verify Result.assert_exit_code checks exit code and returns self."""
    from click.testing import CliRunner
    import click

    @click.command()
    def cli():
        import sys
        sys.exit(5)

    runner = CliRunner()
    result = runner.invoke(cli)
    res_chain = result.assert_exit_code(5)
    assert res_chain is result

    with pytest.raises(AssertionError):
        result.assert_exit_code(0)


def test_stream_ownership_invariants():
    """[REQ-06] Verify stream ownership invariants under script execution."""
    from click.testing import CliRunner
    import click

    @click.command()
    def cli():
        val = click.prompt("Input value")
        click.echo(f"Got {val}")

    runner = CliRunner()
    result = runner.invoke(cli, script=[("Input value", "test_val")])
    assert result.exit_code == 0
    result.assert_output_contains("Got test_val")


def test_tty_mode_integration():
    """[REQ-07] Verify scripted prompt matching works in simulated TTY mode (isatty=True) and defaults to False."""
    import sys

    import click
    from click.testing import CliRunner

    @click.command()
    def cli():
        click.echo(f"TTY={sys.stdin.isatty()},{sys.stdout.isatty()},{sys.stderr.isatty()}")
        val = click.prompt("Enter data")
        click.echo(f"Data: {val}")

    runner = CliRunner()
    result = runner.invoke(cli, isatty=True, script=[("Enter data", "tty_input\n")])
    assert result.exit_code == 0
    result.assert_exit_code(0)
    result.assert_output_contains("TTY=True,True,True")
    result.assert_output_contains("Data: tty_input")

    # Default isatty=False returns False on streams
    res_non_tty = runner.invoke(cli, input="plain\n")
    assert res_non_tty.exit_code == 0
    res_non_tty.assert_exit_code(0)
    res_non_tty.assert_output_contains("TTY=False,False,False")


def test_backward_compatibility():
    """[REQ-08] Verify backward compatibility when script parameter is omitted or input= is used."""
    from click.testing import CliRunner
    import click

    @click.command()
    def cli():
        val = click.prompt("Enter prompt")
        click.echo(f"Echo: {val}")

    runner = CliRunner()
    result = runner.invoke(cli, input="old_input\n")
    assert result.exit_code == 0
    result.assert_output_contains("Echo: old_input")

    result2 = runner.invoke(cli, input="other\n")
    assert result2.exit_code == 0


def test_result_assert_output_matches():
    """[REQ-04] Verify Result.assert_output_matches validates regular expressions and supports chaining."""
    from click.testing import CliRunner
    import click

    @click.command()
    def cli():
        click.echo("User ID: 12345")

    runner = CliRunner()
    result = runner.invoke(cli)
    res_chain = result.assert_output_matches(r"User ID:\s+\d+")
    assert res_chain is result

    with pytest.raises(AssertionError):
        result.assert_output_matches(r"Admin ID:\s+\d+")


def test_scripted_stream_advanced_coverage():
    """[REQ-06] Advanced verification of script streams, regex patterns, and stream mixer writing."""
    from click.testing import CliRunner
    import re
    import click

    @click.command()
    def cli():
        x = click.prompt("Number")
        click.echo(f"Num={x}")

    runner = CliRunner()
    result = runner.invoke(cli, script=[(re.compile(r"Number"), "42")])
    assert result.exit_code == 0
    result.assert_output_contains("Num=42")
    result.assert_exit_code(0)


def test_callable_matcher_and_stderr_prompt():
    """[REQ-01] [REQ-02] Verify callable matcher predicates, stderr prompts, and newline handling."""
    import click
    from click.testing import CliRunner

    @click.command()
    def cli():
        click.echo("Proceed?", err=True)
        ans = click.prompt("Answer")
        click.echo(f"ANS={ans}")

    runner = CliRunner()
    result = runner.invoke(
        cli,
        script=[
            (lambda out: "Proceed?" in out and "Answer" in out, "yes_value\n"),
        ],
    )
    result.assert_exit_code(0).assert_output_contains("ANS=yes_value")


def test_scripted_binary_stream_io_methods():
    """[REQ-06] Verify scripted stdin supports readable, read, read1, readline, readlines, stderr flush, and fallback reads."""
    import sys

    import click
    from click.testing import CliRunner

    @click.command()
    def cli():
        buf = sys.stdin.buffer
        assert buf.readable() is True
        # BytesIOCopy.write returns exact byte count written
        assert sys.stdout.buffer.write(b"HDR:") == 4
        # Before any prompt matches, reads fall back to base input=
        assert buf.readline() == b"fallback_line\n"
        assert buf.read(4) == b"rest"
        assert buf.read() == b""

        # Trigger P1 -> test read(0), partial read(size), read1(size), readline(0), readline(size), rest of line
        click.echo("P1:", nl=False)
        sys.stdout.flush()
        assert buf.read(0) == b""
        assert buf.readline(0) == b""
        assert buf.read(3) == b"hel"
        assert buf.read1(2) == b"lo"
        assert buf.readline(3) == b"_wo"
        assert buf.readline() == b"rld\n"

        # Trigger P2 via UNFLUSHED stderr -> forces _check_script() to flush sys.stderr
        sys.stderr.write("P2_ERR:")
        assert buf.read() == b"full_body\n"

        # Trigger P3 with leading newline (idx == 0) -> tests idx >= 0 and end = idx + 1
        click.echo("P3:", nl=False)
        sys.stdout.flush()
        assert buf.readline() == b"\n"
        assert buf.readline() == b"after\n"

        # Trigger P4 with CR-terminated response (no \n in pending_bytes) -> tests readline(size) fallback branch
        click.echo("P4:", nl=False)
        sys.stdout.flush()
        assert buf.readline(0) == b""
        assert buf.readline(2) == b"ab"
        assert buf.read() == b"cd\r"

        # Trigger P5 -> test readlines / __iter__
        click.echo("P5:", nl=False)
        sys.stdout.flush()
        assert buf.readlines() == [b"last\n"]
        click.echo("STREAM_OK")

    runner = CliRunner()
    res = runner.invoke(
        cli,
        input=b"fallback_line\nrest",
        script=[
            ("P1:", "hello_world"),
            ("P2_ERR:", "full_body"),
            ("P3:", "\nafter"),
            ("P4:", "abcd\r"),
            ("P5:", "last"),
        ],
    )
    res.assert_exit_code(0).assert_output_contains("STREAM_OK")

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
                matcher = re.compile(rf"Step-{idx}:\s*$")
            else:
                target = f"Step-{idx}:"
                matcher = lambda out, t=target: t in out
            script.append((matcher, ans))

        res = runner.invoke(wizard, script=script)
        res.assert_exit_code(0).assert_output_contains("JOINED=" + "|".join(answers))
        assert sys.stdin is orig_stdin and sys.stdout is orig_stdout and sys.stderr is orig_stderr
