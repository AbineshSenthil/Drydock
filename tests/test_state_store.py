"""Phase 1 tests: SQLite WAL StateStore checkpointing, cost ledger, and event log."""

from __future__ import annotations

from pathlib import Path

from taskforge.models.state import (
    CostLedgerEntry,
    PipelineRunState,
    RepairAttempt,
    TaskLifecycleState,
    TaskRunRecord,
)
from taskforge.orchestrator.state_store import StateStore


def test_state_store_roundtrip_costs_and_events(tmp_path: Path) -> None:
    store = StateStore(tmp_path / "state.db")

    run = store.create_run(
        PipelineRunState(
            run_id="run-001",
            base_commit="cf19179e8e2fd54c601378cec9e0d21bb12b6fb1",
            profile="competition_5x",
            repo_path="../click",
            target_count=5,
        )
    )
    assert run.status == "running"
    assert store.get_run("run-001") is not None

    rec = store.upsert_task(
        "run-001",
        TaskRunRecord(
            task_slug="click-option-groups",
            domain_id="D1",
            state=TaskLifecycleState.CONTRACT_BUILT,
            payload={"step": 1},
        ),
    )
    assert rec.state == TaskLifecycleState.CONTRACT_BUILT

    store.upsert_task(
        "run-001",
        rec.model_copy(
            update={
                "state": TaskLifecycleState.CERTIFIED,
                "repair_attempts": [
                    RepairAttempt(
                        attempt_index=1,
                        timestamp_utc="2026-12-03T00:00:00+00:00",
                        failure_code="ORACLE_FAIL",
                        target_component="solution",
                        diagnostic_summary="Fixed import",
                        resolved=True,
                    )
                ],
            }
        ),
    )
    loaded = store.get_task("run-001", "click-option-groups")
    assert loaded is not None
    assert loaded.state == TaskLifecycleState.CERTIFIED
    assert len(loaded.repair_attempts) == 1

    store.record_cost(
        "run-001",
        CostLedgerEntry(
            timestamp_utc="2026-12-03T00:00:00+00:00",
            task_slug="click-option-groups",
            stage="solution",
            provider="anthropic",
            model="claude-sonnet-4-20250514",
            input_tokens=1000,
            output_tokens=500,
            cost_usd=0.0105,
            cached=False,
        ),
    )

    ev1 = store.append_event(
        run_id="run-001",
        task_slug="click-option-groups",
        state=TaskLifecycleState.CONTRACT_BUILT,
        event_type="state_transition",
        message="Built contract",
    )
    ev2 = store.append_event(
        run_id="run-001",
        task_slug="click-option-groups",
        state=TaskLifecycleState.CERTIFIED,
        event_type="state_transition",
        message="Certified task",
    )
    assert ev2.event_id > ev1.event_id
    assert [e.event_id for e in store.list_events("run-001", after_event_id=ev1.event_id)] == [
        ev2.event_id
    ]

    store.update_run_status("run-001", "completed")
    final_run = store.get_run("run-001")
    assert final_run is not None
    assert final_run.status == "completed"
    assert final_run.cost_ledger.total_usd == 0.0105
    assert "click-option-groups" in final_run.tasks
