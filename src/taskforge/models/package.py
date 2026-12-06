"""Harbor v0.25.x runtime lock and emitted task package manifest models."""

from __future__ import annotations

import typing as t

from pydantic import BaseModel, Field


class HarborRuntimeLock(BaseModel):
    harbor_version: str
    schema_version: str = "1.4"
    verifier_mode: t.Literal["separate", "shared"] = "separate"
    artifacts_syntax: t.Literal["string", "object"] = "string"
    execution_host: t.Literal["windows_native", "wsl2", "linux"] = "windows_native"
    python_312_slim_digest: str = ""
    harbor_lint_flags: list[str] = Field(default_factory=lambda: ["--select", "ALL"])
    harbor_lint_rules: list[str] = Field(default_factory=list)
    environment_network_mode: t.Literal["no-network", "public", "allowlist"] = "public"
    verifier_network_mode: t.Literal["no-network", "public", "allowlist"] = "public"
    docker_verified: bool = False
    smoke_probe_passed: bool = False
    notes: list[str] = Field(default_factory=list)


class FileManifestEntry(BaseModel):
    rel_path: str
    sha256: str
    size_bytes: int
    has_crlf: bool = False


class GeneratedTaskPackage(BaseModel):
    task_slug: str
    package_dir: str
    evidence_dir: str
    canary_guid: str
    base_commit: str
    verifier_mode: t.Literal["separate", "shared"]
    files: list[FileManifestEntry] = Field(default_factory=list)
    p2p_count: int = 0
    f2p_count: int = 0
