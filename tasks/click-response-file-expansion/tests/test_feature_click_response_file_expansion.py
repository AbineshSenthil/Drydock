import pytest


def test_req_01_context_settings_and_prefix():
    """[REQ-01] Verify Context and Command context settings for response files."""
    import click

    @click.command(
        context_settings={
            "enable_response_files": True,
            "response_file_prefix": "@@",
            "max_response_file_depth": 3,
        }
    )
    def cli(val):
        pass

    ctx = cli.make_context("", [])
    assert ctx.enable_response_files is True
    assert ctx.response_file_prefix == "@@"
    assert ctx.max_response_file_depth == 3
    assert cli.context_settings["enable_response_files"] is True


def test_req_02_shell_style_quoting(tmp_path, monkeypatch):
    """[REQ-02] Verify shell-style quoting in response files via expand_response_files."""
    import click

    monkeypatch.chdir(tmp_path)

    f = tmp_path / "args.txt"
    f.write_text('arg1 "arg two" \'arg three\'')

    @click.command()
    def cli():
        pass

    ctx = click.Context(cli, enable_response_files=True)
    assert ctx.enable_response_files is True

    expanded = ctx.expand_response_files(["@args.txt"])
    assert expanded == ["arg1", "arg two", "arg three"]


def test_req_03_token_stream_insertion_order(tmp_path, monkeypatch):
    """[REQ-03] Verify expanded response file tokens are inserted in-place."""
    import click
    from click.testing import CliRunner

    monkeypatch.chdir(tmp_path)

    f = tmp_path / "opts.txt"
    f.write_text("--val=hello")

    @click.command(context_settings={"enable_response_files": True})
    @click.option("--val")
    @click.argument("extra")
    def cli(val, extra):
        click.echo(f"val={val}, extra={extra}")

    ctx = click.Context(cli, enable_response_files=True)
    assert ctx.enable_response_files is True

    runner = CliRunner()
    result = runner.invoke(cli, ["@opts.txt", "trailing"])
    assert result.exit_code == 0
    assert "val=hello" in result.output
    assert "extra=trailing" in result.output


def test_req_04_recursion_depth_protection(tmp_path, monkeypatch):
    """[REQ-04] Verify recursion depth limit raises UsageError."""
    import click

    monkeypatch.chdir(tmp_path)

    f1 = tmp_path / "f1.txt"
    f1.write_text("@f2.txt")
    f2 = tmp_path / "f2.txt"
    f2.write_text("@f1.txt")

    @click.command()
    def cli():
        pass

    ctx = click.Context(cli, enable_response_files=True, max_response_file_depth=2)
    assert ctx.max_response_file_depth == 2

    with pytest.raises(click.UsageError) as exc_info:
        ctx.expand_response_files(["@f1.txt"])
    assert "recursion" in str(exc_info.value).lower() or "depth" in str(exc_info.value).lower()


def test_req_05_option_termination_marker(tmp_path, monkeypatch):
    """[REQ-05] Verify -- disables response file expansion for subsequent tokens."""
    import click
    from click.testing import CliRunner

    monkeypatch.chdir(tmp_path)

    f = tmp_path / "args.txt"
    f.write_text("should_not_expand")

    @click.command(context_settings={"enable_response_files": True})
    @click.argument("args", nargs=-1)
    def cli(args):
        click.echo(f"args={args}")

    ctx = click.Context(cli, enable_response_files=True)
    assert ctx.enable_response_files is True

    runner = CliRunner()
    result = runner.invoke(cli, ["--", "@args.txt"])
    assert result.exit_code == 0
    assert "@args.txt" in result.output


def test_req_06_file_error_handling():
    """[REQ-06] Verify non-existent response file raises UsageError."""
    import click

    @click.command()
    def cli():
        pass

    ctx = click.Context(cli, enable_response_files=True)
    assert ctx.enable_response_files is True

    with pytest.raises(click.UsageError) as exc_info:
        ctx.expand_response_files(["@nonexistent_file_abc123.txt"])
    assert "nonexistent_file_abc123.txt" in str(exc_info.value) or "read" in str(exc_info.value).lower()


