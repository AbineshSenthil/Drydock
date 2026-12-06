"""Phase 1 tests: LFWorktree, commit dereferencing, and LF-enforced patch extraction."""

from __future__ import annotations

from pathlib import Path

import pytest

from taskforge.git_ops.patch import (
    apply_patch,
    assert_lf_only,
    check_patch_applies,
    extract_changed_hunks,
    extract_changed_symbols,
    extract_unified_diff,
    write_lf_text,
)
from taskforge.git_ops.worktree import GitError, LFWorktree, resolve_commit_sha


def test_resolve_annotated_tag_to_commit_sha(click_repo_path: Path, click_base_commit: str) -> None:
    sha = resolve_commit_sha(click_repo_path, "8.5.1")
    assert sha == click_base_commit
    # Must NOT return the annotated tag object SHA
    assert sha != "57292a92a56908efe3fd1e5bfaaea4a658181aa8"


def test_lf_worktree_forces_lf_and_cleans_up(click_repo_path: Path, click_base_commit: str) -> None:
    captured_path: Path | None = None
    with LFWorktree(click_repo_path, "8.5.1") as wt:
        captured_path = wt
        assert resolve_commit_sha(wt, "HEAD") == click_base_commit
        for py in (wt / "src" / "click").glob("*.py"):
            assert assert_lf_only(py), f"CRLF detected in {py.name}"

        target = wt / "src" / "click" / "types.py"
        original = target.read_text(encoding="utf-8")
        write_lf_text(target, original + "\ndef _taskforge_lf_probe() -> int:\n    return 1\n")

        diff = extract_unified_diff(wt, click_base_commit, allowed_prefixes=("src/click/",))
        assert "\r\n" not in diff
        assert "src/click/types.py" in diff

        hunks = extract_changed_hunks(diff)
        assert len(hunks) == 1
        assert hunks[0].file_path == "src/click/types.py"
        assert len(hunks[0].added_lines) >= 2

        symbols = extract_changed_symbols(wt, diff)
        assert "src/click/types.py::_taskforge_lf_probe" in symbols

    assert captured_path is not None
    assert not captured_path.exists()


def test_extract_unified_diff_rejects_disallowed_paths(
    click_repo_path: Path, click_base_commit: str
) -> None:
    with LFWorktree(click_repo_path, click_base_commit) as wt:
        bad_file = wt / "tests" / "test_tamper.py"
        write_lf_text(bad_file, "def test_bad(): assert True\n")
        with pytest.raises(GitError, match="Disallowed file modification"):
            extract_unified_diff(wt, click_base_commit, allowed_prefixes=("src/click/",))


def test_apply_patch_roundtrip_on_fresh_worktree(
    click_repo_path: Path, click_base_commit: str
) -> None:
    with LFWorktree(click_repo_path, click_base_commit) as wt1:
        target = wt1 / "src" / "click" / "exceptions.py"
        orig = target.read_text(encoding="utf-8")
        write_lf_text(target, orig + "\n_TASKFORGE_SENTINEL = 1\n")
        patch = extract_unified_diff(wt1, click_base_commit, allowed_prefixes=("src/click/",))

    with LFWorktree(click_repo_path, click_base_commit) as wt2:
        ok, err = check_patch_applies(wt2, patch)
        assert ok is True
        assert err == ""
        apply_patch(wt2, patch)
        assert "_TASKFORGE_SENTINEL = 1" in (wt2 / "src" / "click" / "exceptions.py").read_text(
            encoding="utf-8"
        )
        ok_again, _ = check_patch_applies(wt2, patch)
        assert ok_again is False
