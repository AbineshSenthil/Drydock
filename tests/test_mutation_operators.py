"""Phase 4 tests: 8-operator diff-scoped AST mutation engine and equivalent-mutant pruning."""

from __future__ import annotations

from taskforge.validation.mutation import (
    generate_mutants_for_source,
    stratified_cap_mutants,
)

SAMPLE_MODULE = '''"""Module docstring that must be skipped."""
from __future__ import annotations
import typing as t

if t.TYPE_CHECKING:
    x: int = 10

def compute_discount(amount: int, threshold: int = 100, strict: bool = True) -> int:
    """Docstring skipped."""
    if amount < 0:
        raise ValueError("negative")
    if amount >= threshold and strict:
        return helper(amount, cap=50)
    return amount

def helper(val: int, cap: int = 10) -> int:
    return val if val <= cap else cap

class Demo:
    def __repr__(self) -> str:
        return "Demo()" if True else "Other()"
'''


def test_all_eight_ast_mutation_operators_fire_and_heuristics_prune() -> None:
    lines = set(range(1, len(SAMPLE_MODULE.splitlines()) + 1))
    candidates, equiv_skipped = generate_mutants_for_source(
        file_path="src/click/demo.py",
        source_code=SAMPLE_MODULE,
        target_lines=lines,
    )
    operators_seen = {c.operator for c in candidates}
    expected_ops = {
        "COMP_OP_FLIP",
        "BOOL_OP_SWAP",
        "BRANCH_NEGATE",
        "RETURN_MUTATE",
        "RAISE_SUPPRESS",
        "BOUNDARY_SHIFT",
        "DEFAULT_MUTATE",
        "CALL_ARG_DROP",
    }
    assert expected_ops.issubset(operators_seen), f"Missing operators: {expected_ops - operators_seen}"
    assert equiv_skipped > 0

    # Ensure TYPE_CHECKING and __repr__ lines were never mutated
    mutated_lines = {c.line_number for c in candidates}
    assert 6 not in mutated_lines  # inside TYPE_CHECKING
    assert 21 not in mutated_lines  # inside __repr__


def test_stratified_cap_preserves_operator_diversity() -> None:
    lines = set(range(1, len(SAMPLE_MODULE.splitlines()) + 1))
    candidates, _ = generate_mutants_for_source(
        file_path="src/click/demo.py",
        source_code=SAMPLE_MODULE,
        target_lines=lines,
    )
    capped = stratified_cap_mutants(candidates, max_mutants=8)
    assert len(capped) == 8
    # Stratified round-robin should include multiple distinct operator families
    assert len({c.operator for c in capped}) >= 6
