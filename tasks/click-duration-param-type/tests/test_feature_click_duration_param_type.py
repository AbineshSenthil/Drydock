import pytest
from datetime import timedelta

def test_duration_constructor_and_info_dict():
    """[REQ-01] [REQ-07] Verify Duration constructor parameters and to_info_dict serialization."""
    import click
    
    # Test with string inputs
    dur = click.Duration(min='1s', max='1h', units=['s', 'm', 'h'])
    info = dur.to_info_dict()
    
    assert info['name'] == 'duration'
    # The implementation likely converts these to timedelta internally
    assert info['min'] == timedelta(seconds=1)
    assert info['max'] == timedelta(hours=1)
    assert info['units'] == ['s', 'm', 'h']
    
    # Test default state
    dur_default = click.Duration()
    info_default = dur_default.to_info_dict()
    assert 'min' not in info_default
    assert 'max' not in info_default
    assert 'units' not in info_default

def test_duration_iso8601_parsing():
    """[REQ-02] Verify ISO-8601 duration string parsing."""
    import click
    
    dur = click.Duration()
    result = dur.convert('PT1H30M', None, None)
    assert result == timedelta(hours=1, minutes=30)

def test_duration_shorthand_parsing():
    """[REQ-03] Verify shorthand relative duration parsing."""
    import click
    
    dur = click.Duration()
    assert dur.convert('10s', None, None) == timedelta(seconds=10)
    assert dur.convert('5m', None, None) == timedelta(minutes=5)
    assert dur.convert('2h', None, None) == timedelta(hours=2)
    assert dur.convert('3d', None, None) == timedelta(days=3)
    assert dur.convert('1w', None, None) == timedelta(weeks=1)
    assert dur.convert('2d10h', None, None) == timedelta(days=2, hours=10)

def test_duration_fractional_units():
    """[REQ-08] Verify fractional unit support."""
    import click
    
    dur = click.Duration()
    assert dur.convert('1.5h', None, None) == timedelta(hours=1, minutes=30)
    assert dur.convert('0.5m', None, None) == timedelta(seconds=30)

def test_duration_range_validation():
    """[REQ-04] Verify range validation raises BadParameter."""
    import click
    
    dur = click.Duration(min='1h')
    with pytest.raises(click.BadParameter) as exc:
        dur.convert('30m', None, None)
    # Check that the error message contains the boundary info
    assert 'range' in str(exc.value).lower()

def test_duration_shell_completion():
    """[REQ-05] Verify shell_complete provides suggestions."""
    import click
    
    dur = click.Duration()
    completions = dur.shell_complete(None, None, '')
    suggestions = [c.value for c in completions]
    assert '10s' in suggestions
    assert '1m' in suggestions
    assert '1h' in suggestions

def test_duration_cli_integration():
    """[REQ-03] [REQ-04] Verify integration with click.command."""
    import click
    from click.testing import CliRunner
    
    @click.command()
    @click.option('--timeout', type=click.Duration())
    def cli(timeout):
        click.echo(timeout.total_seconds())
        
    runner = CliRunner()
    result = runner.invoke(cli, ['--timeout', '1m'])
    assert result.exit_code == 0
    assert result.output.strip() == '60.0'
    
    result_err = runner.invoke(cli, ['--timeout', 'invalid'])
    assert result_err.exit_code == 2
    assert 'invalid' in result_err.output.lower()

def test_duration_type_conversion():
    """[REQ-06] Verify convert_type handles timedelta correctly."""
    import click
    
    # Ensure that passing timedelta as a type returns a Duration instance
    param_type = click.types.convert_type(timedelta)
    assert isinstance(param_type, click.Duration)

def test_duration_invalid_format():
    """[REQ-04] Verify error handling for malformed strings."""
    import click
    
    dur = click.Duration()
    with pytest.raises(click.BadParameter):
        dur.convert('not-a-duration', None, None)

def test_duration_unit_restriction():
    """[REQ-01] Verify unit restriction logic."""
    import click
    
    dur = click.Duration(units=['s'])
    # Should pass
    assert dur.convert('10s', None, None) == timedelta(seconds=10)
    # Should fail because 'm' is not in allowed units
    with pytest.raises(click.BadParameter):
        dur.convert('1m', None, None)

def test_duration_already_timedelta():
    """[REQ-06] Verify that if value is already a timedelta, it is returned as-is."""
    import click
    
    dur = click.Duration()
    val = timedelta(minutes=5)
    assert dur.convert(val, None, None) == val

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
