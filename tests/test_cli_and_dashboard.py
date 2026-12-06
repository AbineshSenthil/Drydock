"""Phase 5 tests: Dogfooded Click CLI commands and FastAPI + HTMX forensic web dashboard."""

from __future__ import annotations

import json
from pathlib import Path

from click.testing import CliRunner
from fastapi.testclient import TestClient

from taskforge.cli import main
from taskforge.config import load_config
from taskforge.dashboard.app import create_app
from taskforge.models.state import PipelineRunState, TaskLifecycleState, TaskRunRecord
from taskforge.models.traceability import RequirementMapping, TraceabilityReport
from taskforge.models.validation import GateResult, MutationReport, ValidationEvidenceBundle
from taskforge.orchestrator.state_store import StateStore
from taskforge.validation.evidence import save_evidence_bundle


def test_cli_doctor_and_index(
    click_repo_path: Path, click_base_commit: str, tmp_path: Path
) -> None:
    runner = CliRunner()
    lock_path = tmp_path / "runtime_lock.json"
    res = runner.invoke(
        main,
        ["doctor", "--repo", str(click_repo_path), "--ref", "8.5.1", "--write-lock", "--lock-path", str(lock_path)],
    )
    assert res.exit_code == 0, res.output
    assert lock_path.exists()
    lock_data = json.loads(lock_path.read_text(encoding="utf-8"))
    assert lock_data["harbor_version"] == "0.25.0"
    assert lock_data["schema_version"] == "1.4"

    kg_out = tmp_path / "kg.json"
    idx = runner.invoke(
        main,
        ["index", "--repo", str(click_repo_path), "--ref", "8.5.1", "--out", str(kg_out)],
    )
    assert idx.exit_code == 0, idx.output
    assert kg_out.exists()
    kg_data = json.loads(kg_out.read_text(encoding="utf-8"))
    assert kg_data["base_commit"] == click_base_commit
    assert len(kg_data["modules"]) == 17


def test_dashboard_routes_and_apis(tmp_path: Path) -> None:
    state_db = tmp_path / "state.db"
    tasks_dir = tmp_path / "tasks"
    evidence_dir = tmp_path / "evidence"
    store = StateStore(state_db)

    store.create_run(
        PipelineRunState(
            run_id="run-ui-01",
            base_commit="cf19179e8e2fd54c601378cec9e0d21bb12b6fb1",
            profile="competition_5x",
            repo_path="../click",
            target_count=5,
            status="completed",
        )
    )
    store.upsert_task(
        "run-ui-01",
        TaskRunRecord(
            task_slug="click-duration-param-type",
            domain_id="D4",
            state=TaskLifecycleState.CERTIFIED,
        ),
    )
    store.append_event(
        run_id="run-ui-01",
        task_slug="click-duration-param-type",
        state=TaskLifecycleState.CERTIFIED,
        event_type="state_transition",
        message="Certified task",
    )

    bundle = ValidationEvidenceBundle(
        generated_at_utc="2026-12-03T00:00:00+00:00",
        task_slug="click-duration-param-type",
        domain_id="D4",
        mechanism_class="TYPE_CONVERSION",
        base_commit="cf19179e8e2fd54c601378cec9e0d21bb12b6fb1",
        harbor_version="0.25.0",
        verifier_mode="separate",
        gates=[GateResult(gate_name="harbor_lint", passed=True, duration_sec=0.1, summary="0 findings")],
        harbor_lint_passed=True,
        harbor_nop_reward=0.0,
        harbor_oracle_reward=1.0,
        p2p_total_count=2540,
        f2p_total_count=12,
        random_order_seeds_passed=[42, 1337, 9001],
        traceability=TraceabilityReport(
            mappings=[
                RequirementMapping(
                    req_id="REQ-01",
                    instruction_anchors=["L1"],
                    test_node_ids=["tests/test_feature_x.py::test_req01"],
                    assertion_count=2,
                    status="COVERED",
                )
            ],
            req_coverage_ratio=1.0,
            spec_sufficiency_score=1.0,
            passed=True,
        ),
        mutation=MutationReport(
            total_generated=10,
            evaluated=10,
            killed=9,
            survived=1,
            mutation_score=0.90,
            passed=True,
        ),
        certified=True,
    )
    save_evidence_bundle(bundle, evidence_dir / "run-ui-01" / "click-duration-param-type")

    app = create_app(
        state_db=state_db,
        tasks_root=tasks_dir,
        evidence_root=evidence_dir,
        knowledge_graph_path=tmp_path / "missing_kg.json",
    )
    client = TestClient(app)

    assert client.get("/api/health").status_code == 200
    assert len(client.get("/api/runs").json()) == 1
    assert len(client.get("/api/tasks").json()) == 1
    assert client.get("/api/tasks/click-duration-param-type").json()["certified"] is True
    assert client.get("/api/tasks/does-not-exist").status_code == 404

    home = client.get("/")
    assert home.status_code == 200
    assert "click-duration-param-type" in home.text
    assert "CERTIFIED" in home.text

    detail = client.get("/tasks/click-duration-param-type")
    assert detail.status_code == 200
    assert "REQ-01" in detail.text

    div = client.get("/diversity")
    assert div.status_code == 200
    assert "Orthogonality Matrix" in div.text


def test_toml_profiles_load_with_inheritance() -> None:
    root = Path(__file__).resolve().parents[1] / "configs"
    base = load_config(root / "click_8_5_1.toml")
    fast = load_config(root / "profiles" / "fast_dev.toml")
    comp = load_config(root / "profiles" / "competition_5x.toml")

    assert base.base_commit == "cf19179e8e2fd54c601378cec9e0d21bb12b6fb1"
    assert fast.task_count == 1
    assert fast.base_commit == base.base_commit
    assert comp.task_count == 5
    assert comp.selected_domains == ["D1", "D2", "D3", "D4", "D6"]
