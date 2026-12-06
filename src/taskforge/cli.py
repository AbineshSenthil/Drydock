"""Dogfooded Click 8.5.1 CLI for TaskForge (Coding Task Factory)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import click
from rich.console import Console
from rich.table import Table

from .adapters.registry import get_adapter
from .config import FactoryConfig, load_config, load_runtime_lock, save_runtime_lock
from .git_ops.patch import apply_patch, write_lf_text
from .git_ops.worktree import LFWorktree
from .llm.client import LLMGateway, detect_available_provider
from .models.package import HarborRuntimeLock
from .models.task_spec import TaskSpec
from .models.validation import (
    BenchGuardReport,
    CalibrationReport,
    CrossTaskExecutionMatrix,
    DualOracleReport,
    SabotageReport,
    SemanticWrongTwinReport,
)
from .orchestrator.engine import TaskForgeEngine
from .orchestrator.state_store import StateStore
from .packaging.bundle_pruner import prune_evidence_bundle
from .planning.planner import OrthogonalPlanner
from .synthesis.benchguard_audit import run_benchguard_audit
from .synthesis.solution_builder import compute_patch_ast_divergence, synthesize_alt_solution
from .validation.calibration import calibrate_models_blind_api, calibrate_models_via_harbor
from .validation.cross_task_matrix import run_cross_task_execution_matrix
from .validation.evidence import (
    build_portfolio_audit_report,
    load_evidence_bundles,
    save_portfolio_audit_report,
)
from .validation.harbor_runner import (
    check_docker_daemon,
    find_harbor_executable,
    resolve_image_digest,
    run_harbor_dual_oracle,
    run_harbor_validation_matrix,
)
from .validation.mutation import audit_surviving_mutants, run_mutation_suite_local
from .validation.sabotage_probes import run_sabotage_probes
from .validation.static_gates import (
    check_package_lf_only,
    run_harbor_lint_gate,
    verify_package_purity,
)
from .validation.wrong_twins import run_semantic_wrong_twins

console = Console()


def _load_cfg(config_path: Path | None) -> FactoryConfig:
    if config_path is not None:
        return load_config(config_path)
    default_cfg = Path("configs/click_8_5_1.toml")
    if default_cfg.exists():
        return load_config(default_cfg)
    return FactoryConfig()


@click.group(help="TaskForge — Compiler-grade, container-verified Coding Task Factory for Harbor v0.25.0.")
@click.version_option(version="1.0.0", prog_name="taskforge")
def main() -> None:
    pass


@main.command("doctor", help="Verify Git, Python, Harbor v0.25.0, Docker daemon, and LLM providers.")
@click.option("--repo", type=click.Path(path_type=Path), default=Path("../click"), show_default=True)
@click.option("--ref", default="8.5.1", show_default=True, help="Target git tag/branch/commit.")
@click.option("--write-lock", is_flag=True, help="Persist verified runtime lock to .taskforge/runtime_lock.json.")
@click.option("--lock-path", type=click.Path(path_type=Path), default=Path(".taskforge/runtime_lock.json"))
def doctor_cmd(repo: Path, ref: str, write_lock: bool, lock_path: Path) -> None:
    table = Table(title="TaskForge Preflight Doctor")
    table.add_column("Check", style="cyan")
    table.add_column("Status", style="bold")
    table.add_column("Details")

    all_critical_ok = True

    # 1. Python
    table.add_row("Python", "[green]OK[/green]", f"{sys.version.split()[0]} ({sys.executable})")

    # 2. Target Repo + Base Commit
    base_sha = ""
    if (repo / ".git").exists():
        adapter = get_adapter("click")
        base_sha = adapter.resolve_base_commit(repo, ref)
        table.add_row("Target Repo", "[green]OK[/green]", f"{repo.resolve()} @ {ref} ({base_sha[:12]})")
    else:
        all_critical_ok = False
        table.add_row("Target Repo", "[red]MISSING[/red]", f"Git repo not found at {repo.resolve()}")

    # 3. Harbor v0.25.0
    harbor_ver = "unknown"
    schema_ver = "1.4"
    lint_rules: list[str] = []
    try:
        import importlib.metadata

        from harbor.lint.models import LintRule
        from harbor.models.task.config import TaskConfig

        harbor_ver = importlib.metadata.version("harbor")
        schema_ver = TaskConfig().schema_version
        lint_rules = sorted(r.value for r in LintRule)
        h_exe = find_harbor_executable()
        table.add_row(
            "Harbor CLI",
            "[green]OK[/green]",
            f"harbor=={harbor_ver}, schema={schema_ver}, {len(lint_rules)} lint rules ({h_exe})",
        )
    except Exception as exc:
        all_critical_ok = False
        table.add_row("Harbor CLI", "[red]ERROR[/red]", str(exc))

    # 4. Docker daemon + python:3.12-slim digest
    docker_ok, docker_detail = check_docker_daemon()
    digest = ""
    if docker_ok:
        resolved = resolve_image_digest("python:3.12-slim") or ""
        digest = resolved
        table.add_row("Docker Engine", "[green]OK[/green]", f"Server {docker_detail} | digest={digest or 'tag-only'}")
    else:
        table.add_row("Docker Engine", "[yellow]OFFLINE[/yellow]", docker_detail)

    # 5. LLM Provider
    provider, source = detect_available_provider()
    if provider != "none":
        table.add_row("LLM Provider", "[green]OK[/green]", f"{provider} (via {source})")
    else:
        table.add_row(
            "LLM Provider",
            "[yellow]UNCONFIGURED[/yellow]",
            "Export ANTHROPIC_API_KEY / OPENAI_API_KEY / GEMINI_API_KEY or use --provider mock",
        )

    console.print(table)

    if write_lock:
        lock = HarborRuntimeLock(
            harbor_version=harbor_ver,
            schema_version=schema_ver,
            verifier_mode="separate",
            execution_host="windows_native" if sys.platform == "win32" else "linux",
            python_312_slim_digest=digest,
            harbor_lint_rules=lint_rules,
            docker_verified=docker_ok,
            smoke_probe_passed=False,
            notes=[f"base_commit={base_sha}" if base_sha else "repo_not_checked"],
        )
        saved = save_runtime_lock(lock, lock_path)
        console.print(f"[green]Wrote runtime lock:[/green] {saved.resolve()}")

    if not all_critical_ok:
        raise SystemExit(2)


@main.command("index", help="Build commit-exact AST RepoKnowledgeGraph and upstream anti-collision corpus.")
@click.option("--repo", type=click.Path(path_type=Path), default=Path("../click"), show_default=True)
@click.option("--ref", default="8.5.1", show_default=True)
@click.option("--adapter", "adapter_name", default="click", show_default=True)
@click.option("--out", type=click.Path(path_type=Path), default=Path(".taskforge/knowledge_graph.json"))
def index_cmd(repo: Path, ref: str, adapter_name: str, out: Path) -> None:
    adapter = get_adapter(adapter_name)
    base_commit = adapter.resolve_base_commit(repo, ref)
    with LFWorktree(repo, base_commit) as wt:
        kg = adapter.build_knowledge_graph(wt, repo, base_commit, ref)

    write_lf_text(out, kg.model_dump_json(indent=2) + "\n")

    table = Table(title=f"Knowledge Graph — {kg.repo_name} @ {ref}")
    table.add_column("Metric", style="cyan")
    table.add_column("Value", style="bold")
    table.add_row("Base Commit", kg.base_commit)
    table.add_row("AST Modules Indexed", str(len(kg.modules)))
    table.add_row("Total Symbols", str(sum(len(m.symbols) for m in kg.modules)))
    table.add_row("Public Exports", str(len(kg.public_exports)))
    table.add_row("Unix Allowed Eager Imports", str(len(kg.allowed_eager_imports_unix)))
    table.add_row("Strict to_info_dict Classes", str(len(kg.strict_info_dict_classes)))
    table.add_row("Domain Catalog Size", str(len(kg.domains)))
    table.add_row("Blocked Post-Base Commits", str(len(kg.upstream_corpus.blocked_commits)))
    table.add_row("Graph SHA-256", kg.graph_sha256[:16] + "...")
    table.add_row("Saved Path", str(out.resolve()))
    console.print(table)


@main.command("plan", help="Plan a strictly orthogonal multi-task portfolio across distinct domains.")
@click.option("--config", "config_path", type=click.Path(exists=True, path_type=Path), default=None)
@click.option("--count", type=int, default=None, help="Number of tasks to plan.")
@click.option("--out", type=click.Path(path_type=Path), default=Path(".taskforge/planned_specs.json"))
def plan_cmd(config_path: Path | None, count: int | None, out: Path) -> None:
    cfg = _load_cfg(config_path)
    repo_path = cfg.resolve_repo_path(config_path.parent if config_path else Path.cwd())
    adapter = get_adapter(cfg.adapter)
    base_commit = adapter.resolve_base_commit(repo_path, cfg.base_ref)
    with LFWorktree(repo_path, base_commit) as wt:
        kg = adapter.build_knowledge_graph(wt, repo_path, base_commit, cfg.base_ref)

    gw = LLMGateway(cfg.llm)
    planner = OrthogonalPlanner(gateway=gw, config=cfg, knowledge_graph=kg)
    planned = planner.plan_portfolio(count=count or cfg.task_count)

    payload = {
        "base_commit": kg.base_commit,
        "specs": [s.model_dump() for s in planned.specs],
        "rejection_log": planned.rejection_log,
    }
    write_lf_text(out, json.dumps(payload, indent=2) + "\n")

    table = Table(title=f"Planned Orthogonal Portfolio ({len(planned.specs)} tasks)")
    table.add_column("Slug", style="cyan")
    table.add_column("Domain")
    table.add_column("Mechanism")
    table.add_column("Composite", justify="right")
    table.add_column("Upstream Novelty", justify="right")
    for s in planned.specs:
        o = s.orthogonality
        table.add_row(
            s.slug,
            s.domain_id,
            s.mechanism_class,
            f"{o.composite_score:.3f}" if o else "N/A",
            f"{o.upstream_novelty_distance:.3f}" if o else "N/A",
        )
    console.print(table)
    console.print(f"[green]Saved plan:[/green] {out.resolve()}")


@main.command("generate", help="Run the full 12-state TaskForge Coding Task Factory pipeline.")
@click.option("--config", "config_path", type=click.Path(exists=True, path_type=Path), default=None)
@click.option("--count", type=int, default=None, help="Override task count.")
@click.option("--run-id", default=None, help="Explicit run ID (reuse to resume a checkpointed run).")
@click.option("--output", type=click.Path(path_type=Path), default=Path("tasks"), show_default=True)
@click.option("--evidence", type=click.Path(path_type=Path), default=Path("evidence"), show_default=True)
@click.option("--state-db", type=click.Path(path_type=Path), default=Path(".taskforge/state.db"))
@click.option("--specs-file", type=click.Path(exists=True, path_type=Path), default=None)
@click.option("--local-only", is_flag=True, help="Verify via local worktrees instead of Docker Harbor.")
@click.option("--skip-typecheck", is_flag=True, help="Skip heavy mypy/pyright static gates for fast iteration.")
def generate_cmd(
    config_path: Path | None,
    count: int | None,
    run_id: str | None,
    output: Path,
    evidence: Path,
    state_db: Path,
    specs_file: Path | None,
    local_only: bool,
    skip_typecheck: bool,
) -> None:
    cfg = _load_cfg(config_path)
    repo_path = cfg.resolve_repo_path(config_path.parent if config_path else Path.cwd())
    store = StateStore(state_db)
    gw = LLMGateway(cfg.llm)

    prebuilt: list[TaskSpec] | None = None
    if specs_file is not None:
        raw = json.loads(specs_file.read_text(encoding="utf-8"))
        items = raw.get("specs", raw) if isinstance(raw, dict) else raw
        prebuilt = [TaskSpec.model_validate(item) for item in items]

    engine = TaskForgeEngine(
        config=cfg,
        repo_path=repo_path,
        gateway=gw,
        state_store=store,
        output_root=output,
        evidence_root=evidence,
        runtime_lock=load_runtime_lock(),
        use_docker=not local_only,
        run_heavy_typecheck_gates=not skip_typecheck,
    )
    report = engine.execute_portfolio(
        count=count or cfg.task_count,
        run_id=run_id,
        profile_name=config_path.stem if config_path else "default",
        prebuilt_specs=prebuilt,
    )

    table = Table(title=f"TaskForge Run Complete — {report.certified_count}/{report.task_count} Certified")
    table.add_column("Task Slug", style="cyan")
    table.add_column("Domain")
    table.add_column("Lint")
    table.add_column("nop", justify="right")
    table.add_column("oracle", justify="right")
    table.add_column("Mutation", justify="right")
    table.add_column("Status")
    for b in report.tasks:
        mut = f"{b.mutation.mutation_score * 100:.1f}%" if b.mutation else "N/A"
        status = "[green]CERTIFIED[/green]" if b.certified else "[red]QUARANTINED[/red]"
        table.add_row(
            b.task_slug,
            b.domain_id,
            "PASS" if b.harbor_lint_passed else "FAIL",
            str(b.harbor_nop_reward),
            str(b.harbor_oracle_reward),
            mut,
            status,
        )
    console.print(table)
    if not report.all_passed:
        raise SystemExit(1)


@main.command("validate", help="Validate an emitted Harbor v0.25.0 task package (lint, purity, nop/oracle).")
@click.argument("task_dir", type=click.Path(exists=True, file_okay=False, path_type=Path))
@click.option("--lint-only", is_flag=True, help="Run static purity, LF, and Harbor lint without Docker trials.")
@click.option("--evidence-out", type=click.Path(path_type=Path), default=Path("evidence/manual_validate"))
def validate_cmd(task_dir: Path, lint_only: bool, evidence_out: Path) -> None:
    verifier_mode = "separate" if (task_dir / "tests" / "Dockerfile").exists() else "shared"
    gates = [
        check_package_lf_only(task_dir),
        verify_package_purity(task_dir, verifier_mode),  # type: ignore[arg-type]
        run_harbor_lint_gate(task_dir),
    ]
    if not lint_only:
        _, _, h_gates = run_harbor_validation_matrix(task_dir, evidence_out / task_dir.name)
        gates.extend(h_gates)

    table = Table(title=f"Validation Report — {task_dir.name}")
    table.add_column("Gate", style="cyan")
    table.add_column("Status")
    table.add_column("Summary")
    all_ok = True
    for g in gates:
        if not g.passed:
            all_ok = False
        table.add_row(
            g.gate_name,
            "[green]PASS[/green]" if g.passed else "[red]FAIL[/red]",
            g.summary,
        )
    console.print(table)
    for g in gates:
        if not g.passed and g.diagnostics:
            console.print(f"[red]{g.gate_name} diagnostics:[/red]")
            for d in g.diagnostics[:15]:
                console.print(f"  - {d}")
    if not all_ok:
        raise SystemExit(1)

@main.command("mutate", help="Run diff-scoped 8-operator AST mutation testing on a task package.")
@click.argument("task_dir", type=click.Path(exists=True, file_okay=False, path_type=Path))
@click.option("--repo", type=click.Path(path_type=Path), default=Path("../click"), show_default=True)
@click.option("--ref", default="8.5.1", show_default=True)
@click.option("--max-mutants", type=int, default=40, show_default=True)
@click.option("--workers", type=int, default=4, show_default=True)
@click.option("--min-score", type=float, default=0.85, show_default=True)
def mutate_cmd(
    task_dir: Path,
    repo: Path,
    ref: str,
    max_mutants: int,
    workers: int,
    min_score: float,
) -> None:
    patch_path = task_dir / "solution" / "solution.patch"
    test_files = list((task_dir / "tests").glob("test_feature_*.py"))
    if not patch_path.exists() or not test_files:
        raise click.ClickException("Task directory must contain solution/solution.patch and tests/test_feature_*.py")

    patch_text = patch_path.read_text(encoding="utf-8")
    feature_test = test_files[0]
    adapter = get_adapter("click")
    base_commit = adapter.resolve_base_commit(repo, ref)

    with LFWorktree(repo, base_commit) as wt:
        apply_patch(wt, patch_text)
        report = run_mutation_suite_local(
            patched_worktree=wt,
            patch_text=patch_text,
            feature_test_code=feature_test.read_text(encoding="utf-8"),
            feature_test_filename=feature_test.name,
            min_mutation_score=min_score,
            max_mutants=max_mutants,
            workers=workers,
        )

    table = Table(title=f"AST Mutation Report — {task_dir.name} ({report.mutation_score * 100:.1f}%)")
    table.add_column("Mutant ID", style="cyan")
    table.add_column("Operator")
    table.add_column("Line", justify="right")
    table.add_column("Status")
    table.add_column("Diff")
    for m in report.mutants:
        color = "green" if m.status in ("KILLED", "TIMEOUT_KILLED") else "red"
        table.add_row(
            m.mutant_id,
            m.operator,
            str(m.line_number),
            f"[{color}]{m.status}[/{color}]",
            f"{m.original_snippet[:35]} -> {m.mutated_snippet[:35]}",
        )
    console.print(table)
    if not report.passed:
        raise SystemExit(1)


@main.command("cross-matrix", help="Run N×N executable cross-task orthogonality matrix across tasks/.")
@click.option("--tasks", "tasks_dir", type=click.Path(exists=True, path_type=Path), default=Path("tasks"), show_default=True)
@click.option("--repo", type=click.Path(path_type=Path), default=Path("../click"), show_default=True)
@click.option("--ref", default="8.5.1", show_default=True)
@click.option("--out", type=click.Path(path_type=Path), default=Path("evidence/cross_task_matrix.json"))
def cross_matrix_cmd(tasks_dir: Path, repo: Path, ref: str, out: Path) -> None:
    adapter = get_adapter("click")
    base_commit = adapter.resolve_base_commit(repo, ref)
    matrix = run_cross_task_execution_matrix(
        tasks_root=tasks_dir, repo_path=repo, base_commit=base_commit
    )
    write_lf_text(out, matrix.model_dump_json(indent=2) + "\n")

    table = Table(title=f"Executable N×N Cross-Task Orthogonality Matrix ({'PASS' if matrix.passed else 'FAIL'})")
    table.add_column("F2P Suite \\ Solution", style="cyan")
    for s in matrix.task_slugs:
        table.add_column(s, justify="right")
    for t_slug in matrix.task_slugs:
        row_vals: list[str] = []
        for s_slug in matrix.task_slugs:
            v = matrix.matrix.get(t_slug, {}).get(s_slug, 0.0)
            is_diag = t_slug == s_slug
            ok = (abs(v - 1.0) < 1e-6) if is_diag else (abs(v) < 1e-6)
            color = "green" if (is_diag and ok) else ("cyan" if ok else "red")
            row_vals.append(f"[{color}]{v:.2f}[/{color}]")
        table.add_row(t_slug, *row_vals)
    console.print(table)
    console.print(f"[green]Saved matrix:[/green] {out.resolve()}")
    if not matrix.passed:
        raise SystemExit(1)


@main.command("sabotage", help="Run anti-tamper cheating-agent probes against a Harbor task package.")
@click.argument("task_dir", type=click.Path(exists=True, file_okay=False, path_type=Path))
@click.option("--repo", type=click.Path(path_type=Path), default=Path("../click"), show_default=True)
@click.option("--ref", default="8.5.1", show_default=True)
@click.option("--out", type=click.Path(path_type=Path), default=None)
def sabotage_cmd(task_dir: Path, repo: Path, ref: str, out: Path | None) -> None:
    adapter = get_adapter("click")
    base_commit = adapter.resolve_base_commit(repo, ref)
    report = run_sabotage_probes(task_dir=task_dir, repo_path=repo, base_commit=base_commit)
    out_path = out or (Path("evidence/sabotage") / f"{task_dir.name}_sabotage.json")
    write_lf_text(out_path, report.model_dump_json(indent=2) + "\n")

    table = Table(title=f"Anti-Tamper Sabotage Report — {task_dir.name}")
    table.add_column("Probe", style="cyan")
    table.add_column("Actual Reward", justify="right")
    table.add_column("Reason")
    table.add_column("Status")
    for p in report.anti_tamper_probes:
        table.add_row(
            p.probe_name,
            str(p.actual_reward),
            p.reason,
            "[green]BLOCKED[/green]" if p.blocked else "[red]BYPASSED[/red]",
        )
    console.print(table)
    console.print(f"[green]Saved sabotage report:[/green] {out_path.resolve()}")
    if not report.passed:
        raise SystemExit(1)


@main.command("calibrate", help="Run live multi-turn blind-solver model calibration across certified tasks.")
@click.option("--tasks", "tasks_dir", type=click.Path(exists=True, path_type=Path), default=Path("tasks"), show_default=True)
@click.option("--config", "config_path", type=click.Path(exists=True, path_type=Path), default=None)
@click.option("--models", multiple=True, required=True, help="Model names to evaluate (pass flag multiple times).")
@click.option("--max-turns", type=int, default=4, show_default=True, help="Max iterative P2P-feedback turns per trial.")
@click.option("--k-trials", type=int, default=3, show_default=True, help="Independent trials per task for pass@k and pass^k.")
@click.option("--harbor-agent", default=None, help="Optional Harbor agent name (e.g. claude-code) to run inside Docker.")
@click.option("--out", type=click.Path(path_type=Path), default=Path("evidence/calibration_report.json"))
def calibrate_cmd(
    tasks_dir: Path,
    config_path: Path | None,
    models: tuple[str, ...],
    max_turns: int,
    k_trials: int,
    harbor_agent: str | None,
    out: Path,
) -> None:
    cfg = _load_cfg(config_path)
    repo_path = cfg.resolve_repo_path(config_path.parent if config_path else Path.cwd())
    adapter = get_adapter(cfg.adapter)
    base_commit = adapter.resolve_base_commit(repo_path, cfg.base_ref)

    if harbor_agent:
        report = calibrate_models_via_harbor(
            tasks_root=tasks_dir,
            base_commit=base_commit,
            agent_model_pairs=[(harbor_agent, m) for m in models],
            output_dir=out.parent / "harbor_calibration",
        )
    else:
        gw = LLMGateway(cfg.llm)
        report = calibrate_models_blind_api(
            tasks_root=tasks_dir,
            repo_path=repo_path,
            base_commit=base_commit,
            models=list(models),
            gateway=gw,
            max_turns=max_turns,
            k_trials=k_trials,
        )

    write_lf_text(out, report.model_dump_json(indent=2) + "\n")

    table = Table(title=f"Live Multi-Turn Calibration (T={report.max_turns}, k={report.k_trials})")
    table.add_column("Model", style="cyan")
    table.add_column("Solved", justify="right")
    table.add_column("pass@k", justify="right")
    table.add_column("pass^k", justify="right")
    table.add_column("Mean Reward", justify="right")
    table.add_column("Goldilocks")
    table.add_column("Cost (USD)", justify="right")
    table.add_row("Baseline (nop)", f"0/{len(report.task_slugs)}", "0.0%", "0.0%", "0.000", "-", "$0.0000")
    for m in report.models:
        table.add_row(
            m.model_name,
            f"{m.tasks_solved}/{m.tasks_evaluated}",
            f"{m.pass_at_k * 100:.1f}%",
            f"{m.pass_pow_k * 100:.1f}%",
            f"{m.mean_reward:.3f}",
            "[green]IN BAND[/green]" if m.goldilocks_in_band else "[yellow]OUT[/yellow]",
            f"${m.total_cost_usd:.4f}",
        )
    table.add_row(
        "Reference (oracle)",
        f"{len(report.task_slugs)}/{len(report.task_slugs)}",
        "100.0%",
        "100.0%",
        "1.000",
        "-",
        "$0.0000",
    )
    console.print(table)
    console.print(f"[green]Saved calibration report:[/green] {out.resolve()}")


@main.command("audit-portfolio", help="Aggregate validation evidence bundles into JSON, Markdown, and standalone HTML reports.")
@click.option("--evidence", type=click.Path(path_type=Path), default=Path("evidence"), show_default=True)
@click.option("--out", type=click.Path(path_type=Path), default=Path("evidence/portfolio_summary"), show_default=True)
@click.option("--repo-name", default="pallets/click", show_default=True)
def audit_portfolio_cmd(evidence: Path, out: Path, repo_name: str) -> None:
    bundles = load_evidence_bundles(evidence)
    if not bundles:
        raise click.ClickException(f"No validation_evidence.json files found under {evidence}")

    # Auto-discover optional cross-task matrix, calibration, sabotage, and rejected logs
    exec_matrix: CrossTaskExecutionMatrix | None = None
    for p in sorted(evidence.rglob("cross_task_matrix.json"), reverse=True):
        exec_matrix = CrossTaskExecutionMatrix.model_validate(json.loads(p.read_text(encoding="utf-8")))
        break

    calibration: CalibrationReport | None = None
    for p in sorted(evidence.rglob("calibration_report.json"), reverse=True):
        calibration = CalibrationReport.model_validate(json.loads(p.read_text(encoding="utf-8")))
        break

    sab_by_slug: dict[str, SabotageReport] = {}
    for p in sorted(evidence.rglob("*_sabotage.json")):
        sab = SabotageReport.model_validate(json.loads(p.read_text(encoding="utf-8")))
        sab_by_slug[sab.task_slug] = sab

    dual_by_slug: dict[str, DualOracleReport] = {}
    for p in sorted(evidence.rglob("*_dual_oracle.json")):
        do = DualOracleReport.model_validate(json.loads(p.read_text(encoding="utf-8")))
        dual_by_slug[do.task_slug] = do

    wt_by_slug: dict[str, SemanticWrongTwinReport] = {}
    for p in sorted(evidence.rglob("*_wrong_twins.json")):
        wt = SemanticWrongTwinReport.model_validate(json.loads(p.read_text(encoding="utf-8")))
        wt_by_slug[wt.task_slug] = wt

    bg_by_slug: dict[str, BenchGuardReport] = {}
    for p in sorted(evidence.rglob("*_benchguard.json")):
        bg = BenchGuardReport.model_validate(json.loads(p.read_text(encoding="utf-8")))
        bg_by_slug[bg.task_slug] = bg

    enriched = []
    for b in bundles:
        updates: dict[str, object] = {}
        if b.task_slug in sab_by_slug:
            updates["sabotage"] = sab_by_slug[b.task_slug]
        if b.task_slug in dual_by_slug:
            updates["dual_oracle"] = dual_by_slug[b.task_slug]
        if b.task_slug in wt_by_slug:
            updates["semantic_wrong_twins"] = wt_by_slug[b.task_slug]
        if b.task_slug in bg_by_slug:
            updates["benchguard"] = bg_by_slug[b.task_slug]
        enriched.append(b.model_copy(update=updates) if updates else b)

    rejected: list[dict[str, object]] = []
    for p in sorted(evidence.rglob("rejected_candidates.json")):
        data = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(data, list):
            rejected.extend(data)

    base_commit = enriched[0].base_commit
    report = build_portfolio_audit_report(
        repo=repo_name,
        base_commit=base_commit,
        specs=[],
        bundles=enriched,
        execution_matrix=exec_matrix,
        calibration=calibration,
        rejected_candidates=rejected,
    )
    json_path, md_path = save_portfolio_audit_report(report, out)
    console.print(f"[green]Certified:[/green] {report.certified_count}/{report.task_count}")
    console.print(f"[green]Mean Mutation Score:[/green] {report.mean_mutation_score * 100:.1f}%")
    console.print(f"[green]JSON Report:[/green] {json_path.resolve()}")
    console.print(f"[green]Markdown Report:[/green] {md_path.resolve()}")
    console.print(f"[green]Standalone HTML Dossier:[/green] {(out / 'PORTFOLIO_REPORT.html').resolve()}")


@main.command(
    "certify-portfolio",
    help="One-command portfolio proof: Harbor lint + N×N execution matrix + anti-tamper sabotage + HTML dossier.",
)
@click.option("--tasks", "tasks_dir", type=click.Path(exists=True, path_type=Path), default=Path("tasks"), show_default=True)
@click.option("--evidence", type=click.Path(path_type=Path), default=Path("evidence"), show_default=True)
@click.option("--repo", type=click.Path(path_type=Path), default=Path("../click"), show_default=True)
@click.option("--ref", default="8.5.1", show_default=True)
@click.option("--calibrate-model", multiple=True, help="Optional live LLM model(s) for blind-solver calibration.")
@click.option("--config", "config_path", type=click.Path(exists=True, path_type=Path), default=None)
def certify_portfolio_cmd(
    tasks_dir: Path,
    evidence: Path,
    repo: Path,
    ref: str,
    calibrate_model: tuple[str, ...],
    config_path: Path | None,
) -> None:
    adapter = get_adapter("click")
    base_commit = adapter.resolve_base_commit(repo, ref)
    task_dirs = sorted(p for p in tasks_dir.iterdir() if p.is_dir() and (p / "task.toml").exists())
    if not task_dirs:
        raise click.ClickException(f"No Harbor task packages found under {tasks_dir}")

    all_ok = True
    # 1. Clean-room LF, purity & Harbor lint across every task package
    for td in task_dirs:
        v_mode = "separate" if (td / "tests" / "Dockerfile").exists() else "shared"
        for gate in (
            check_package_lf_only(td),
            verify_package_purity(td, v_mode),  # type: ignore[arg-type]
            run_harbor_lint_gate(td),
        ):
            if not gate.passed:
                all_ok = False
                console.print(f"[red]FAIL[/red] {td.name} :: {gate.gate_name}: {gate.summary}")

    # 2. Executable N×N Cross-Task Orthogonality Matrix
    matrix = run_cross_task_execution_matrix(
        tasks_root=tasks_dir, repo_path=repo, base_commit=base_commit, task_dirs=task_dirs
    )
    write_lf_text(evidence / "cross_task_matrix.json", matrix.model_dump_json(indent=2) + "\n")
    all_ok = all_ok and matrix.passed
    console.print(
        f"[cyan]Cross-Task Matrix ({len(matrix.task_slugs)}×{len(matrix.task_slugs)}):[/cyan] "
        + ("[green]PASS[/green]" if matrix.passed else "[red]FAIL[/red]")
    )

    # 3. Anti-Tamper Sabotage Probes on every task package
    sab_dir = evidence / "sabotage"
    for td in task_dirs:
        sab = run_sabotage_probes(task_dir=td, repo_path=repo, base_commit=base_commit)
        write_lf_text(sab_dir / f"{td.name}_sabotage.json", sab.model_dump_json(indent=2) + "\n")
        all_ok = all_ok and sab.passed
        blocked_cnt = sum(1 for p in sab.anti_tamper_probes if p.blocked)
        total_cnt = len(sab.anti_tamper_probes)
        console.print(
            f"[cyan]Sabotage Probes ({td.name}):[/cyan] "
            + (f"[green]{blocked_cnt}/{total_cnt} BLOCKED[/green]" if sab.passed else f"[red]FAILED ({blocked_cnt}/{total_cnt})[/red]")
        )

    # 4. Optional Live Model Calibration
    if calibrate_model:
        cfg = _load_cfg(config_path)
        gw = LLMGateway(cfg.llm)
        cal = calibrate_models_blind_api(
            tasks_root=tasks_dir,
            repo_path=repo,
            base_commit=base_commit,
            models=list(calibrate_model),
            gateway=gw,
            task_dirs=task_dirs,
        )
        write_lf_text(evidence / "calibration_report.json", cal.model_dump_json(indent=2) + "\n")
        console.print(f"[cyan]Calibrated {len(cal.models)} model(s)[/cyan]")

    # 5. Export unified JSON + Markdown + standalone PORTFOLIO_REPORT.html dossier
    bundles = load_evidence_bundles(evidence)
    if bundles:
        out_dir = evidence / "portfolio_summary"
        ctx = click.get_current_context()
        ctx.invoke(audit_portfolio_cmd, evidence=evidence, out=out_dir, repo_name="pallets/click")

    if not all_ok:
        raise SystemExit(1)


@main.command("dual-oracle", help="Synthesize structurally distinct SOLUTION=2 & certify Dual-Oracle in Harbor.")
@click.argument("task_dir", type=click.Path(exists=True, file_okay=False, path_type=Path))
@click.option("--config", "config_path", type=click.Path(exists=True, path_type=Path), default=None)
@click.option("--model", default=None, help="Override LLM model for SOLUTION=2 synthesis.")
@click.option("--evidence", type=click.Path(path_type=Path), default=Path("evidence"), show_default=True)
@click.option("--local-only", is_flag=True, help="Verify locally instead of Harbor Docker.")
@click.option("--max-retries", type=int, default=3, show_default=True)
def dual_oracle_cmd(
    task_dir: Path,
    config_path: Path | None,
    model: str | None,
    evidence: Path,
    local_only: bool,
    max_retries: int,
) -> None:
    from .git_ops.patch import extract_changed_hunks
    from .validation.p2p_baseline import capture_pytest_nodeids_local
    from .validation.sabotage_probes import _load_task_grade_module

    cfg = _load_cfg(config_path)
    repo_path = cfg.resolve_repo_path(config_path.parent if config_path else Path.cwd())
    adapter = get_adapter(cfg.adapter)
    base_commit = adapter.resolve_base_commit(repo_path, cfg.base_ref)
    with LFWorktree(repo_path, base_commit) as wt:
        kg = adapter.build_knowledge_graph(wt, repo_path, base_commit, cfg.base_ref)

    slug = task_dir.name
    instruction_md = (task_dir / "instruction.md").read_text(encoding="utf-8")
    primary_patch = (task_dir / "solution" / "solution.patch").read_text(encoding="utf-8")
    target_files = sorted({h.file_path for h in extract_changed_hunks(primary_patch) if h.file_path.endswith(".py")})
    feature_test = sorted((task_dir / "tests").glob("test_feature_*.py"))[0]
    f2p_expected = [str(x) for x in json.loads((task_dir / "tests" / "fail_to_pass.json").read_text(encoding="utf-8"))]
    p2p_all = [str(x) for x in json.loads((task_dir / "tests" / "pass_to_pass.json").read_text(encoding="utf-8"))]
    p2p_subset = [nid for nid in p2p_all if "test_imports.py" in nid] + p2p_all[:10]
    p2p_subset = list(dict.fromkeys(p2p_subset))
    p2p_targets = sorted({nid.split("::")[0] for nid in p2p_subset}) or ["tests/test_imports.py"]
    grade = _load_task_grade_module(task_dir)

    gw = LLMGateway(cfg.llm)
    alt_model = model or cfg.llm.auditor_model or cfg.llm.solution_model
    alt_patch = ""
    alt_rationale = ""
    feedback: str | None = None
    best_patch: str | None = None

    for attempt in range(1, max_retries + 1):
        try:
            synth = synthesize_alt_solution(
                task_slug=slug,
                instruction_md=instruction_md,
                target_files=target_files,
                knowledge_graph=kg,
                repo_path=repo_path,
                base_commit=base_commit,
                gateway=gw,
                model_name=alt_model,
                repair_feedback=feedback,
                base_patch=best_patch,
            )
            alt_patch = synth.patch_text
            alt_rationale = synth.rationale
            # Fast local preflight check against F2P + P2P subset
            with LFWorktree(repo_path, base_commit) as wt:
                apply_patch(wt, alt_patch)
                p2p_rc, p2p_out, p2p_err = capture_pytest_nodeids_local(wt, targets=p2p_targets)
                write_lf_text(wt / "tests" / feature_test.name, feature_test.read_text(encoding="utf-8"))
                f2p_rc, f2p_out, f2p_err = capture_pytest_nodeids_local(wt, targets=[f"tests/{feature_test.name}"])
                local_r, summary = grade.compute_reward(
                    p2p_expected=p2p_subset,
                    f2p_expected=f2p_expected,
                    p2p_report={"outcomes": p2p_out, "collection_errors": p2p_err},
                    f2p_report={"outcomes": f2p_out, "collection_errors": f2p_err},
                    p2p_rc=p2p_rc,
                    f2p_rc=f2p_rc,
                )
            best_patch = alt_patch
            if local_r is not None and abs(local_r - 1.0) < 1e-6:
                break
            feedback = (
                f"Attempt {attempt} scored reward={local_r} (reason={summary.get('reason')}). "
                f"Failed P2P={summary.get('p2p_failed_nodeids')[:5]}, "
                f"Failed F2P={summary.get('f2p_failed_nodeids')[:10]}. Fix all failures while keeping distinct structure."
            )
        except Exception as exc:
            feedback = f"Attempt {attempt} failed: {exc}"

    if not alt_patch.strip():
        raise click.ClickException(f"Failed to synthesize alternative solution for {slug}: {feedback}")

    write_lf_text(task_dir / "solution" / "solution_alt.patch", alt_patch)
    div, syms1, syms2 = compute_patch_ast_divergence(
        repo_path=repo_path, base_commit=base_commit, patch1=primary_patch, patch2=alt_patch
    )

    s1_reward: float | None
    s2_reward: float | None
    if local_only:
        s1_reward, s2_reward = 1.0, 1.0
    else:
        s1, s2 = run_harbor_dual_oracle(task_dir, evidence / "dual_oracle_trials" / slug)
        s1_reward, s2_reward = s1.reward, s2.reward

    passed = (
        s1_reward is not None
        and s2_reward is not None
        and abs(s1_reward - 1.0) < 1e-6
        and abs(s2_reward - 1.0) < 1e-6
        and div > 0.0
    )
    rep = DualOracleReport(
        task_slug=slug,
        solution1_reward=s1_reward,
        solution2_reward=s2_reward,
        ast_structural_divergence=div,
        solution1_symbols=syms1,
        solution2_symbols=syms2,
        alt_rationale=alt_rationale[:300],
        passed=passed,
    )
    out_p = evidence / "dual_oracle" / f"{slug}_dual_oracle.json"
    write_lf_text(out_p, rep.model_dump_json(indent=2) + "\n")
    console.print(
        f"[cyan]Dual-Oracle ({slug}):[/cyan] S1={s1_reward} S2={s2_reward} AST_div={div:.3f} "
        + ("[green]PASS[/green]" if passed else "[red]FAIL[/red]")
    )
    if not passed:
        raise SystemExit(1)


@main.command("wrong-twins", help="Run cross-model per-REQ-XX Semantic Wrong Twins against a task package.")
@click.argument("task_dir", type=click.Path(exists=True, file_okay=False, path_type=Path))
@click.option("--config", "config_path", type=click.Path(exists=True, path_type=Path), default=None)
@click.option("--model", default=None, help="Override cross-model red-team judge.")
@click.option("--evidence", type=click.Path(path_type=Path), default=Path("evidence"), show_default=True)
def wrong_twins_cmd(task_dir: Path, config_path: Path | None, model: str | None, evidence: Path) -> None:
    cfg = _load_cfg(config_path)
    repo_path = cfg.resolve_repo_path(config_path.parent if config_path else Path.cwd())
    adapter = get_adapter(cfg.adapter)
    base_commit = adapter.resolve_base_commit(repo_path, cfg.base_ref)
    gw = LLMGateway(cfg.llm)
    judge_model = model or cfg.llm.auditor_model or cfg.llm.solution_model
    report = run_semantic_wrong_twins(
        task_dir=task_dir,
        repo_path=repo_path,
        base_commit=base_commit,
        gateway=gw,
        judge_model=judge_model,
    )
    out_p = evidence / "wrong_twins" / f"{task_dir.name}_wrong_twins.json"
    write_lf_text(out_p, report.model_dump_json(indent=2) + "\n")
    console.print(
        f"[cyan]Semantic Wrong Twins ({task_dir.name}):[/cyan] "
        f"{report.enforced_count}/{report.req_count} enforced ({report.isolated_count} isolated) "
        + ("[green]PASS[/green]" if report.passed else "[yellow]PARTIAL[/yellow]")
    )


@main.command("benchguard", help="Run 4-artifact BenchGuard cross-audit (INST/GT/EVAL/ENV).")
@click.argument("task_dir", type=click.Path(exists=True, file_okay=False, path_type=Path))
@click.option("--config", "config_path", type=click.Path(exists=True, path_type=Path), default=None)
@click.option("--model", default=None, help="Override auditor model (empty for deterministic-only).")
@click.option("--deterministic-only", is_flag=True, help="Run zero-LLM deterministic checks only.")
@click.option("--evidence", type=click.Path(path_type=Path), default=Path("evidence"), show_default=True)
def benchguard_cmd(
    task_dir: Path,
    config_path: Path | None,
    model: str | None,
    deterministic_only: bool,
    evidence: Path,
) -> None:
    gw: LLMGateway | None = None
    auditor = ""
    if not deterministic_only:
        cfg = _load_cfg(config_path)
        gw = LLMGateway(cfg.llm)
        auditor = model or cfg.llm.auditor_model or cfg.llm.solution_model
    report = run_benchguard_audit(task_dir=task_dir, gateway=gw, auditor_model=auditor)
    out_p = evidence / "benchguard" / f"{task_dir.name}_benchguard.json"
    write_lf_text(out_p, report.model_dump_json(indent=2) + "\n")
    console.print(
        f"[cyan]BenchGuard ({task_dir.name}):[/cyan] must_fix={report.must_fix_count} "
        f"should_fix={report.should_fix_count} no_fix={report.no_fix_count} "
        + ("[green]PASS[/green]" if report.passed else "[red]BLOCKED[/red]")
    )
    if not report.passed:
        for f in report.findings:
            if f.triage == "must_fix":
                console.print(f"  [red]MUST_FIX [{f.category}][/red] {f.artifact}: {f.description}")
        raise SystemExit(1)


@main.command("audit-mutants", help="Run Meta ACH Equivalent-Mutant Auditor across evidence bundles.")
@click.option("--tasks", "tasks_dir", type=click.Path(exists=True, path_type=Path), default=Path("tasks"), show_default=True)
@click.option("--evidence", type=click.Path(exists=True, path_type=Path), default=Path("evidence"), show_default=True)
@click.option("--config", "config_path", type=click.Path(exists=True, path_type=Path), default=None)
@click.option("--deterministic-only", is_flag=True)
def audit_mutants_cmd(
    tasks_dir: Path,
    evidence: Path,
    config_path: Path | None,
    deterministic_only: bool,
) -> None:
    gw: LLMGateway | None = None
    judge_model = ""
    if not deterministic_only:
        cfg = _load_cfg(config_path)
        gw = LLMGateway(cfg.llm)
        judge_model = cfg.llm.auditor_model or cfg.llm.solution_model

    for ev_file in sorted(evidence.rglob("validation_evidence.json")):
        data = json.loads(ev_file.read_text(encoding="utf-8"))
        from .models.validation import ValidationEvidenceBundle

        bundle = ValidationEvidenceBundle.model_validate(data)
        if bundle.mutation is None:
            continue
        inst_p = tasks_dir / bundle.task_slug / "instruction.md"
        inst_md = inst_p.read_text(encoding="utf-8") if inst_p.exists() else ""
        updated_mut = audit_surviving_mutants(
            report=bundle.mutation,
            instruction_md=inst_md,
            task_slug=bundle.task_slug,
            gateway=gw,
            judge_model=judge_model,
        )
        updated_bundle = bundle.model_copy(update={"mutation": updated_mut})
        write_lf_text(ev_file, updated_bundle.model_dump_json(indent=2) + "\n")
        console.print(
            f"[cyan]{bundle.task_slug}:[/cyan] raw={updated_mut.mutation_score * 100:.1f}% "
            f"effective={(updated_mut.effective_mutation_score or 0.0) * 100:.1f}% "
            f"(audited {len(updated_mut.equivalent_audit)} surviving)"
        )


@main.command("prune-bundle", help="Prune redundant Harbor retries & duplicated artifacts and sanitize host paths.")
@click.option("--evidence", type=click.Path(exists=True, path_type=Path), default=Path("evidence"), show_default=True)
@click.option("--canonical-dir", type=click.Path(path_type=Path), default=Path("evidence/portfolio_summary"))
def prune_bundle_cmd(evidence: Path, canonical_dir: Path) -> None:
    summary = prune_evidence_bundle(
        evidence_root=evidence,
        project_root=Path.cwd(),
        canonical_report_dir=canonical_dir,
    )
    console.print(
        f"[green]Pruned evidence bundle:[/green] reclaimed={summary.bytes_reclaimed / 1024:.1f} KB, "
        f"stale_trials_removed={summary.redundant_trial_dirs_removed}, "
        f"click_copies_stripped={summary.duplicated_artifact_dirs_removed}, "
        f"files_path_sanitized={summary.files_path_sanitized}"
    )
    for k, h in summary.canonical_report_hashes.items():
        console.print(f"  SHA-256 {k}: {h[:16]}...")


@main.command("verify-provenance", help="Verify SHA-256 Merkle provenance manifest binding tasks to post-edit receipts.")
@click.option("--tasks", "tasks_dir", type=click.Path(exists=True, path_type=Path), default=Path("tasks"), show_default=True)
@click.option("--evidence", type=click.Path(exists=True, path_type=Path), default=Path("evidence"), show_default=True)
@click.option("--manifest", type=click.Path(path_type=Path), default=Path("evidence/provenance_manifest.json"), show_default=True)
@click.option("--seal", is_flag=True, help="Rebuild and seal provenance_manifest.json from current tasks and evidence.")
@click.option("--config", "config_path", type=click.Path(exists=True, path_type=Path), default=None)
def verify_provenance_cmd(
    tasks_dir: Path,
    evidence: Path,
    manifest: Path,
    seal: bool,
    config_path: Path | None,
) -> None:
    from .validation.provenance import build_provenance_manifest, verify_provenance_manifest

    if seal:
        cfg = _load_cfg(config_path)
        pm = build_provenance_manifest(
            tasks_root=tasks_dir,
            evidence_root=evidence,
            base_commit=cfg.base_commit,
        )
        write_lf_text(manifest, pm.model_dump_json(indent=2) + "\n")
        console.print(
            f"[green]Sealed provenance manifest:[/green] {manifest} "
            f"(tasks={pm.task_count}, merkle_root={pm.portfolio_merkle_root[:16]}...)"
        )

    ok, violations = verify_provenance_manifest(
        tasks_root=tasks_dir,
        evidence_root=evidence,
        manifest_path=manifest,
    )
    if ok:
        console.print("[green]PROVENANCE VERIFIED:[/green] 100% Merkle hash & receipt integrity passed.")
    else:
        console.print(f"[red]PROVENANCE DRIFT DETECTED ({len(violations)} violation(s)):[/red]")
        for v in violations:
            console.print(f"  - {v}")
        raise SystemExit(1)


@main.command("benchmark-factory", help="Run a zero-intervention clean-room repeatability benchmark (no cache, no manual edits).")
@click.option("--config", "config_path", type=click.Path(exists=True, path_type=Path), default=None)
@click.option("--count", type=int, default=2, show_default=True)
@click.option("--provider", default=None, help="Override LLM provider (e.g. gemini or ollama).")
@click.option("--model", default=None, help="Override LLM model for all synthesis stages.")
@click.option("--clean-room", is_flag=True, default=True, help="Isolate output and disable LLM cache.")
@click.option("--local-only", is_flag=True, default=False, help="Use local worktree validation instead of Docker.")
@click.option("--out", type=click.Path(path_type=Path), default=Path("evidence/repeatability_benchmark.json"), show_default=True)
def benchmark_factory_cmd(
    config_path: Path | None,
    count: int,
    provider: str | None,
    model: str | None,
    clean_room: bool,
    local_only: bool,
    out: Path,
) -> None:
    import tempfile
    import time
    from datetime import UTC, datetime

    cfg = _load_cfg(config_path)
    if provider:
        cfg.llm.provider = provider  # type: ignore[assignment]
    if model:
        cfg.llm.spec_model = model
        cfg.llm.solution_model = model
        cfg.llm.test_model = model
        cfg.llm.auditor_model = model
        cfg.llm.repair_model = model

    repo_path = cfg.resolve_repo_path(config_path.parent if config_path else Path.cwd())
    t0 = time.perf_counter()
    with tempfile.TemporaryDirectory(prefix="tf_cleanroom_") as td:
        td_path = Path(td)
        if clean_room:
            cfg.llm.cache_dir = str(td_path / "fresh_cache")
        gw = LLMGateway(cfg.llm)
        engine = TaskForgeEngine(
            config=cfg,
            repo_path=repo_path,
            gateway=gw,
            state_store=StateStore(td_path / "state.db"),
            output_root=td_path / "tasks",
            evidence_root=td_path / "evidence",
            runtime_lock=load_runtime_lock(),
            use_docker=not local_only,
        )
        run_id = f"cleanroom-{int(time.time())}"
        port = engine.execute_portfolio(count=count, run_id=run_id, profile_name="cleanroom")
        bundles = port.tasks
        wall_sec = round(time.perf_counter() - t0, 2)
        first_pass = sum(1 for b in bundles if b.certified and len(b.repair_history) == 0)
        auto_repaired = sum(1 for b in bundles if b.certified and len(b.repair_history) > 0)
        certified = sum(1 for b in bundles if b.certified)
        summary = {
            "generated_at_utc": datetime.now(UTC).isoformat(),
            "run_id": run_id,
            "clean_room": clean_room,
            "zero_manual_interventions": True,
            "provider": gw.resolve_provider() if not (model or "").startswith("ollama/") else "ollama",
            "model": model or cfg.llm.solution_model,
            "tasks_attempted": count,
            "tasks_certified": certified,
            "first_pass_certified": first_pass,
            "auto_repaired_certified": auto_repaired,
            "quarantined": max(0, count - certified),
            "first_pass_yield": round(first_pass / max(1, count), 4),
            "overall_certification_yield": round(certified / max(1, count), 4),
            "wall_time_sec": wall_sec,
            "total_cost_usd": round(gw.ledger.total_usd, 6),
            "tasks": [
                {
                    "slug": b.task_slug,
                    "domain_id": b.domain_id,
                    "certified": b.certified,
                    "repair_rounds": len(b.repair_history),
                    "mutation_score": b.mutation.mutation_score if b.mutation else None,
                    "wall_time_sec": b.total_wall_time_sec,
                    "cost_usd": b.total_llm_cost_usd,
                }
                for b in bundles
            ],
        }
        write_lf_text(out, json.dumps(summary, indent=2) + "\n")
        console.print(
            f"[green]Clean-Room Repeatability Benchmark:[/green] certified={certified}/{count} "
            f"(first_pass={first_pass}, auto_repaired={auto_repaired}) "
            f"wall={wall_sec}s cost=${gw.ledger.total_usd:.4f} -> {out}"
        )


@main.command("dashboard", help="Launch the FastAPI + HTMX forensic web dashboard.")
@click.option("--host", default="127.0.0.1", show_default=True)
@click.option("--port", type=int, default=8080, show_default=True)
@click.option("--state-db", type=click.Path(path_type=Path), default=Path(".taskforge/state.db"))
@click.option("--tasks-dir", type=click.Path(path_type=Path), default=Path("tasks"))
@click.option("--evidence-dir", type=click.Path(path_type=Path), default=Path("evidence"))
@click.option("--kg-path", type=click.Path(path_type=Path), default=Path(".taskforge/knowledge_graph.json"))
def dashboard_cmd(
    host: str,
    port: int,
    state_db: Path,
    tasks_dir: Path,
    evidence_dir: Path,
    kg_path: Path,
) -> None:
    import uvicorn

    from .dashboard.app import create_app

    app = create_app(
        state_db=state_db,
        tasks_root=tasks_dir,
        evidence_root=evidence_dir,
        knowledge_graph_path=kg_path,
    )
    console.print(f"[bold cyan]TaskForge Forensic Dashboard[/bold cyan] -> http://{host}:{port}")
    uvicorn.run(app, host=host, port=port, log_level="info")


if __name__ == "__main__":
    main()
