"""SQLite WAL checkpoint store for resumable FSM runs, cost ledgers, and live SSE events."""

from __future__ import annotations

import json
import sqlite3
import threading
import typing as t
from datetime import UTC, datetime
from pathlib import Path

from ..models.state import (
    CostLedger,
    CostLedgerEntry,
    PipelineEvent,
    PipelineRunState,
    RepairAttempt,
    TaskLifecycleState,
    TaskRunRecord,
)


def utc_now_iso() -> str:
    return datetime.now(UTC).isoformat()


class StateStore:
    """Thread-safe SQLite WAL persistence for TaskForge runs, checkpoints, costs, and events."""

    def __init__(self, db_path: Path = Path(".taskforge/state.db")) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        conn.execute("PRAGMA busy_timeout=5000;")
        return conn

    def _init_schema(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS runs (
                    run_id TEXT PRIMARY KEY,
                    started_at_utc TEXT NOT NULL,
                    updated_at_utc TEXT NOT NULL,
                    base_commit TEXT NOT NULL,
                    profile TEXT NOT NULL,
                    repo_path TEXT NOT NULL DEFAULT '',
                    target_count INTEGER NOT NULL DEFAULT 5,
                    status TEXT NOT NULL DEFAULT 'running',
                    max_budget_usd REAL NOT NULL DEFAULT 12.0
                );

                CREATE TABLE IF NOT EXISTS task_records (
                    run_id TEXT NOT NULL,
                    task_slug TEXT NOT NULL,
                    domain_id TEXT NOT NULL,
                    state TEXT NOT NULL,
                    repair_attempts_json TEXT NOT NULL DEFAULT '[]',
                    package_dir TEXT NOT NULL DEFAULT '',
                    evidence_dir TEXT NOT NULL DEFAULT '',
                    last_error TEXT,
                    updated_at_utc TEXT NOT NULL,
                    payload_json TEXT NOT NULL DEFAULT '{}',
                    PRIMARY KEY (run_id, task_slug),
                    FOREIGN KEY (run_id) REFERENCES runs(run_id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS cost_entries (
                    entry_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id TEXT NOT NULL,
                    timestamp_utc TEXT NOT NULL,
                    task_slug TEXT NOT NULL,
                    stage TEXT NOT NULL,
                    provider TEXT NOT NULL,
                    model TEXT NOT NULL,
                    input_tokens INTEGER NOT NULL,
                    output_tokens INTEGER NOT NULL,
                    cost_usd REAL NOT NULL,
                    cached INTEGER NOT NULL DEFAULT 0,
                    FOREIGN KEY (run_id) REFERENCES runs(run_id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS events (
                    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id TEXT NOT NULL,
                    task_slug TEXT NOT NULL DEFAULT '',
                    state TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    message TEXT NOT NULL,
                    payload_json TEXT NOT NULL DEFAULT '{}',
                    created_at_utc TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_events_run_id
                    ON events(run_id, event_id);
                """
            )

    def create_run(self, state: PipelineRunState) -> PipelineRunState:
        now = utc_now_iso()
        updated = state.model_copy(
            update={
                "started_at_utc": state.started_at_utc or now,
                "updated_at_utc": now,
            }
        )
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO runs (
                    run_id, started_at_utc, updated_at_utc, base_commit, profile,
                    repo_path, target_count, status, max_budget_usd
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(run_id) DO UPDATE SET
                    updated_at_utc=excluded.updated_at_utc,
                    status=excluded.status,
                    max_budget_usd=excluded.max_budget_usd
                """,
                (
                    updated.run_id,
                    updated.started_at_utc,
                    updated.updated_at_utc,
                    updated.base_commit,
                    updated.profile,
                    updated.repo_path,
                    updated.target_count,
                    updated.status,
                    updated.cost_ledger.max_budget_usd,
                ),
            )
            for rec in updated.tasks.values():
                self._upsert_task_conn(conn, updated.run_id, rec)
        return updated

    def update_run_status(
        self,
        run_id: str,
        status: t.Literal["running", "completed", "failed", "aborted"],
    ) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE runs SET status = ?, updated_at_utc = ? WHERE run_id = ?",
                (status, utc_now_iso(), run_id),
            )

    def _upsert_task_conn(
        self, conn: sqlite3.Connection, run_id: str, record: TaskRunRecord
    ) -> TaskRunRecord:
        updated = record.model_copy(update={"updated_at_utc": utc_now_iso()})
        conn.execute(
            """
            INSERT INTO task_records (
                run_id, task_slug, domain_id, state, repair_attempts_json,
                package_dir, evidence_dir, last_error, updated_at_utc, payload_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(run_id, task_slug) DO UPDATE SET
                domain_id=excluded.domain_id,
                state=excluded.state,
                repair_attempts_json=excluded.repair_attempts_json,
                package_dir=excluded.package_dir,
                evidence_dir=excluded.evidence_dir,
                last_error=excluded.last_error,
                updated_at_utc=excluded.updated_at_utc,
                payload_json=excluded.payload_json
            """,
            (
                run_id,
                updated.task_slug,
                updated.domain_id,
                updated.state.value,
                json.dumps([r.model_dump() for r in updated.repair_attempts]),
                updated.package_dir,
                updated.evidence_dir,
                updated.last_error,
                updated.updated_at_utc,
                json.dumps(updated.payload),
            ),
        )
        return updated

    def upsert_task(self, run_id: str, record: TaskRunRecord) -> TaskRunRecord:
        with self._lock, self._connect() as conn:
            return self._upsert_task_conn(conn, run_id, record)

    def get_task(self, run_id: str, task_slug: str) -> TaskRunRecord | None:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM task_records WHERE run_id = ? AND task_slug = ?",
                (run_id, task_slug),
            ).fetchone()
        return self._row_to_task(row) if row is not None else None

    def record_cost(self, run_id: str, entry: CostLedgerEntry) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO cost_entries (
                    run_id, timestamp_utc, task_slug, stage, provider, model,
                    input_tokens, output_tokens, cost_usd, cached
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    entry.timestamp_utc or utc_now_iso(),
                    entry.task_slug,
                    entry.stage,
                    entry.provider,
                    entry.model,
                    entry.input_tokens,
                    entry.output_tokens,
                    entry.cost_usd,
                    1 if entry.cached else 0,
                ),
            )

    def get_run(self, run_id: str) -> PipelineRunState | None:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
            if row is None:
                return None
            return self._load_run_state(conn, row)

    def list_runs(self, limit: int = 50) -> list[PipelineRunState]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM runs ORDER BY started_at_utc DESC LIMIT ?", (limit,)
            ).fetchall()
            return [self._load_run_state(conn, r) for r in rows]

    def append_event(
        self,
        *,
        run_id: str,
        state: TaskLifecycleState,
        event_type: str,
        message: str,
        task_slug: str = "",
        payload: dict[str, t.Any] | None = None,
    ) -> PipelineEvent:
        now = utc_now_iso()
        data = payload or {}
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO events (
                    run_id, task_slug, state, event_type, message, payload_json, created_at_utc
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (run_id, task_slug, state.value, event_type, message, json.dumps(data), now),
            )
            event_id = int(cur.lastrowid or 0)
        return PipelineEvent(
            event_id=event_id,
            run_id=run_id,
            task_slug=task_slug,
            state=state,
            event_type=event_type,
            message=message,
            payload=data,
            created_at_utc=now,
        )

    def list_events(
        self,
        run_id: str | None = None,
        *,
        after_event_id: int = 0,
        limit: int = 200,
    ) -> list[PipelineEvent]:
        with self._lock, self._connect() as conn:
            if run_id:
                rows = conn.execute(
                    """
                    SELECT * FROM events
                    WHERE run_id = ? AND event_id > ?
                    ORDER BY event_id ASC
                    LIMIT ?
                    """,
                    (run_id, after_event_id, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT * FROM events
                    WHERE event_id > ?
                    ORDER BY event_id ASC
                    LIMIT ?
                    """,
                    (after_event_id, limit),
                ).fetchall()
        return [
            PipelineEvent(
                event_id=int(r["event_id"]),
                run_id=str(r["run_id"]),
                task_slug=str(r["task_slug"]),
                state=TaskLifecycleState(r["state"]),
                event_type=str(r["event_type"]),
                message=str(r["message"]),
                payload=json.loads(r["payload_json"]),
                created_at_utc=str(r["created_at_utc"]),
            )
            for r in rows
        ]

    def _load_run_state(self, conn: sqlite3.Connection, row: sqlite3.Row) -> PipelineRunState:
        run_id = str(row["run_id"])
        task_rows = conn.execute(
            "SELECT * FROM task_records WHERE run_id = ? ORDER BY updated_at_utc ASC",
            (run_id,),
        ).fetchall()
        tasks = {str(r["task_slug"]): self._row_to_task(r) for r in task_rows}

        cost_rows = conn.execute(
            "SELECT * FROM cost_entries WHERE run_id = ? ORDER BY entry_id ASC",
            (run_id,),
        ).fetchall()
        entries = [
            CostLedgerEntry(
                timestamp_utc=str(c["timestamp_utc"]),
                task_slug=str(c["task_slug"]),
                stage=str(c["stage"]),
                provider=str(c["provider"]),
                model=str(c["model"]),
                input_tokens=int(c["input_tokens"]),
                output_tokens=int(c["output_tokens"]),
                cost_usd=float(c["cost_usd"]),
                cached=bool(c["cached"]),
            )
            for c in cost_rows
        ]
        return PipelineRunState(
            run_id=run_id,
            started_at_utc=str(row["started_at_utc"]),
            updated_at_utc=str(row["updated_at_utc"]),
            base_commit=str(row["base_commit"]),
            profile=str(row["profile"]),
            repo_path=str(row["repo_path"]),
            target_count=int(row["target_count"]),
            status=row["status"],
            tasks=tasks,
            cost_ledger=CostLedger(
                max_budget_usd=float(row["max_budget_usd"]),
                entries=entries,
            ),
        )

    @staticmethod
    def _row_to_task(row: sqlite3.Row) -> TaskRunRecord:
        repairs = [
            RepairAttempt.model_validate(item)
            for item in json.loads(row["repair_attempts_json"])
        ]
        return TaskRunRecord(
            task_slug=str(row["task_slug"]),
            domain_id=str(row["domain_id"]),
            state=TaskLifecycleState(row["state"]),
            repair_attempts=repairs,
            package_dir=str(row["package_dir"]),
            evidence_dir=str(row["evidence_dir"]),
            last_error=row["last_error"],
            updated_at_utc=str(row["updated_at_utc"]),
            payload=json.loads(row["payload_json"]),
        )
