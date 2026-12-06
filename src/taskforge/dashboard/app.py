"""FastAPI + Jinja2 + HTMX + SSE forensic web dashboard application."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, StreamingResponse
from fastapi.templating import Jinja2Templates

from ..models.knowledge import RepoKnowledgeGraph
from ..models.validation import ValidationEvidenceBundle
from ..orchestrator.state_store import StateStore
from ..validation.evidence import load_evidence_bundles

TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"


def create_app(
    *,
    state_db: Path = Path(".taskforge/state.db"),
    tasks_root: Path = Path("tasks"),
    evidence_root: Path = Path("evidence"),
    knowledge_graph_path: Path = Path(".taskforge/knowledge_graph.json"),
) -> FastAPI:
    app = FastAPI(
        title="TaskForge — Coding Task Factory Forensic Dashboard",
        version="1.0.0",
    )
    templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
    store = StateStore(state_db)

    def _load_kg() -> RepoKnowledgeGraph | None:
        if not knowledge_graph_path.exists():
            return None
        try:
            return RepoKnowledgeGraph.model_validate(
                json.loads(knowledge_graph_path.read_text(encoding="utf-8"))
            )
        except Exception:
            return None

    def _find_bundle(slug: str) -> ValidationEvidenceBundle | None:
        for b in reversed(load_evidence_bundles(evidence_root)):
            if b.task_slug == slug:
                return b
        return None

    def _load_json_glob(pattern: str) -> dict[str, object]:
        for p in sorted(evidence_root.rglob(pattern), reverse=True):
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    return data
            except Exception:
                continue
        return {}

    def _load_portfolio_json() -> dict[str, object]:
        return _load_json_glob("portfolio_audit.json")

    @app.get("/api/cross-matrix")
    def api_cross_matrix() -> dict[str, object]:
        return _load_json_glob("cross_task_matrix.json")

    @app.get("/api/calibration")
    def api_calibration() -> dict[str, object]:
        return _load_json_glob("calibration_report.json")

    @app.get("/api/health")
    def api_health() -> dict[str, object]:
        return {
            "status": "ok",
            "tasks_root": str(tasks_root.resolve()),
            "evidence_root": str(evidence_root.resolve()),
        }

    @app.get("/api/runs")
    def api_runs() -> list[dict[str, object]]:
        return [r.model_dump() for r in store.list_runs(limit=25)]

    @app.get("/api/tasks")
    def api_tasks() -> list[dict[str, object]]:
        return [b.model_dump() for b in load_evidence_bundles(evidence_root)]

    @app.get("/api/tasks/{slug}")
    def api_task_detail(slug: str) -> dict[str, object]:
        bundle = _find_bundle(slug)
        if bundle is None:
            raise HTTPException(status_code=404, detail=f"Task evidence not found for {slug!r}")
        return bundle.model_dump()

    @app.get("/api/portfolio")
    def api_portfolio() -> dict[str, object]:
        return _load_portfolio_json()

    @app.get("/api/events")
    def api_events(run_id: str | None = None, after: int = 0) -> list[dict[str, object]]:
        return [e.model_dump() for e in store.list_events(run_id, after_event_id=after, limit=100)]

    @app.get("/api/events/stream")
    async def api_events_stream(run_id: str | None = None, after: int = 0) -> StreamingResponse:
        async def _event_gen() -> AsyncIterator[str]:
            cursor = after
            for _ in range(60):
                events = store.list_events(run_id, after_event_id=cursor, limit=50)
                for ev in events:
                    cursor = max(cursor, ev.event_id)
                    yield f"id: {ev.event_id}\nevent: pipeline\ndata: {ev.model_dump_json()}\n\n"
                await asyncio.sleep(1.0)

        return StreamingResponse(_event_gen(), media_type="text/event-stream")

    @app.get("/", response_class=HTMLResponse)
    def index_page(request: Request) -> HTMLResponse:
        runs = store.list_runs(limit=10)
        bundles = load_evidence_bundles(evidence_root)
        events = list(reversed(store.list_events(limit=30)))
        certified = sum(1 for b in bundles if b.certified)
        mut_scores = [b.mutation.mutation_score for b in bundles if b.mutation]
        mean_mut = round(sum(mut_scores) / len(mut_scores) * 100, 1) if mut_scores else 0.0
        total_cost = round(sum(b.total_llm_cost_usd for b in bundles), 4)
        portfolio = _load_portfolio_json()

        return templates.TemplateResponse(
            request=request,
            name="index.html",
            context={
                "runs": runs,
                "bundles": bundles,
                "events": events,
                "certified_count": certified,
                "total_tasks": len(bundles),
                "mean_mutation_pct": mean_mut,
                "total_cost_usd": total_cost,
                "min_sym_dist": portfolio.get("min_pairwise_symbol_distance", 1.0),
                "kg": _load_kg(),
            },
        )

    @app.get("/tasks/{slug}", response_class=HTMLResponse)
    def task_detail_page(request: Request, slug: str) -> HTMLResponse:
        bundle = _find_bundle(slug)
        if bundle is None:
            raise HTTPException(status_code=404, detail=f"No evidence found for task {slug!r}")

        pkg_dir = tasks_root / slug
        instruction_md = ""
        solution_patch = ""
        if (pkg_dir / "instruction.md").exists():
            instruction_md = (pkg_dir / "instruction.md").read_text(encoding="utf-8")
        if (pkg_dir / "solution" / "solution.patch").exists():
            solution_patch = (pkg_dir / "solution" / "solution.patch").read_text(encoding="utf-8")

        return templates.TemplateResponse(
            request=request,
            name="task_detail.html",
            context={
                "bundle": bundle,
                "instruction_md": instruction_md,
                "solution_patch": solution_patch,
            },
        )

    @app.get("/diversity", response_class=HTMLResponse)
    def diversity_page(request: Request) -> HTMLResponse:
        portfolio = _load_portfolio_json()
        exec_matrix = portfolio.get("execution_matrix") or _load_json_glob("cross_task_matrix.json")
        calibration = portfolio.get("calibration") or _load_json_glob("calibration_report.json")
        kg = _load_kg()
        return templates.TemplateResponse(
            request=request,
            name="diversity.html",
            context={
                "portfolio": portfolio,
                "sym_matrix": portfolio.get("pairwise_symbol_distances", {}),
                "sem_matrix": portfolio.get("pairwise_semantic_distances", {}),
                "exec_matrix": exec_matrix if isinstance(exec_matrix, dict) else {},
                "calibration": calibration if isinstance(calibration, dict) else {},
                "kg": kg,
            },
        )

    return app
