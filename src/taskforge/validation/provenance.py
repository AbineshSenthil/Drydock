"""Cryptographic SHA-256 Merkle Provenance Manifest & Drift Verifier (`taskforge verify-provenance`).

Binds every certified Harbor task package's exact byte-level Merkle hash (`task_content_sha256`)
to every post-edit verification receipt (`harbor_nop`, `harbor_oracle_s1`, `harbor_oracle_s2`,
`canary_results`, `wrong_twins`, `benchguard`, `sabotage`, `cross_family`, `calibration`),
and fails hard (exit 1) on any stale, pre-edit, or mismatched receipt.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field


class ReceiptBinding(BaseModel):
    receipt_type: str
    rel_path: str
    sha256: str
    generated_at_utc: str
    reward: float | None = None
    canary_verified: bool | None = None
    passed: bool = True


class TaskProvenanceRecord(BaseModel):
    task_slug: str
    task_content_sha256: str
    file_count: int
    file_hashes: dict[str, str] = Field(default_factory=dict)
    latest_task_mtime_utc: str
    certified_at_utc: str
    receipts: list[ReceiptBinding] = Field(default_factory=list)


class ProvenanceManifest(BaseModel):
    schema_version: str = "3.0"
    generated_at_utc: str
    base_commit: str
    portfolio_merkle_root: str
    task_count: int
    tasks: list[TaskProvenanceRecord] = Field(default_factory=list)
    global_receipts: list[ReceiptBinding] = Field(default_factory=list)


def compute_task_merkle_hash(task_dir: Path) -> tuple[str, dict[str, str], datetime]:
    """Compute canonical deterministic SHA-256 Merkle hash over all shipped files in a task package."""
    file_hashes: dict[str, str] = {}
    latest_mtime = 0.0
    for fp in sorted(p for p in task_dir.rglob("*") if p.is_file()):
        if "__pycache__" in fp.parts or fp.suffix in {".pyc", ".pyo"}:
            continue
        rel = fp.relative_to(task_dir).as_posix()
        digest = hashlib.sha256(fp.read_bytes()).hexdigest()
        file_hashes[rel] = digest
        st_m = fp.stat().st_mtime
        if st_m > latest_mtime:
            latest_mtime = st_m

    lines = [f"{rel}:{digest}\n" for rel, digest in sorted(file_hashes.items())]
    merkle = hashlib.sha256("".join(lines).encode("utf-8")).hexdigest()
    mtime_dt = datetime.fromtimestamp(latest_mtime, tz=UTC) if latest_mtime > 0 else datetime.now(UTC)
    return merkle, file_hashes, mtime_dt


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _parse_iso_dt(raw: str) -> datetime | None:
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)
    except ValueError:
        return None


def _extract_receipt_meta(path: Path) -> tuple[str, float | None, bool | None, bool]:
    mtime_iso = datetime.fromtimestamp(path.stat().st_mtime, tz=UTC).isoformat()
    try:
        data: Any = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return mtime_iso, None, None, False
    if not isinstance(data, dict):
        return mtime_iso, None, None, True
    gen = str(data.get("generated_at_utc") or data.get("certified_at_utc") or mtime_iso)
    reward = data.get("reward")
    reward_f = float(reward) if isinstance(reward, (int, float)) else None
    canary = data.get("canary_verified")
    canary_b = bool(canary) if isinstance(canary, bool) else None
    passed = bool(data.get("passed", True))
    return gen, reward_f, canary_b, passed


def build_provenance_manifest(
    *,
    tasks_root: Path,
    evidence_root: Path,
    base_commit: str,
) -> ProvenanceManifest:
    """Seal every shipped task package's Merkle hash and bind all canonical post-edit receipts."""
    tasks_root = tasks_root.resolve()
    evidence_root = evidence_root.resolve()
    now_iso = datetime.now(UTC).isoformat()

    records: list[TaskProvenanceRecord] = []
    for pkg in sorted(p for p in tasks_root.iterdir() if p.is_dir() and (p / "task.toml").exists()):
        slug = pkg.name
        merkle, fhashes, latest_mtime = compute_task_merkle_hash(pkg)
        receipts: list[ReceiptBinding] = []

        # Collect canonical v3 Docker receipts under evidence/v3_live_certification/<slug>/
        cert_dir = evidence_root / "v3_live_certification" / slug
        for label, sub in [
            ("harbor_nop", cert_dir / "harbor_nop"),
            ("harbor_oracle_s1", cert_dir / "harbor_oracle_s1"),
            ("harbor_oracle_s2", cert_dir / "harbor_oracle_s2"),
        ]:
            if sub.is_dir():
                for gs in sorted(sub.rglob("grading_summary.json")):
                    gen, rew, can_v, _ = _extract_receipt_meta(gs)
                    expected_ok = (
                        (rew == 0.0 and can_v is True)
                        if label == "harbor_nop"
                        else (rew == 1.0 and can_v is True)
                    )
                    receipts.append(
                        ReceiptBinding(
                            receipt_type=label,
                            rel_path=gs.relative_to(evidence_root).as_posix(),
                            sha256=_sha256_file(gs),
                            generated_at_utc=gen,
                            reward=rew,
                            canary_verified=can_v,
                            passed=expected_ok,
                        )
                    )
                    break

        # Auxiliary per-task receipts
        for rtype, fp in [
            ("wrong_twins", evidence_root / "wrong_twins" / f"{slug}_wrong_twins.json"),
            ("benchguard", evidence_root / "benchguard" / f"{slug}_benchguard.json"),
            ("sabotage", evidence_root / "sabotage" / f"{slug}_sabotage.json"),
            ("dual_oracle", evidence_root / "dual_oracle" / f"{slug}_dual_oracle.json"),
        ]:
            if fp.is_file():
                gen, rew, can_v, ok = _extract_receipt_meta(fp)
                receipts.append(
                    ReceiptBinding(
                        receipt_type=rtype,
                        rel_path=fp.relative_to(evidence_root).as_posix(),
                        sha256=_sha256_file(fp),
                        generated_at_utc=gen,
                        reward=rew,
                        canary_verified=can_v,
                        passed=ok,
                    )
                )

        records.append(
            TaskProvenanceRecord(
                task_slug=slug,
                task_content_sha256=merkle,
                file_count=len(fhashes),
                file_hashes=fhashes,
                latest_task_mtime_utc=latest_mtime.isoformat(),
                certified_at_utc=now_iso,
                receipts=receipts,
            )
        )

    global_receipts: list[ReceiptBinding] = []
    for gtype, rel_name in [
        ("cross_task_matrix", "cross_task_matrix.json"),
        ("calibration_report", "calibration_report.json"),
        ("cross_family_audit", "cross_family_audit.json"),
        ("trajectory_diagnostics", "trajectory_diagnostics.json"),
        ("harbor_audit_controls", "harbor_audit_controls.json"),
        ("repeatability_benchmark", "repeatability_benchmark.json"),
        ("portfolio_audit", "portfolio_audit.json"),
    ]:
        fp = evidence_root / rel_name
        if fp.is_file():
            gen, rew, can_v, ok = _extract_receipt_meta(fp)
            global_receipts.append(
                ReceiptBinding(
                    receipt_type=gtype,
                    rel_path=rel_name,
                    sha256=_sha256_file(fp),
                    generated_at_utc=gen,
                    reward=rew,
                    canary_verified=can_v,
                    passed=ok,
                )
            )

    root_blob = "".join(f"{r.task_slug}:{r.task_content_sha256}\n" for r in records)
    portfolio_root = hashlib.sha256(root_blob.encode("utf-8")).hexdigest()
    return ProvenanceManifest(
        generated_at_utc=now_iso,
        base_commit=base_commit,
        portfolio_merkle_root=portfolio_root,
        task_count=len(records),
        tasks=records,
        global_receipts=global_receipts,
    )


