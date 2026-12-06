"""Git worktree and patch manipulation utilities with strict LF enforcement."""

from __future__ import annotations

from .patch import (
    ChangedHunk,
    assert_lf_only,
    check_patch_applies,
    extract_changed_hunks,
    extract_changed_symbols,
    extract_unified_diff,
    normalize_lf_bytes,
    write_lf_text,
)
from .worktree import LFWorktree, resolve_commit_sha

__all__ = [
    "ChangedHunk",
    "LFWorktree",
    "assert_lf_only",
    "check_patch_applies",
    "extract_changed_hunks",
    "extract_changed_symbols",
    "extract_unified_diff",
    "normalize_lf_bytes",
    "resolve_commit_sha",
    "write_lf_text",
]
