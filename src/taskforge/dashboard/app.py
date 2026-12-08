"""Drydock interactive FastAPI + Jinja2 web prototype & live verification workbench.

Supports both local CLI execution (`drydock dashboard`) and zero-cold-start
serverless deployment on Vercel (`api/index.py`), with automatic read-only
filesystem resilience and real in-memory AST, security, upstream-delta, and
SHA-256 Merkle provenance verification APIs.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import tempfile
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import HTMLResponse, Response, StreamingResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field

from ..models.knowledge import RepoKnowledgeGraph
from ..models.validation import ValidationEvidenceBundle
from ..orchestrator.state_store import StateStore
from ..validation.evidence import load_evidence_bundles
from .workbench import (
    CODE_SCAN_PRESETS,
    NOVELTY_PRESETS,
    build_task_zip_bytes,
    run_live_code_security_and_ast_gates,
    run_live_novelty_and_contract_check,
    run_live_provenance_check,
)

TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"


class ProvenanceCheckRequest(BaseModel):
    tamper_slug: str | None = None
    tamper_file: str | None = None
    tamper_append: str | None = None


class CodeAnalyzeRequest(BaseModel):
    source_code: str = Field(..., min_length=1)
    target_file: str = "src/click/core.py"
    is_test_file: bool = False


class NoveltyCheckRequest(BaseModel):
    title: str = Field(..., min_length=3)
    description: str = Field(..., min_length=5)
    target_file: str = "src/click/core.py"
    synthesize: bool = True


def _resolve_writable_state_db(state_db: Path) -> Path:
    """Use /tmp fallback automatically on read-only serverless runtimes like Vercel."""
    if os.environ.get("VERCEL") or os.environ.get("AWS_LAMBDA_FUNCTION_NAME"):
        return Path(tempfile.gettempdir()) / "drydock_state.db"
    try:
        state_db.parent.mkdir(parents=True, exist_ok=True)
        probe = state_db.parent / ".drydock_rw_probe"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
        return state_db
    except OSError:
        return Path(tempfile.gettempdir()) / "drydock_state.db"


def _parse_req_items(instruction_md: str) -> list[dict[str, str]]:
    """Extract REQ-XX requirements cleanly from instruction.md."""
    reqs: list[dict[str, str]] = []
    seen: set[str] = set()
    for m in re.finditer(r"(REQ-\d{2})[\]:\s—–-]+([^\n]+)", instruction_md):
        rid = m.group(1)
        if rid in seen:
            continue
        seen.add(rid)
        reqs.append({"id": rid, "text": m.group(2).strip().strip("*`")})
    return reqs


def _safe_read_text(path: Path, max_chars: int = 80000) -> str:
    if not path.is_file():
        return ""
    try:
        txt = path.read_text(encoding="utf-8", errors="replace")
        return txt[:max_chars]
    except OSError:
        return ""


def create_app(
    *,
    state_db: Path = Path(".taskforge/state.db"),
    tasks_root: Path = Path("tasks"),
    evidence_root: Path = Path("evidence"),
    knowledge_graph_path: Path = Path(".taskforge/knowledge_graph.json"),
    examples_root: Path = Path("examples/generalization_proof"),
) -> FastAPI:
    app = FastAPI(
        title="Drydock — Frontier RLVR Coding Task Factory",
        version="1.0.0",
    )
    templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
    store = StateStore(_resolve_writable_state_db(state_db))

    def _load_kg() -> RepoKnowledgeGraph | None:
        if not knowledge_graph_path.exists():
            return None
        try:
            return RepoKnowledgeGraph.model_validate(
                json.loads(knowledge_graph_path.read_text(encoding="utf-8"))
            )
        except Exception:
            return None

    def _load_json_file(path: Path) -> dict[str, Any]:
        if not path.is_file():
            return {}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _load_json_glob(pattern: str) -> dict[str, Any]:
        direct = evidence_root / pattern
        if direct.is_file():
            return _load_json_file(direct)
        for p in sorted(evidence_root.rglob(pattern), reverse=True):
            data = _load_json_file(p)
            if data:
                return data
        return {}

    def _load_portfolio_json() -> dict[str, Any]:
        return _load_json_glob("portfolio_audit.json")

    def _load_enriched_bundles() -> list[ValidationEvidenceBundle]:
        portfolio = _load_portfolio_json()
        raw_tasks = portfolio.get("tasks")
        if isinstance(raw_tasks, list) and raw_tasks:
            out: list[ValidationEvidenceBundle] = []
            for item in raw_tasks:
                try:
                    out.append(ValidationEvidenceBundle.model_validate(item))
                except Exception:
                    continue
            if out:
                return out
        return load_evidence_bundles(evidence_root)

    def _find_bundle(slug: str) -> ValidationEvidenceBundle | None:
        for b in _load_enriched_bundles():
            if b.task_slug == slug:
                return b
        for b in reversed(load_evidence_bundles(evidence_root)):
            if b.task_slug == slug:
                return b
        return None

    def _find_polyglot_proof(slug: str) -> dict[str, Any] | None:
        poly = _load_json_file(evidence_root / "polyglot_generalization_proof.json")
        proofs = poly.get("proofs")
        if isinstance(proofs, list):
            for p in proofs:
                if isinstance(p, dict) and p.get("slug") == slug:
                    return p
        return None

    # ── Health & Read APIs ────────────────────────────────────────────────
    @app.get("/api/health")
    def api_health() -> dict[str, Any]:
        return {
            "status": "ok",
            "app": "Drydock",
            "tasks_root": str(tasks_root.resolve()),
            "evidence_root": str(evidence_root.resolve()),
            "vercel": bool(os.environ.get("VERCEL")),
            "gemini_configured": bool(os.environ.get("GEMINI_API_KEY")),
        }

    @app.get("/api/runs")
    def api_runs() -> list[dict[str, Any]]:
        return [r.model_dump() for r in store.list_runs(limit=25)]

    @app.get("/api/tasks")
    def api_tasks() -> list[dict[str, Any]]:
        return [b.model_dump() for b in _load_enriched_bundles()]

    @app.get("/api/tasks/{slug}")
    def api_task_detail(slug: str) -> dict[str, Any]:
        bundle = _find_bundle(slug)
        if bundle is not None:
            return bundle.model_dump()
        poly = _find_polyglot_proof(slug)
        if poly is not None:
            return poly
        raise HTTPException(status_code=404, detail=f"Task evidence not found for {slug!r}")

    @app.get("/api/tasks/{slug}/download")
    def api_task_download(slug: str) -> Response:
        if "/" in slug or "\\" in slug or ".." in slug:
            raise HTTPException(status_code=400, detail="Invalid task slug")
        pkg_dir = tasks_root / slug
        if not (pkg_dir / "task.toml").is_file():
            alt_dir = examples_root / slug
            if (alt_dir / "task.toml").is_file():
                pkg_dir = alt_dir
            else:
                raise HTTPException(status_code=404, detail=f"Harbor package not found for {slug!r}")
        zip_bytes = build_task_zip_bytes(pkg_dir)
        return Response(
            content=zip_bytes,
            media_type="application/zip",
            headers={"Content-Disposition": f'attachment; filename="{slug}_harbor_v0.25.0.zip"'},
        )

    @app.get("/api/portfolio")
    def api_portfolio() -> dict[str, Any]:
        return _load_portfolio_json()

    @app.get("/api/cross-matrix")
    def api_cross_matrix() -> dict[str, Any]:
        return _load_json_glob("cross_task_matrix.json")

    @app.get("/api/calibration")
    def api_calibration() -> dict[str, Any]:
        return _load_json_glob("calibration_report.json")

    @app.get("/api/provenance")
    def api_provenance() -> dict[str, Any]:
        return _load_json_file(evidence_root / "provenance_manifest.json")

    @app.get("/api/cross-family")
    def api_cross_family() -> dict[str, Any]:
        return _load_json_file(evidence_root / "cross_family_audit.json")

    @app.get("/api/harbor-controls")
    def api_harbor_controls() -> dict[str, Any]:
        return _load_json_file(evidence_root / "harbor_audit_controls.json")

    @app.get("/api/polyglot")
    def api_polyglot() -> dict[str, Any]:
        return _load_json_file(evidence_root / "polyglot_generalization_proof.json")

    @app.get("/api/live-exploits")
    def api_live_exploits() -> dict[str, Any]:
        return _load_json_file(evidence_root / "v3_live_exploit_proof" / "live_4barrier_proof.json")

    @app.get("/api/trajectory/{model}/{slug}/{trial}")
    def api_trajectory(model: str, slug: str, trial: int) -> dict[str, Any]:
        for seg in (model, slug):
            if "/" in seg or "\\" in seg or ".." in seg:
                raise HTTPException(status_code=400, detail="Invalid path segment")
        tp = evidence_root / "atif_trajectories" / model / slug / f"trial_{trial}" / "trajectory.json"
        if not tp.is_file():
            raise HTTPException(status_code=404, detail="ATIF-v1.8 trajectory not found")
        return _load_json_file(tp)

    @app.get("/api/events")
    def api_events(run_id: str | None = None, after: int = 0) -> list[dict[str, Any]]:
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

    # ── Live Interactive Workbench Execution APIs ─────────────────────────
    @app.post("/api/workbench/verify-provenance")
    def api_workbench_verify_provenance(req: ProvenanceCheckRequest) -> dict[str, Any]:
        manifest_path = evidence_root / "provenance_manifest.json"
        if not manifest_path.is_file():
            raise HTTPException(status_code=404, detail="Provenance manifest not found")
        return run_live_provenance_check(
            tasks_root=tasks_root,
            evidence_root=evidence_root,
            tamper_slug=req.tamper_slug,
            tamper_file=req.tamper_file,
            tamper_append=req.tamper_append,
        )

    @app.post("/api/workbench/analyze-code")
    def api_workbench_analyze_code(req: CodeAnalyzeRequest) -> dict[str, Any]:
        return run_live_code_security_and_ast_gates(
            source_code=req.source_code,
            target_file=req.target_file,
            is_test_file=req.is_test_file,
            knowledge_graph=_load_kg(),
        )

    @app.post("/api/workbench/check-novelty")
    def api_workbench_check_novelty(
        req: NoveltyCheckRequest,
        x_gemini_api_key: str | None = Header(default=None),
    ) -> dict[str, Any]:
        bundles = _load_enriched_bundles()
        existing = []
        for b in bundles:
            inst_txt = _safe_read_text(tasks_root / b.task_slug / "instruction.md", max_chars=2500)
            existing.append(
                {
                    "task_slug": b.task_slug,
                    "domain_id": b.domain_id,
                    "mechanism_class": b.mechanism_class,
                    "summary": inst_txt,
                }
            )
        return run_live_novelty_and_contract_check(
            title=req.title,
            description=req.description,
            target_file=req.target_file,
            knowledge_graph=_load_kg(),
            existing_tasks=existing,
            synthesize=req.synthesize,
            gemini_api_key=x_gemini_api_key,
        )

    # ── Interactive Web Pages ─────────────────────────────────────────────
    @app.get("/", response_class=HTMLResponse)
    def index_page(request: Request) -> HTMLResponse:
        bundles = _load_enriched_bundles()
        certified = sum(1 for b in bundles if b.certified)
        mut_scores = [b.mutation.mutation_score for b in bundles if b.mutation]
        mean_mut = round(sum(mut_scores) / len(mut_scores) * 100, 1) if mut_scores else 0.0
        total_cost = round(sum(b.total_llm_cost_usd for b in bundles), 4)
        portfolio = _load_portfolio_json()
        provenance = _load_json_file(evidence_root / "provenance_manifest.json")
        polyglot = _load_json_file(evidence_root / "polyglot_generalization_proof.json")
        cross_family = _load_json_file(evidence_root / "cross_family_audit.json")
        calibration = _load_json_glob("calibration_report.json")
        harbor_ctrl = _load_json_file(evidence_root / "harbor_audit_controls.json")
        prompt_div = _load_json_file(evidence_root / "prompt_diversity_telemetry.json")

        wt_enforced = sum(
            b.semantic_wrong_twins.enforced_count for b in bundles if b.semantic_wrong_twins
        )
        wt_total = sum(
            b.semantic_wrong_twins.req_count for b in bundles if b.semantic_wrong_twins
        )
        sab_blocked = sum(
            sum(1 for p in b.sabotage.anti_tamper_probes if p.blocked)
            for b in bundles
            if b.sabotage
        )
        sab_total = sum(
            len(b.sabotage.anti_tamper_probes) for b in bundles if b.sabotage
        )

        return templates.TemplateResponse(
            request=request,
            name="index.html",
            context={
                "active_nav": "overview",
                "bundles": bundles,
                "certified_count": certified,
                "total_tasks": len(bundles),
                "mean_mutation_pct": mean_mut,
                "total_cost_usd": total_cost,
                "min_sym_dist": portfolio.get("min_pairwise_symbol_distance", 0.818),
                "max_up_sim": portfolio.get("max_upstream_similarity", 0.196),
                "wt_enforced": wt_enforced,
                "wt_total": wt_total,
                "sab_blocked": sab_blocked,
                "sab_total": sab_total,
                "provenance": provenance,
                "polyglot": polyglot,
                "cross_family": cross_family,
                "calibration": calibration,
                "harbor_ctrl": harbor_ctrl,
                "prompt_div": prompt_div,
                "kg": _load_kg(),
            },
        )

    @app.get("/workbench", response_class=HTMLResponse)
    def workbench_page(request: Request) -> HTMLResponse:
        bundles = _load_enriched_bundles()
        provenance = _load_json_file(evidence_root / "provenance_manifest.json")
        kg = _load_kg()
        return templates.TemplateResponse(
            request=request,
            name="workbench.html",
            context={
                "active_nav": "workbench",
                "bundles": bundles,
                "provenance": provenance,
                "code_presets": CODE_SCAN_PRESETS,
                "novelty_presets": NOVELTY_PRESETS,
                "code_presets_json": json.dumps(CODE_SCAN_PRESETS),
                "novelty_presets_json": json.dumps(NOVELTY_PRESETS),
                "gemini_configured": bool(os.environ.get("GEMINI_API_KEY")),
                "kg": kg,
            },
        )

    @app.get("/tasks/{slug}", response_class=HTMLResponse)
    def task_detail_page(request: Request, slug: str) -> HTMLResponse:
        bundle = _find_bundle(slug)
        poly_proof = None if bundle is not None else _find_polyglot_proof(slug)
        if bundle is None and poly_proof is None:
            raise HTTPException(status_code=404, detail=f"No evidence found for task {slug!r}")

        pkg_dir = (tasks_root / slug) if bundle is not None else (examples_root / slug)
        instruction_md = _safe_read_text(pkg_dir / "instruction.md")
        solution_patch = _safe_read_text(pkg_dir / "solution" / "solution.patch")
        solution_alt_patch = _safe_read_text(pkg_dir / "solution" / "solution_alt.patch")
        task_toml = _safe_read_text(pkg_dir / "task.toml")
        env_dockerfile = _safe_read_text(pkg_dir / "environment" / "Dockerfile")
        tests_dockerfile = _safe_read_text(pkg_dir / "tests" / "Dockerfile")
        supervisor_py = _safe_read_text(pkg_dir / "tests" / "_taskforge_supervisor.py")
        grade_py = _safe_read_text(pkg_dir / "tests" / "grade.py")

        feature_test_name = ""
        feature_test_code = ""
        tests_dir = pkg_dir / "tests"
        if tests_dir.is_dir():
            for pat in ("test_feature_*.py", "test_feature_*", "*.test.ts", "*.cpp"):
                matches = sorted(tests_dir.glob(pat))
                if matches:
                    feature_test_name = matches[0].name
                    feature_test_code = _safe_read_text(matches[0])
                    break

        harbor_ctrl = _load_json_file(evidence_root / "harbor_audit_controls.json")
        harbor_check_task: dict[str, Any] | None = None
        for hc in harbor_ctrl.get("harbor_check_tasks", []):
            if isinstance(hc, dict) and hc.get("task_slug") == slug:
                harbor_check_task = hc
                break

        provenance = _load_json_file(evidence_root / "provenance_manifest.json")
        prov_task: dict[str, Any] | None = None
        for pt in provenance.get("tasks", []):
            if isinstance(pt, dict) and pt.get("task_slug") == slug:
                prov_task = pt
                break

        return templates.TemplateResponse(
            request=request,
            name="task_detail.html",
            context={
                "active_nav": "overview",
                "slug": slug,
                "bundle": bundle,
                "poly_proof": poly_proof,
                "reqs": _parse_req_items(instruction_md),
                "instruction_md": instruction_md,
                "solution_patch": solution_patch,
                "solution_alt_patch": solution_alt_patch,
                "feature_test_name": feature_test_name,
                "feature_test_code": feature_test_code,
                "task_toml": task_toml,
                "env_dockerfile": env_dockerfile,
                "tests_dockerfile": tests_dockerfile,
                "supervisor_py": supervisor_py,
                "grade_py": grade_py,
                "harbor_check_task": harbor_check_task,
                "prov_task": prov_task,
            },
        )

    @app.get("/diversity", response_class=HTMLResponse)
    @app.get("/analytics", response_class=HTMLResponse)
    def diversity_page(request: Request) -> HTMLResponse:
        portfolio = _load_portfolio_json()
        exec_matrix = portfolio.get("execution_matrix") or _load_json_glob("cross_task_matrix.json")
        calibration = portfolio.get("calibration") or _load_json_glob("calibration_report.json")
        traj_diag = _load_json_file(evidence_root / "trajectory_diagnostics.json")
        cross_family = _load_json_file(evidence_root / "cross_family_audit.json")
        harbor_ctrl = _load_json_file(evidence_root / "harbor_audit_controls.json")
        live_exploits = _load_json_file(evidence_root / "v3_live_exploit_proof" / "live_4barrier_proof.json")
        repeat_bm = _load_json_file(evidence_root / "repeatability_benchmark.json")
        provenance = _load_json_file(evidence_root / "provenance_manifest.json")
        prompt_div = _load_json_file(evidence_root / "prompt_diversity_telemetry.json")
        kg = _load_kg()
        return templates.TemplateResponse(
            request=request,
            name="diversity.html",
            context={
                "active_nav": "analytics",
                "portfolio": portfolio,
                "bundles": _load_enriched_bundles(),
                "sym_matrix": portfolio.get("pairwise_symbol_distances", {}),
                "sem_matrix": portfolio.get("pairwise_semantic_distances", {}),
                "exec_matrix": exec_matrix if isinstance(exec_matrix, dict) else {},
                "calibration": calibration if isinstance(calibration, dict) else {},
                "traj_diag": traj_diag,
                "cross_family": cross_family,
                "harbor_ctrl": harbor_ctrl,
                "live_exploits": live_exploits,
                "repeat_bm": repeat_bm,
                "provenance": provenance,
                "prompt_div": prompt_div,
                "kg": kg,
            },
        )

    @app.get("/favicon.ico", include_in_schema=False)
    def favicon() -> Response:
        svg = (
            "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 64 64'>"
            "<rect x='4' y='4' width='56' height='56' rx='15' fill='#1d3b6f' "
            "stroke='#38bdf8' stroke-width='4.5'/>"
            "<text x='32' y='44' text-anchor='middle' font-family='Segoe UI,system-ui,sans-serif' "
            "font-weight='800' font-size='36' fill='#f1f5f9'>D</text></svg>"
        )
        return Response(content=svg, media_type="image/svg+xml")

    return app
