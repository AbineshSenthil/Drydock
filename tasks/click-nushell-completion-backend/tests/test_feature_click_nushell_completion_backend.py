import json
import re
import pytest
from click.testing import CliRunner

def test_nushell_complete_registration_and_api(tmp_path):
    """[REQ-03] [REQ-08] Verify NushellComplete registration and availability in shell_completion."""
    import click
    from click.shell_completion import NushellComplete, _available_shells, get_completion_class

    assert 'nushell' in _available_shells
    assert _available_shells['nushell'] is NushellComplete
    assert get_completion_class('nushell') is NushellComplete

    @click.command(context_settings={})
    def cli():
        pass

    comp = NushellComplete(cli, {}, 'prog', '_PROG_COMPLETE')
    assert isinstance(comp, NushellComplete)
    assert hasattr(comp, 'source')
    assert hasattr(comp, 'format_completion')
    assert hasattr(comp, 'complete')
    assert hasattr(comp, 'get_completion_args')
    assert hasattr(comp, 'get_completions')

def test_nushell_complete_source(tmp_path):
    """[REQ-01] [REQ-03] [REQ-05] Verify NushellComplete.source() returns a valid script template."""
    import click
    from click.shell_completion import NushellComplete

    @click.command(context_settings={})
    def cli():
        pass

    comp = NushellComplete(cli, {}, 'prog', '_PROG_COMPLETE')
    script = comp.source()

    assert isinstance(script, str)
    assert '_PROG_COMPLETE' in script or '%(complete_var)s' in script
    assert 'commandline' in script
    assert 'COMP_WORDS' in script
    assert 'COMP_CWORD' in script
    assert 'completer' in script
    assert re.search(r"COMP_CWORD\s*=\s*0(?:\b|$)", script) is None
    assert re.search(r"\bcword\s*=\s*0(?:\b|$)", script) is None
    assert re.search(r"COMP_CWORD\s*=\s*(\$|[\(\[])", script) is not None
    assert isinstance(comp, NushellComplete)

def test_nushell_format_completion_with_help(tmp_path):
    """[REQ-02] [REQ-04] Verify format_completion includes description when help is present."""
    import click
    from click.shell_completion import NushellComplete, CompletionItem

    @click.command(context_settings={})
    def cli():
        pass

    comp = NushellComplete(cli, {}, 'prog', '_PROG_COMPLETE')
    item = CompletionItem('my-value', help='my help text')
    formatted_str = comp.format_completion(item)

    data = json.loads(formatted_str)
    assert data['value'] == 'my-value'
    assert data['description'] == 'my help text'
    assert isinstance(comp, NushellComplete)

def test_nushell_format_completion_without_help(tmp_path):
    """[REQ-02] [REQ-04] Verify format_completion omits description when help is None or empty."""
    import click
    from click.shell_completion import NushellComplete, CompletionItem

    @click.command(context_settings={})
    def cli():
        pass

    comp = NushellComplete(cli, {}, 'prog', '_PROG_COMPLETE')
    
    for empty_help in [None, '']:
        item = CompletionItem('my-value', help=empty_help)
        formatted_str = comp.format_completion(item)

        data = json.loads(formatted_str)
        assert data['value'] == 'my-value'
        assert 'description' not in data
        assert 'null' not in formatted_str.lower()
    assert isinstance(comp, NushellComplete)

def test_nushell_complete_method(tmp_path, monkeypatch):
    """[REQ-02] Verify complete() returns a JSON array of completion records."""
    import click
    from click.shell_completion import NushellComplete, CompletionItem

    @click.command(context_settings={})
    def cli():
        pass

    comp = NushellComplete(cli, {}, 'prog', '_PROG_COMPLETE')
    monkeypatch.setattr(comp, 'get_completion_args', lambda: (['prog', 'sub'], 'sub'))
    monkeypatch.setattr(comp, 'get_completions', lambda *a, **kw: [CompletionItem('item1', help='help1'), CompletionItem('item2')])

    result_json = comp.complete()
    data = json.loads(result_json)

    assert isinstance(data, list)
    assert len(data) == 2
    assert data[0]['value'] == 'item1'
    assert data[0]['description'] == 'help1'
    assert data[1]['value'] == 'item2'
    assert 'description' not in data[1]
    assert isinstance(comp, NushellComplete)

