"""Unit tests for Cross-Family inter-rater metrics, Ollama/think-tag stripping, and Merkle provenance."""

from __future__ import annotations

import json
from pathlib import Path

from taskforge.llm.structured import extract_json_payload, strip_reasoning_tags
from taskforge.validation.cross_family import compute_inter_rater_metrics
from taskforge.validation.provenance import (
    build_provenance_manifest,
    compute_task_merkle_hash,
    verify_provenance_manifest,
)


def test_strip_deepseek_think_tags_and_extract_json() -> None:
    raw = '<think>\nLet me analyze this carefully...\n{"decoy": 1}\n</think>\n```json\n{"ok": true, "count": 4}\n```'
    cleaned = strip_reasoning_tags(raw)
    assert "<think>" not in cleaned
    assert extract_json_payload(raw) == {"ok": True, "count": 4}


def test_inter_rater_metrics_kappa_pabak_delta_fpr() -> None:
    # Perfect agreement on all-clean portfolio
    p_o, kappa, pabak, dfpr = compute_inter_rater_metrics([True] * 8, [True] * 8)
    assert p_o == 1.0
    assert kappa == 1.0
    assert pabak == 1.0
    assert dfpr == 0.0

    # Family B flags 2 extra items that Family A passed -> positive delta_fpr (+0.25)
    p_o2, _k2, pabak2, dfpr2 = compute_inter_rater_metrics(
        [True, True, True, True, True, True, True, True],
        [True, True, True, True, True, True, False, False],
    )
    assert p_o2 == 0.75
    assert pabak2 == 0.5
    assert dfpr2 == 0.25


def test_provenance_manifest_detects_post_certification_drift(tmp_path: Path) -> None:
    tasks_root = tmp_path / "tasks"
    ev_root = tmp_path / "evidence"
    pkg = tasks_root / "click-demo"
    (pkg / "tests").mkdir(parents=True)
    (pkg / "task.toml").write_text('version = "1.4"\n', encoding="utf-8")
    (pkg / "instruction.md").write_text("# Demo\n", encoding="utf-8")

    # Create post-edit live receipts
    for label, rew in [("harbor_nop", 0.0), ("harbor_oracle_s1", 1.0), ("harbor_oracle_s2", 1.0)]:
        d = ev_root / "v3_live_certification" / "click-demo" / label / "trial_1" / "verifier"
        d.mkdir(parents=True)
        (d / "grading_summary.json").write_text(
            json.dumps({"reward": rew, "canary_verified": True, "passed": True}) + "\n",
            encoding="utf-8",
        )

    manifest = build_provenance_manifest(
        tasks_root=tasks_root,
        evidence_root=ev_root,
        base_commit="cf19179e8e2fd54c601378cec9e0d21bb12b6fb1",
    )
    mpath = ev_root / "provenance_manifest.json"
    mpath.write_text(manifest.model_dump_json(indent=2) + "\n", encoding="utf-8")

    ok, violations = verify_provenance_manifest(
        tasks_root=tasks_root, evidence_root=ev_root, manifest_path=mpath
    )
    assert ok is True, violations

    # Mutate task file after certification -> verify_provenance_manifest MUST fail!
    h_before, _, _ = compute_task_merkle_hash(pkg)
    (pkg / "instruction.md").write_text("# Demo modified!\n", encoding="utf-8")
    h_after, _, _ = compute_task_merkle_hash(pkg)
    assert h_before != h_after

    ok2, violations2 = verify_provenance_manifest(
        tasks_root=tasks_root, evidence_root=ev_root, manifest_path=mpath
    )
    assert ok2 is False
    assert any("Merkle hash mismatch" in v for v in violations2)
