"""Programmatic upstream anti-collision corpus builder (base_commit..origin/main & stable)."""

from __future__ import annotations

import re
from pathlib import Path

from ..git_ops.worktree import run_git
from ..models.knowledge import UpstreamCommitRecord, UpstreamDeltaCorpus

_PR_RE = re.compile(r"\(#(\d+)\)")
_TOKEN_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_.-]{2,}")


def build_upstream_delta_corpus(
    repo_path: Path,
    base_commit: str,
    refs: tuple[str, ...] = ("origin/main", "origin/stable"),
) -> UpstreamDeltaCorpus:
    """Extract every commit, changed file, and changelog section merged after ``base_commit``."""
    seen_shas: set[str] = set()
    blocked_commits: list[UpstreamCommitRecord] = []
    corpus_docs: list[str] = []
    blocked_keywords: set[str] = set()
    compared_refs: list[str] = []

    for ref in refs:
        verify = run_git(repo_path, "rev-parse", "--verify", ref, check=False)
        if verify.returncode != 0:
            continue
        compared_refs.append(ref)

        log_proc = run_git(
            repo_path,
            "log",
            "--format=%H%x1f%ad%x1f%s",
            "--date=short",
            f"{base_commit}..{ref}",
            check=False,
        )
        for line in log_proc.stdout.splitlines():
            if not line.strip():
                continue
            parts = line.split("\x1f")
            if len(parts) != 3:
                continue
            sha, date_str, subject = parts
            if sha in seen_shas:
                continue
            seen_shas.add(sha)

            files_proc = run_git(
                repo_path,
                "diff-tree",
                "--no-commit-id",
                "--name-only",
                "-r",
                sha,
                check=False,
            )
            changed_files = [f.strip() for f in files_proc.stdout.splitlines() if f.strip()]
            pr_match = _PR_RE.search(subject)
            pr_num = pr_match.group(1) if pr_match else None

            blocked_commits.append(
                UpstreamCommitRecord(
                    sha=sha,
                    ref=ref,
                    date=date_str,
                    subject=subject,
                    pr_number=pr_num,
                    changed_files=changed_files,
                )
            )
            corpus_docs.append(subject)
            for tok in _TOKEN_RE.findall(subject):
                if "`" in subject and f"`{tok}`" in subject:
                    blocked_keywords.add(tok)

        # Include added lines in CHANGES.md split per individual bullet/PR entry
        changes_diff = run_git(
            repo_path,
            "diff",
            "--unified=0",
            f"{base_commit}..{ref}",
            "--",
            "CHANGES.md",
            check=False,
        )
        added_lines = [
            ln[1:].strip()
            for ln in changes_diff.stdout.splitlines()
            if ln.startswith("+") and not ln.startswith("+++") and ln[1:].strip()
        ]
        current_entry: list[str] = []
        for entry_line in added_lines:
            if entry_line.startswith("- ") and current_entry:
                corpus_docs.append(" ".join(current_entry))
                current_entry = [entry_line]
            elif entry_line.startswith("#"):
                continue
            else:
                current_entry.append(entry_line)
        if current_entry:
            corpus_docs.append(" ".join(current_entry))
        if added_lines:
            for backticked in re.findall(r"`([^`]+)`", "\n".join(added_lines)):
                if len(backticked) >= 3:
                    blocked_keywords.add(backticked)

    return UpstreamDeltaCorpus(
        base_commit=base_commit,
        compared_refs=compared_refs,
        blocked_commits=blocked_commits,
        blocked_keywords=sorted(blocked_keywords),
        corpus_documents=corpus_docs,
    )