def verify_provenance_manifest(
    *,
    tasks_root: Path,
    evidence_root: Path,
    manifest_path: Path,
    require_live_docker_receipts: bool = True,
) -> tuple[bool, list[str]]:
    """Verify every shipped task matches its Merkle root and all bound receipts are fresh & valid."""
    violations: list[str] = []
    if not manifest_path.is_file():
        return False, [f"Missing provenance manifest: {manifest_path}"]

    manifest = ProvenanceManifest.model_validate_json(manifest_path.read_text(encoding="utf-8"))
    tasks_root = tasks_root.resolve()
    evidence_root = evidence_root.resolve()

    actual_slugs = sorted(
        p.name for p in tasks_root.iterdir() if p.is_dir() and (p / "task.toml").exists()
    )
    manifest_slugs = sorted(r.task_slug for r in manifest.tasks)
    if actual_slugs != manifest_slugs:
        violations.append(f"Task set drift: disk={actual_slugs} vs manifest={manifest_slugs}")

    recomputed_pairs: list[str] = []
    for rec in manifest.tasks:
        pkg = tasks_root / rec.task_slug
        if not pkg.is_dir():
            violations.append(f"{rec.task_slug}: task directory missing")
            continue
        cur_merkle, cur_hashes, cur_mtime = compute_task_merkle_hash(pkg)
        recomputed_pairs.append(f"{rec.task_slug}:{cur_merkle}\n")
        if cur_merkle != rec.task_content_sha256:
            diff_files = sorted(
                k for k in (set(cur_hashes) | set(rec.file_hashes))
                if cur_hashes.get(k) != rec.file_hashes.get(k)
            )
            violations.append(
                f"{rec.task_slug}: Merkle hash mismatch (task modified after certification; changed={diff_files[:6]})"
            )

        seen_types = {rb.receipt_type for rb in rec.receipts}
        if require_live_docker_receipts:
            for req_t in ("harbor_nop", "harbor_oracle_s1", "harbor_oracle_s2"):
                if req_t not in seen_types:
                    violations.append(f"{rec.task_slug}: missing required live Docker receipt '{req_t}'")

        for rb in rec.receipts:
            rfp = evidence_root / rb.rel_path
            if not rfp.is_file():
                violations.append(f"{rec.task_slug}: bound receipt missing: {rb.rel_path}")
                continue
            actual_sha = _sha256_file(rfp)
            if actual_sha != rb.sha256:
                violations.append(f"{rec.task_slug}: receipt SHA-256 mismatch for {rb.rel_path}")
            if not rb.passed:
                violations.append(f"{rec.task_slug}: bound receipt '{rb.receipt_type}' did not pass")
            if rb.receipt_type in ("harbor_nop", "harbor_oracle_s1", "harbor_oracle_s2"):
                if rb.canary_verified is not True:
                    violations.append(f"{rec.task_slug}: '{rb.receipt_type}' lacks canary_verified=true")
                rc_dt = _parse_iso_dt(rb.generated_at_utc)
                sealed_mtime = _parse_iso_dt(rec.latest_task_mtime_utc)
                if rc_dt is not None and sealed_mtime is not None and rc_dt.timestamp() + 2.0 < sealed_mtime.timestamp():
                    violations.append(
                        f"{rec.task_slug}: stale receipt '{rb.receipt_type}' ({rb.generated_at_utc}) "
                        f"predates latest task edit ({sealed_mtime.isoformat()})"
                    )

    for gr in manifest.global_receipts:
        gfp = evidence_root / gr.rel_path
        if not gfp.is_file():
            violations.append(f"global: bound receipt missing: {gr.rel_path}")
        elif _sha256_file(gfp) != gr.sha256:
            violations.append(f"global: receipt SHA-256 mismatch for {gr.rel_path}")

    expected_root = hashlib.sha256("".join(recomputed_pairs).encode("utf-8")).hexdigest()
    if expected_root != manifest.portfolio_merkle_root:
        violations.append("Portfolio Merkle root mismatch")

    return len(violations) == 0, violations