def test_req_07_comment_stripping(tmp_path, monkeypatch):
    """[REQ-07] Verify lines starting with # are stripped."""
    import click

    monkeypatch.chdir(tmp_path)

    f = tmp_path / "config.txt"
    f.write_text("# This is a comment\narg1\n  # indented comment\narg2")

    @click.command()
    def cli():
        pass

    ctx = click.Context(cli, enable_response_files=True)
    assert ctx.enable_response_files is True

    expanded = ctx.expand_response_files(["@config.txt"])
    assert expanded == ["arg1", "arg2"]


def test_req_08_backward_compatibility():
    """[REQ-08] Verify response file expansion is disabled by default."""
    import click
    from click.testing import CliRunner

    @click.command()
    @click.argument("val")
    def cli(val):
        click.echo(f"val={val}")

    ctx = click.Context(cli)
    assert ctx.enable_response_files is False
    assert ctx.expand_response_files(["@literal"]) == ["@literal"]

    runner = CliRunner()
    result = runner.invoke(cli, ["@literal"])
    assert result.exit_code == 0
    assert "val=@literal" in result.output


def test_req_return_list_and_parser_no_context():
    """[REQ-01] Verify expand_response_files returns a list and parser works when ctx is None."""
    import click
    from click.parser import _OptionParser

    @click.command()
    def cli():
        pass

    ctx = click.Context(cli, enable_response_files=True)
    res = ctx.expand_response_files(["plain_arg"])
    assert isinstance(res, list)
    assert res == ["plain_arg"]

    parser = _OptionParser(cli)
    parser.ctx = None
    _, args, _ = parser.parse_args(["@file.txt"])
    assert "@file.txt" in args


def test_req_recursion_depth_exact_boundary(tmp_path, monkeypatch):
    """[REQ-04] Verify exact boundary of max_response_file_depth."""
    import click

    monkeypatch.chdir(tmp_path)
    f1 = tmp_path / "f1.txt"
    f1.write_text("@f2.txt")
    f2 = tmp_path / "f2.txt"
    f2.write_text("arg")

    @click.command()
    def cli():
        pass

    ctx = click.Context(cli, enable_response_files=True, max_response_file_depth=2)
    expanded = ctx.expand_response_files(["@f1.txt"])
    assert expanded == ["arg"]


def test_req_utf8_encoding_open(tmp_path, monkeypatch):
    """[REQ-02] Verify response files are decoded explicitly as UTF-8 even under an ASCII default locale."""
    import builtins
    import io
    import click

    monkeypatch.chdir(tmp_path)
    payload = "café_ñ_🚀"
    f = tmp_path / "utf8.txt"
    f.write_text(payload, encoding="utf-8")

    @click.command()
    def cli():
        pass

    real_open = builtins.open

    def _ascii_default_open(file, mode="r", buffering=-1, encoding=None, *args, **kwargs):
        if "b" not in mode and encoding is None:
            encoding = "ascii"
        return real_open(file, mode, buffering, encoding, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", _ascii_default_open)
    monkeypatch.setattr(io, "open", _ascii_default_open)

    ctx = click.Context(cli, enable_response_files=True)
    expanded = ctx.expand_response_files(["@utf8.txt"])
    assert expanded == [payload]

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
            f"# generated trial {idx}\n--tag {shlex.quote(t1)}\n  # comment\n--tag {shlex.quote(t2)}\n",
            encoding="utf-8",
        )
        file_argv = [f"@{rf.name}", "--", *pos, "@literal_after_dash"]
        r_inline = runner.invoke(cli, inline_argv)
        r_file = runner.invoke(cli, file_argv)
        assert r_inline.exit_code == 0
        assert r_file.exit_code == 0
        assert r_file.output == r_inline.output