def test_nushell_complete_empty_returns_string(tmp_path, monkeypatch):
    """[REQ-02] Verify complete() returns string '[]' (not None) when no completions are found."""
    import click
    from click.shell_completion import NushellComplete, get_completion_class

    assert get_completion_class('nushell') is NushellComplete

    @click.command()
    def cli():
        pass

    comp = NushellComplete(cli, {}, 'prog', '_PROG_COMPLETE')
    monkeypatch.setattr(comp, 'get_completion_args', lambda: (['prog'], ''))
    monkeypatch.setattr(comp, 'get_completions', lambda *a, **kw: [])

    res = comp.complete()
    assert res == '[]'
    assert isinstance(res, str)
    assert isinstance(comp, NushellComplete)

def test_nushell_complete_empty_array_not_none(tmp_path, monkeypatch):
    """[REQ-02] Verify NushellComplete.complete returns '[]' strictly and not None when empty."""
    import click
    from click.shell_completion import NushellComplete

    @click.command()
    def cli():
        pass

    comp = NushellComplete(cli, {}, 'prog', '_PROG_COMPLETE')
    monkeypatch.setattr(comp, 'get_completion_args', lambda: (['prog'], ''))
    monkeypatch.setattr(comp, 'get_completions', lambda *a, **kw: [])

    res = comp.complete()
    assert res is not None
    assert res == '[]'
    assert isinstance(res, str)
    assert isinstance(comp, NushellComplete)

def test_nushell_get_completion_args(tmp_path, monkeypatch):
    """[REQ-05] Verify get_completion_args parses COMP_WORDS and COMP_CWORD correctly."""
    import click
    from click.shell_completion import NushellComplete

    @click.command(context_settings={})
    def cli():
        pass

    comp = NushellComplete(cli, {}, 'prog', '_PROG_COMPLETE')
    
    monkeypatch.setenv('COMP_WORDS', 'prog sub partial')
    monkeypatch.setenv('COMP_CWORD', '2')

    args, incomplete = comp.get_completion_args()
    assert args == ['sub']
    assert incomplete == 'partial'

    monkeypatch.setenv('COMP_WORDS', 'prog alpha beta')
    monkeypatch.setenv('COMP_CWORD', '1')
    args_mid, inc_mid = comp.get_completion_args()
    assert args_mid == []
    assert inc_mid == 'alpha'
    assert isinstance(comp, NushellComplete)

def test_nushell_get_completion_args_varied_inputs(tmp_path, monkeypatch):
    """[REQ-05] Verify get_completion_args with trailing space, empty buffer, and multi-word partials."""
    import click
    from click.shell_completion import NushellComplete

    @click.command()
    def cli():
        pass

    comp = NushellComplete(cli, {}, 'prog', '_PROG_COMPLETE')

    # Test multi-word partial
    monkeypatch.setenv('COMP_WORDS', 'prog sub1 sub2 pa')
    monkeypatch.setenv('COMP_CWORD', '3')
    args, incomplete = comp.get_completion_args()
    assert isinstance(comp, NushellComplete)
    assert args == ['sub1', 'sub2']
    assert incomplete == 'pa'

    # Test trailing space
    monkeypatch.setenv('COMP_WORDS', 'prog sub ')
    monkeypatch.setenv('COMP_CWORD', '2')
    args, incomplete = comp.get_completion_args()
    assert args == ['sub']
    assert incomplete == ''

