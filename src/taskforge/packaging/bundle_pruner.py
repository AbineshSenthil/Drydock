"""Clean-Room Bundle Pruner & Host-Path Sanitizer (TaskForge v2 Pillar 7).

Eliminates redundant intermediate Harbor trial directories and duplicated `/app/src/click/`
artifact copies from `evidence/`, sanitizes all machine-specific host paths (`C:\\Users\\...`)
into portable POSIX relative paths, and verifies canonical report SHA-256 integrity.
"""

from __future__ import annotations

import hashlib
import re
import shutil
from pathlib import Path

from pydantic import BaseModel, Field

from ..git_ops.patch import write_lf_text

_HARBOR_STAGE_DIRS = {
    "harbor_nop",
    "harbor_oracle",
    "harbor_oracle_s1",
    "harbor_oracle_s2",
}

_WIN_ABS_RE = re.compile(r"[A-Za-z]:[/\\]{1,2}Users[/\\]{1,2}[^/\\\"'\s]+(?:[/\\]{1,2}[^/\\\"'\s]+)*")


class BundlePruneSummary(BaseModel):
    bytes_reclaimed: int = 0
    redundant_trial_dirs_removed: int = 0
    duplicated_artifact_dirs_removed: int = 0
    files_path_sanitized: int = 0
    canonical_report_hashes: dict[str, str] = Field(default_factory=dict)


def _dir_size_bytes(path: Path) -> int:
    total = 0
    for f in path.rglob("*"):
        if f.is_file():
            try:
                total += f.stat().st_size
            except OSError:
                pass
    return total


def sanitize_host_paths_in_text(text: str, project_root: Path) -> str:
    """Replace absolute Windows/host paths with clean portable POSIX relative paths."""
    root_posix = project_root.resolve().as_posix()
    root_win = str(project_root.resolve())
    root_win_esc = root_win.replace("\\", "\\\\")
    parent_posix = project_root.resolve().parent.as_posix()
    parent_win = str(project_root.resolve().parent)
    parent_win_esc = parent_win.replace("\\", "\\\\")

    out = text
    # Longest prefixes first
    for prefix in (root_win_esc, root_win, root_posix):
        out = out.replace(prefix + "\\\\", "").replace(prefix + "\\", "").replace(prefix + "/", "")
        out = out.replace(prefix, ".")
    for prefix in (parent_win_esc, parent_win, parent_posix):
        out = out.replace(prefix + "\\\\", "../").replace(prefix + "\\", "../").replace(prefix + "/", "../")
        out = out.replace(prefix, "..")

    # Normalize any remaining Windows drive paths inside evidence strings
    def _clean_match(m: re.Match[str]) -> str:
        raw = m.group(0).replace("\\\\", "/").replace("\\", "/")
        for anchor in ("/taskforge/", "/click/", "/tasks/", "/evidence/"):
            idx = raw.lower().find(anchor)
            if idx != -1:
                return raw[idx + 1 :]
        return Path(raw).name

    # Also collapse wrapped Rich terminal lines that split Windows paths mid-username (e.g. "C:\\Users\\Foo \nBar\\...")
    out = re.sub(
        r"[A-Za-z]:[/\\]{1,2}Users[/\\]{1,2}[A-Za-z0-9_. -]+\\n[A-Za-z0-9_. \\/-]+",
        "<sanitized-host-path>",
        out,
    )
    out = _WIN_ABS_RE.sub(_clean_match, out)
    return out


def prune_evidence_bundle(
    *,
    evidence_root: Path,
    project_root: Path,
    canonical_report_dir: Path | None = None,
) -> BundlePruneSummary:
    """Prune intermediate retry bloat, duplicated click trees, and host-specific absolute paths."""
    bytes_reclaimed = 0
    trial_dirs_removed = 0
    artifact_dirs_removed = 0
    files_sanitized = 0

    if evidence_root.exists():
        # 1. Inside each harbor_* directory, retain ONLY the newest timestamped job directory
        for stage_dir in sorted(evidence_root.rglob("*")):
            if not stage_dir.is_dir() or stage_dir.name not in _HARBOR_STAGE_DIRS:
                continue
            children = sorted(
                (p for p in stage_dir.iterdir() if p.is_dir()),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
            for stale in children[1:]:
                bytes_reclaimed += _dir_size_bytes(stale)
                shutil.rmtree(stale, ignore_errors=True)
                trial_dirs_removed += 1

        # 2. Strip duplicated `artifacts/app/src/click` & raw `agent/` build bloat inside harbor_* dirs
        for art_dir in sorted(evidence_root.rglob("artifacts")):
            if not art_dir.is_dir():
                continue
            # Only strip inside harbor_* directories
            if not any(part in _HARBOR_STAGE_DIRS for part in art_dir.parts):
                continue
            click_copy = art_dir / "app" / "src" / "click"
            if click_copy.exists():
                bytes_reclaimed += _dir_size_bytes(click_copy)
                shutil.rmtree(click_copy, ignore_errors=True)
                artifact_dirs_removed += 1

        # 3. Sanitize host paths in all JSON and Markdown evidence files
        for f in sorted(evidence_root.rglob("*")):
            if not f.is_file() or f.suffix.lower() not in {".json", ".md", ".html"}:
                continue
            try:
                original = f.read_text(encoding="utf-8")
            except OSError:
                continue
            cleaned = sanitize_host_paths_in_text(original, project_root)
            if cleaned != original:
                write_lf_text(f, cleaned)
                files_sanitized += 1

    # 4. Hash canonical report files if present
    hashes: dict[str, str] = {}
    if canonical_report_dir is not None and canonical_report_dir.exists():
        for name in ("PORTFOLIO_REPORT.html", "PORTFOLIO_AUDIT_REPORT.md", "portfolio_audit.json"):
            fp = canonical_report_dir / name
            if fp.exists():
                hashes[name] = hashlib.sha256(fp.read_bytes()).hexdigest()

    return BundlePruneSummary(
        bytes_reclaimed=bytes_reclaimed,
        redundant_trial_dirs_removed=trial_dirs_removed,
        duplicated_artifact_dirs_removed=artifact_dirs_removed,
        files_path_sanitized=files_sanitized,
        canonical_report_hashes=hashes,
    )
