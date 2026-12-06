"""Detached, LF-enforced Git worktree lifecycle management."""

from __future__ import annotations

import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from types import TracebackType

_WORKTREE_LOCK = threading.Lock()


class GitError(RuntimeError):
    """Raised when an underlying git subprocess command fails."""


def run_git(repo_path: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(
        ["git", "-C", str(repo_path), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if check and proc.returncode != 0:
        raise GitError(f"git {' '.join(args)} failed (rc={proc.returncode}): {proc.stderr.strip()}")
    return proc


def resolve_commit_sha(repo_path: Path, ref: str) -> str:
    """Resolve a git ref (tag, branch, or SHA) to its full 40-char dereferenced commit hash.

    Uses ``<ref>^{commit}`` so annotated tags never return the tag object SHA.
    """
    proc = run_git(repo_path, "rev-parse", "--verify", f"{ref}^{{commit}}")
    sha = proc.stdout.strip()
    if len(sha) != 40 or any(c not in "0123456789abcdef" for c in sha):
        raise GitError(f"Resolved invalid 40-char commit SHA for {ref!r}: {sha!r}")
    return sha


class LFWorktree:
    """Context manager creating a detached, LF-forced git worktree from a read-only clone.

    Overrides Windows global ``core.autocrlf = true`` so every checked-out file and
    generated patch strictly uses Unix LF line endings.
    """

    def __init__(
        self,
        repo_path: Path,
        commit_sha: str,
        worktree_dir: Path | None = None,
        cleanup: bool = True,
    ) -> None:
        self.repo_path = repo_path.resolve()
        self.commit_sha = resolve_commit_sha(self.repo_path, commit_sha)
        self._explicit_dir = worktree_dir
        self.cleanup = cleanup
        self._temp_root: Path | None = None
        self.path: Path | None = None

    def __enter__(self) -> Path:
        if self._explicit_dir is not None:
            target = self._explicit_dir.resolve()
            if target.exists():
                self._remove_worktree_path(target)
            target.parent.mkdir(parents=True, exist_ok=True)
        else:
            self._temp_root = Path(tempfile.mkdtemp(prefix="taskforge_wt_"))
            target = self._temp_root / "repo"

        with _WORKTREE_LOCK:
            run_git(
                self.repo_path,
                "-c",
                "core.autocrlf=false",
                "-c",
                "core.eol=lf",
                "worktree",
                "add",
                "--detach",
                str(target),
                self.commit_sha,
            )
            for key, val in (("core.autocrlf", "false"), ("core.eol", "lf")):
                for attempt in range(5):
                    proc = run_git(target, "config", key, val, check=False)
                    if proc.returncode == 0:
                        break
                    if "could not lock config file" in proc.stderr and attempt < 4:
                        time.sleep(0.15 * (attempt + 1))
                        continue
                    raise GitError(f"git config {key} {val} failed (rc={proc.returncode}): {proc.stderr.strip()}")
        actual = resolve_commit_sha(target, "HEAD")
        if actual != self.commit_sha:
            raise GitError(f"Worktree HEAD {actual} != expected {self.commit_sha}")
        self.path = target
        return target

    def _remove_worktree_path(self, target: Path) -> None:
        run_git(self.repo_path, "worktree", "remove", "--force", str(target), check=False)
        if target.exists():
            shutil.rmtree(target, ignore_errors=True)
        run_git(self.repo_path, "worktree", "prune", check=False)

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        if not self.cleanup:
            return
        if self.path is not None:
            self._remove_worktree_path(self.path)
        if self._temp_root is not None and self._temp_root.exists():
            shutil.rmtree(self._temp_root, ignore_errors=True)