def test_nushell_get_completions_exception_handling(tmp_path):
    """[REQ-06] Verify get_completions catches exceptions and returns an empty list."""
    import click
    from click.shell_completion import NushellComplete

    called = False

    def faulty_complete(ctx, param, incomplete):
        nonlocal called
        called = True
        raise RuntimeError("Completion engine crashed")

    @click.command(context_settings={})
    @click.argument('arg', shell_complete=faulty_complete)
    def cli(arg):
        pass

    comp = NushellComplete(cli, {}, 'prog', '_PROG_COMPLETE')
    res = comp.get_completions([], '')
    assert called is True
    assert res == []
    assert isinstance(comp, NushellComplete)

def test_nushell_backward_compatibility(tmp_path):
    """[REQ-07] Verify NushellComplete inherits from ShellComplete and preserves base behavior."""
    import click
    from click.shell_completion import BashComplete, ShellComplete, NushellComplete, get_completion_class

    @click.command(context_settings={})
    @click.option('--verbose', is_flag=True, help='Enable verbose output')
    def cli(verbose):
        pass

    nushell_comp = NushellComplete(cli, {}, 'prog', '_PROG_COMPLETE')
    assert isinstance(nushell_comp, ShellComplete)
    assert isinstance(nushell_comp, NushellComplete)
    assert get_completion_class('bash') is BashComplete
    assert get_completion_class('zsh') is not None
    assert get_completion_class('fish') is not None
    assert hasattr(nushell_comp, 'source')

    # Base ShellComplete.get_completions must remain untouched for existing backends
    import inspect
    assert BashComplete.get_completions is ShellComplete.get_completions
    assert NushellComplete.get_completions is not ShellComplete.get_completions
    base_src = inspect.getsource(ShellComplete.get_completions)
    assert "nushell" not in base_src.lower()
    assert ShellComplete.get_completions.__doc__ is not None

    bash_comp = BashComplete(cli, {}, 'prog', '_PROG_COMPLETE')
    bash_items = bash_comp.get_completions([], '--v')
    assert [i.value for i in bash_items] == ['--verbose']

    def exploding_complete(ctx, param, incomplete):
        raise RuntimeError("base shell_complete error")

    @click.command()
    @click.argument('item', shell_complete=exploding_complete)
    def faulty_cli(item):
        pass

    with pytest.raises(RuntimeError, match="base shell_complete error"):
        BashComplete(faulty_cli, {}, 'prog', '_PROG_COMPLETE').get_completions([], '')

def test_nushell_complete_string_return_type_and_value(tmp_path, monkeypatch):
    """[REQ-02] Verify NushellComplete.complete returns string '[]' on empty completions to prevent None type bugs."""
    import click
    from click.shell_completion import NushellComplete

    @click.command()
    @click.option('--foo')
    def cli(foo):
        pass

    comp = NushellComplete(cli, {}, 'prog', '_PROG_COMPLETE')
    monkeypatch.setattr(comp, 'get_completion_args', lambda: (['prog'], '--'))
    monkeypatch.setattr(comp, 'get_completions', lambda *a, **kw: [])

    res = comp.complete()
    assert res == '[]'
    assert res is not None
    assert isinstance(res, str)
    assert isinstance(comp, NushellComplete)

def test_nushell_complete_kill_mutant_return_none(tmp_path, monkeypatch):
    """[REQ-02] Kill mutant where complete() returns None instead of '[]'."""
    import click
    from click.shell_completion import NushellComplete

    @click.command()
    def cli():
        pass

    comp = NushellComplete(cli, {}, 'prog', '_PROG_COMPLETE')
    # Force empty completions
    monkeypatch.setattr(comp, 'get_completions', lambda *a, **kw: [])
    
    result = comp.complete()
    
    # The mutant changes '[]' to None. This assertion kills it.
    assert result == '[]', f"Expected '[]' but got {result!r}"
    assert isinstance(result, str)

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
    alphabet = ["a", "b", "c", "X", "Z", "0", "9", '"', "'", "\\", "\n", "\t", "{", "}", "[", "]", ":", ",", " ", "é", "🚀", "—"]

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
