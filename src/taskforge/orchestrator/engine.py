"""12-state checkpointed Finite-State Machine pipeline engine with bounded FMEA auto-repair."""

from __future__ import annotations

import json
import time
import uuid
from pathlib import Path

from ..adapters.click_adapter import ClickAdapter
from ..adapters.registry import get_adapter
from ..config import FactoryConfig, load_runtime_lock
from ..git_ops.patch import apply_patch, check_patch_applies, extract_changed_hunks, write_lf_text
from ..git_ops.worktree import LFWorktree
from ..llm.client import LLMGateway
from ..models.knowledge import RepoKnowledgeGraph
from ..models.package import HarborRuntimeLock
from ..models.state import (
    PipelineRunState,
    RepairAttempt,
    TaskLifecycleState,
    TaskRunRecord,
)
from ..models.task_spec import TaskSpec
from ..models.validation import GateResult, MutationReport, PortfolioAuditReport, ValidationEvidenceBundle
from ..packaging.harbor_builder import build_harbor_package, feature_test_filename_for_slug
from ..planning.diversity import score_candidate_orthogonality
from ..planning.planner import OrthogonalPlanner
from ..synthesis.contract_builder import apply_counterfactual_clarifications, generate_instruction_md
from ..synthesis.solution_builder import SynthesizedSolution, synthesize_solution
from ..synthesis.test_builder import strengthen_tests_for_mutants, synthesize_blind_tests
from ..synthesis.traceability import analyze_traceability, run_counterfactual_audit
from ..validation.evidence import (
    build_portfolio_audit_report,
    save_evidence_bundle,
    save_portfolio_audit_report,
)
from ..validation.harbor_runner import run_harbor_validation_matrix
from ..validation.mutation import run_mutation_suite_local
from ..validation.p2p_baseline import (
    capture_pytest_nodeids_local,
    capture_pytest_with_output,
    load_or_capture_p2p_baseline,
)
from ..validation.random_order import run_random_order_gate_local
from ..validation.static_gates import (
    check_feature_test_hygiene,
    check_package_lf_only,
    check_python_security_ast,
    run_harbor_lint_gate,
    verify_package_purity,
)
from .state_store import StateStore, utc_now_iso


class TaskForgeEngine:
    """Executes the end-to-end 12-state coding task factory pipeline with checkpointing & auto-repair."""

    def __init__(
        self,
        *,
        config: FactoryConfig,
        repo_path: Path,
        gateway: LLMGateway,
        state_store: StateStore,
        output_root: Path = Path("tasks"),
        evidence_root: Path = Path("evidence"),
        runtime_lock: HarborRuntimeLock | None = None,
        use_docker: bool = True,
        run_heavy_typecheck_gates: bool = True,
        base_image_override: str | None = None,
    ) -> None:
        self.config = config
        self.repo_path = repo_path.resolve()
        self.gateway = gateway
        self.state_store = state_store
        self.output_root = output_root.resolve()
        self.evidence_root = evidence_root.resolve()
        self.runtime_lock = runtime_lock or load_runtime_lock()
        self.use_docker = use_docker
        self.run_heavy_typecheck_gates = run_heavy_typecheck_gates
        self.base_image_override = base_image_override

    def _transition(
        self,
        run_id: str,
        rec: TaskRunRecord,
        new_state: TaskLifecycleState,
        message: str,
        *,
        error: str | None = None,
    ) -> TaskRunRecord:
        updated = rec.model_copy(
            update={
                "state": new_state,
                "last_error": error,
                "updated_at_utc": utc_now_iso(),
            }
        )
        self.state_store.upsert_task(run_id, updated)
        self.state_store.append_event(
            run_id=run_id,
            task_slug=rec.task_slug,
            state=new_state,
            event_type="state_transition",
            message=message,
        )
        return updated

    def build_knowledge_graph(self) -> RepoKnowledgeGraph:
        adapter = get_adapter(self.config.adapter)
        base_commit = adapter.resolve_base_commit(self.repo_path, self.config.base_ref)
        with LFWorktree(self.repo_path, base_commit) as wt:
            return adapter.build_knowledge_graph(
                wt, self.repo_path, base_commit, self.config.base_ref
            )

    def _local_nop_and_oracle_verify(
        self,
        *,
        base_commit: str,
        solution_patch: str,
        feature_test_code: str,
        feature_test_filename: str,
        p2p_nodeids: list[str],
    ) -> tuple[float, float, list[str], list[GateResult]]:
        """Offline local verification mirroring Harbor's two-process nop (0.0) & oracle (1.0) matrix."""
        gates: list[GateResult] = []
        # 1. Baseline nop on unmodified worktree
        t0 = time.perf_counter()
        with LFWorktree(self.repo_path, base_commit) as wt_nop:
            test_dest = wt_nop / "tests" / feature_test_filename
            write_lf_text(test_dest, feature_test_code)
            nop_rc, nop_outcomes, nop_col_errs = capture_pytest_nodeids_local(
                wt_nop, targets=[f"tests/{feature_test_filename}"]
            )
        f2p_nodeids = sorted(nop_outcomes.keys())
        nop_passed = sum(1 for v in nop_outcomes.values() if v == "passed")
        nop_reward = 0.0 if (nop_passed == 0 and not nop_col_errs and f2p_nodeids) else (
            round(nop_passed / max(1, len(f2p_nodeids)), 4) if f2p_nodeids else 1.0
        )
        nop_passed_nodeids = [nid for nid, status in sorted(nop_outcomes.items()) if status == "passed"]
        nop_ok = nop_reward == 0.0 and len(f2p_nodeids) > 0 and not nop_col_errs
        gates.append(
            GateResult(
                gate_name="local_nop_baseline",
                passed=nop_ok,
                duration_sec=round(time.perf_counter() - t0, 3),
                summary=f"nop reward={nop_reward} ({nop_passed}/{len(f2p_nodeids)} F2P passed, rc={nop_rc})",
                diagnostics=nop_col_errs
                if nop_col_errs
                else (
                    []
                    if nop_ok
                    else [
                        f"Expected 0 F2P passes on unmodified baseline, got {nop_passed}. "
                        f"Tests that unexpectedly PASSED on baseline: {nop_passed_nodeids}. "
                        "Every F2P test (including backward-compat tests) MUST assert at least one "
                        "newly added API attribute/parameter/method/class so it fails on unmodified Click 8.5.1!"
                    ]
                ),
            )
        )

        # 2. Oracle on patched worktree (F2P + P2P regression subset/full)
        t1 = time.perf_counter()
        with LFWorktree(self.repo_path, base_commit) as wt_ora:
            apply_patch(wt_ora, solution_patch)
            # Process 1: Untouched P2P regression suite (if provided and non-empty)
            p2p_failed: list[str] = []
            if p2p_nodeids:
                p2p_targets = (
                    sorted({nid.split("::")[0] for nid in p2p_nodeids})
                    if len(p2p_nodeids) <= 50
                    else ["tests"]
                )
                _, p2p_actual, p2p_errs = capture_pytest_nodeids_local(
                    wt_ora,
                    targets=p2p_targets,
                    extra_pytest_args=["-m", "not stress"],
                )
                if p2p_errs:
                    p2p_failed = p2p_errs
                else:
                    # On Windows local preflight (when Linux Docker grades the authoritative 2,410 P2P suite),
                    # POSIX-only tests (e.g. zsh completion) are legitimately "skipped" on win32; only flag real failures.
                    allowed_local = {"passed", "skipped"} if self.use_docker else {"passed"}
                    p2p_failed = [nid for nid in p2p_nodeids if p2p_actual.get(nid) not in allowed_local]

            # Process 2: Feature tests
            test_dest = wt_ora / "tests" / feature_test_filename
            write_lf_text(test_dest, feature_test_code)
            ora_rc, ora_outcomes, ora_col_errs, ora_output = capture_pytest_with_output(
                wt_ora, targets=[f"tests/{feature_test_filename}"]
            )

        if not f2p_nodeids and ora_outcomes:
            f2p_nodeids = sorted(ora_outcomes.keys())

        ora_f2p_failed = [nid for nid in f2p_nodeids if ora_outcomes.get(nid) != "passed"]
        ora_passed_cnt = len(f2p_nodeids) - len(ora_f2p_failed)
        if p2p_failed or ora_col_errs:
            oracle_reward = 0.0
        elif f2p_nodeids and ora_passed_cnt == len(f2p_nodeids):
            oracle_reward = 1.0
        else:
            oracle_reward = round(ora_passed_cnt / max(1, len(f2p_nodeids)), 4)

        ora_ok = oracle_reward == 1.0 and not p2p_failed and not ora_col_errs
        diags: list[str] = []
        if p2p_failed:
            diags.append(f"P2P regressions ({len(p2p_failed)}): {p2p_failed[:10]}")
        if ora_col_errs:
            diags.append(f"F2P collection errors: {ora_col_errs[:10]}")
        if ora_f2p_failed:
            diags.append(f"F2P failures ({len(ora_f2p_failed)}): {ora_f2p_failed[:10]}")
            if ora_output:
                diags.append(f"PYTEST TRACEBACK:\n{ora_output[-2500:]}")

        gates.append(
            GateResult(
                gate_name="local_oracle_solution",
                passed=ora_ok,
                duration_sec=round(time.perf_counter() - t1, 3),
                summary=f"oracle reward={oracle_reward} (F2P {ora_passed_cnt}/{len(f2p_nodeids)}, P2P fails={len(p2p_failed)}, rc={ora_rc})",
                diagnostics=diags,
            )
        )
        return nop_reward, oracle_reward, f2p_nodeids, gates

    def execute_portfolio(
        self,
        *,
        count: int | None = None,
        run_id: str | None = None,
        profile_name: str = "default",
        prebuilt_specs: list[TaskSpec] | None = None,
        p2p_override: list[str] | None = None,
    ) -> PortfolioAuditReport:
        """Run the full 12-state factory pipeline for `count` tasks and emit certified evidence."""
        rid = run_id or f"run-{uuid.uuid4().hex[:8]}"
        kg = self.build_knowledge_graph()
        adapter = get_adapter(self.config.adapter)
        target_count = count or self.config.task_count

        # Wire cost ledger updates straight into SQLite WAL
        self.gateway._cost_callback = lambda entry: self.state_store.record_cost(rid, entry)

        existing_run = self.state_store.get_run(rid)
        if existing_run is None:
            self.state_store.create_run(
                PipelineRunState(
                    run_id=rid,
                    base_commit=kg.base_commit,
                    profile=profile_name,
                    repo_path=str(self.repo_path),
                    target_count=target_count,
                    status="running",
                )
            )

        # Capture or load baseline P2P nodeids once for the whole portfolio
        if p2p_override is not None:
            p2p_nodeids = list(p2p_override)
        else:
            with LFWorktree(self.repo_path, kg.base_commit) as wt_base:
                p2p_nodeids = load_or_capture_p2p_baseline(
                    wt_base,
                    cache_path=Path(".taskforge") / f"p2p_baseline_{kg.base_commit[:12]}.json",
                    base_commit=kg.base_commit,
                )

        # Stage 1: Orthogonal Planning (unless caller passed prebuilt specs)
        rejected_candidates: list[dict[str, object]] = []
        if prebuilt_specs is not None:
            specs = list(prebuilt_specs)
        else:
            planner = OrthogonalPlanner(
                gateway=self.gateway, config=self.config, knowledge_graph=kg
            )
            planned = planner.plan_portfolio(count=target_count)
            specs = planned.specs
            for entry in planned.rejection_log:
                rejected_candidates.append({"stage": "orthogonal_planning", **entry})

        run_evidence_dir = self.evidence_root / rid
        run_evidence_dir.mkdir(parents=True, exist_ok=True)
        rejected_dir = run_evidence_dir / "rejected"
        rejected_dir.mkdir(parents=True, exist_ok=True)

        accepted_specs: list[TaskSpec] = []
        actual_symbols_by_slug: dict[str, list[str]] = {}
        bundles: list[ValidationEvidenceBundle] = []

        for spec in specs:
            existing_rec = self.state_store.get_task(rid, spec.slug)
            if existing_rec and existing_rec.state == TaskLifecycleState.CERTIFIED:
                ev_json = Path(existing_rec.evidence_dir) / "validation_evidence.json"
                if ev_json.exists():
                    bundles.append(
                        ValidationEvidenceBundle.model_validate(
                            json.loads(ev_json.read_text(encoding="utf-8"))
                        )
                    )
                    accepted_specs.append(spec)
                    continue

            bundle, actual_syms = self._run_single_task(
                run_id=rid,
                spec=spec,
                kg=kg,
                adapter=adapter,
                accepted_specs=accepted_specs,
                actual_symbols_by_slug=actual_symbols_by_slug,
                p2p_nodeids=p2p_nodeids,
                run_evidence_dir=run_evidence_dir,
            )
            bundles.append(bundle)
            actual_symbols_by_slug[spec.slug] = actual_syms
            if bundle.certified:
                accepted_specs.append(spec)
            else:
                failed_names = [g.gate_name for g in bundle.gates if not g.passed]
                rej_record: dict[str, object] = {
                    "stage": "certification_quarantine",
                    "domain_id": bundle.domain_id,
                    "task_slug": bundle.task_slug,
                    "reasons": failed_names or ["quarantined"],
                    "repair_attempts": len(bundle.repair_history),
                }
                rejected_candidates.append(rej_record)
                write_lf_text(
                    rejected_dir / f"{bundle.task_slug}_quarantined.json",
                    bundle.model_dump_json(indent=2) + "\n",
                )

        if rejected_candidates:
            write_lf_text(
                rejected_dir / "rejected_candidates.json",
                json.dumps(rejected_candidates, indent=2) + "\n",
            )

        portfolio_report = build_portfolio_audit_report(
            repo=kg.repo_name,
            base_commit=kg.base_commit,
            specs=specs,
            bundles=bundles,
            actual_symbols_by_slug=actual_symbols_by_slug,
            rejected_candidates=rejected_candidates,
        )
        save_portfolio_audit_report(portfolio_report, run_evidence_dir)
        self.state_store.update_run_status(
            rid, "completed" if portfolio_report.all_passed else "failed"
        )
        return portfolio_report

    def _run_single_task(
        self,
        *,
        run_id: str,
        spec: TaskSpec,
        kg: RepoKnowledgeGraph,
        adapter: object,
        accepted_specs: list[TaskSpec],
        actual_symbols_by_slug: dict[str, list[str]],
        p2p_nodeids: list[str],
        run_evidence_dir: Path,
    ) -> tuple[ValidationEvidenceBundle, list[str]]:
        t_start = time.perf_counter()
        cost_before = self.gateway.ledger.total_usd
        gates: list[GateResult] = []
        repairs: list[RepairAttempt] = []
        slug = spec.slug
        ev_dir = run_evidence_dir / slug
        ev_dir.mkdir(parents=True, exist_ok=True)
        feature_test_filename = feature_test_filename_for_slug(slug)

        rec = TaskRunRecord(
            task_slug=slug,
            domain_id=spec.domain_id,
            state=TaskLifecycleState.PLANNED,
            evidence_dir=str(ev_dir),
        )
        self.state_store.upsert_task(run_id, rec)

        verifier_mode = (
            self.runtime_lock.verifier_mode
            if self.runtime_lock
            else self.config.harbor.default_verifier_mode
        )
        harbor_version = (
            self.runtime_lock.harbor_version if self.runtime_lock else self.config.harbor.version
        )

        # Stage 2: Contract -> instruction.md
        instruction_md = generate_instruction_md(
            task_spec=spec, knowledge_graph=kg, gateway=self.gateway, config=self.config
        )
        rec = self._transition(
            run_id, rec, TaskLifecycleState.CONTRACT_BUILT, "Generated instruction.md contract"
        )

        # Stage 3 + 4: Reference Solution Synthesis & Static Gates (with bounded auto-repair)
        solution: SynthesizedSolution | None = None
        last_clean_patch: str | None = None
        repair_fb: str | None = None
        for sol_attempt in range(self.config.validation.max_repair_rounds + 1):
            try:
                solution = synthesize_solution(
                    task_spec=spec,
                    instruction_md=instruction_md,
                    knowledge_graph=kg,
                    repo_path=self.repo_path,
                    base_commit=kg.base_commit,
                    gateway=self.gateway,
                    config=self.config,
                    repair_feedback=repair_fb,
                    base_patch=last_clean_patch,
                )
            except Exception as exc:
                repair_fb = f"Solution synthesis error: {exc}"
                repairs.append(
                    RepairAttempt(
                        attempt_index=len(repairs) + 1,
                        timestamp_utc=utc_now_iso(),
                        failure_code="SOLUTION_SYNTH_ERROR",
                        target_component="solution",
                        diagnostic_summary=repair_fb[:300],
                    )
                )
                continue

            rec = self._transition(
                run_id, rec, TaskLifecycleState.SOLUTION_BUILT, "Synthesized reference patch"
            )

            # Static gates on solution worktree
            sol_gates: list[GateResult] = []
            with LFWorktree(self.repo_path, kg.base_commit) as wt_static:
                ok_apply, err_apply = check_patch_applies(wt_static, solution.patch_text)
                sol_gates.append(
                    GateResult(
                        gate_name="patch_git_apply_check",
                        passed=ok_apply,
                        duration_sec=0.05,
                        summary="git apply --check passed" if ok_apply else "git apply --check failed",
                        diagnostics=[] if ok_apply else [err_apply],
                    )
                )
                if ok_apply:
                    apply_patch(wt_static, solution.patch_text)
                    added_by_file: dict[str, set[int]] = {}
                    for h in extract_changed_hunks(solution.patch_text):
                        added_by_file.setdefault(h.file_path, set()).update(h.added_lines)
                    for rel in solution.changed_files:
                        sec = check_python_security_ast(
                            (wt_static / rel).read_text(encoding="utf-8"),
                            filename=rel,
                            target_lines=added_by_file.get(rel),
                        )
                        sol_gates.append(sec)
                    if isinstance(adapter, ClickAdapter):
                        sol_gates.append(
                            adapter.check_unix_allowed_imports(
                                wt_static,
                                solution.changed_files,
                                set(kg.allowed_eager_imports_unix),
                            )
                        )
                        if self.run_heavy_typecheck_gates:
                            # Include ruff/mypy/pyright when enabled
                            sol_gates.extend(
                                [
                                    g
                                    for g in adapter.run_repo_static_gates(
                                        wt_static, solution.changed_files, kg
                                    )
                                    if g.gate_name != "click_unix_allowed_imports"
                                ]
                            )

            failed_static = [g for g in sol_gates if not g.passed]
            has_syntax_err = any("SyntaxError" in g.summary for g in failed_static)
            if not has_syntax_err:
                last_clean_patch = solution.patch_text
            if not failed_static:
                gates.extend(sol_gates)
                if repairs and not repairs[-1].resolved:
                    repairs[-1] = repairs[-1].model_copy(update={"resolved": True})
                rec = self._transition(
                    run_id, rec, TaskLifecycleState.STATIC_GATED, "All solution static gates passed"
                )
                break

            repair_fb = (
                "\n".join(
                    f"{g.gate_name}: {g.summary} | {'; '.join(g.diagnostics[:8])}"
                    for g in failed_static
                )
                + f"\n\nPREVIOUS PATCH THAT FAILED:\n```diff\n{solution.patch_text[:5000]}\n```"
            )
            repairs.append(
                RepairAttempt(
                    attempt_index=len(repairs) + 1,
                    timestamp_utc=utc_now_iso(),
                    failure_code="STATIC_GATE_FAIL",
                    target_component="solution",
                    diagnostic_summary=repair_fb[:300],
                )
            )
            if sol_attempt == self.config.validation.max_repair_rounds:
                gates.extend(sol_gates)

        if solution is None or rec.state != TaskLifecycleState.STATIC_GATED:
            rec = self._transition(
                run_id,
                rec.model_copy(update={"repair_attempts": repairs}),
                TaskLifecycleState.QUARANTINED,
                "Quarantined during solution synthesis / static gating",
                error=repair_fb,
            )
            bundle = ValidationEvidenceBundle(
                generated_at_utc=utc_now_iso(),
                task_slug=slug,
                domain_id=spec.domain_id,
                mechanism_class=spec.mechanism_class,
                base_commit=kg.base_commit,
                harbor_version=harbor_version,
                verifier_mode=verifier_mode,
                gates=gates,
                repair_history=[r.model_dump() for r in repairs],
                total_llm_cost_usd=round(self.gateway.ledger.total_usd - cost_before, 6),
                total_wall_time_sec=round(time.perf_counter() - t_start, 3),
                certified=False,
            )
            save_evidence_bundle(bundle, ev_dir)
            return bundle, []

        # Post-synthesis orthogonality re-scoring on ACTUAL AST diff symbols
        post_orth = score_candidate_orthogonality(
            candidate=spec,
            accepted=accepted_specs,
            upstream_corpus=kg.upstream_corpus,
            settings=self.config.diversity,
            evaluation_phase="post_synthesis",
            actual_symbols_override=solution.changed_symbols,
            accepted_actual_symbols=actual_symbols_by_slug,
        )

        # Stage 5: Dual-Blind Test Synthesis (NEVER sees solution.patch!)
        new_pub_syms = {
            api.split(".")[-1].split("(")[0].strip() for api in spec.contract.public_api_changes
        }
        feature_test_code = ""
        test_repair_fb: str | None = None
        for _ in range(self.config.validation.max_repair_rounds + 1):
            feature_test_code = synthesize_blind_tests(
                task_spec=spec,
                instruction_md=instruction_md,
                feature_test_filename=feature_test_filename,
                gateway=self.gateway,
                config=self.config,
                repair_feedback=test_repair_fb,
            )
            hyg = check_feature_test_hygiene(
                feature_test_code,
                filename=feature_test_filename,
                new_public_symbols=new_pub_syms,
            )
            tsec = check_python_security_ast(feature_test_code, filename=feature_test_filename)
            if hyg.passed and tsec.passed:
                gates.extend([hyg, tsec])
                break
            test_repair_fb = "; ".join(hyg.diagnostics + tsec.diagnostics)
            repairs.append(
                RepairAttempt(
                    attempt_index=len(repairs) + 1,
                    timestamp_utc=utc_now_iso(),
                    failure_code="TEST_HYGIENE_FAIL",
                    target_component="tests",
                    diagnostic_summary=test_repair_fb[:300],
                )
            )
        rec = self._transition(
            run_id, rec, TaskLifecycleState.TESTS_BUILT, "Synthesized dual-blind acceptance tests"
        )

        # Stage 6: Bidirectional Traceability & Counterfactual Spec-Sufficiency Audit
        trace_report = run_counterfactual_audit(
            task_slug=slug,
            instruction_md=instruction_md,
            contract=spec.contract,
            feature_test_code=feature_test_code,
            feature_test_filename=feature_test_filename,
            gateway=self.gateway,
            config=self.config,
        )
        for cf_round in range(self.config.validation.max_counterfactual_rounds):
            if trace_report.passed:
                break
            blockers = [f for f in trace_report.counterfactual_findings if f.severity == "BLOCKER"]
            untested = [m.req_id for m in trace_report.mappings if m.status == "UNTESTED_REQ"]
            changed_anything = False
            if blockers:
                instruction_md = apply_counterfactual_clarifications(instruction_md, blockers)
                repairs.append(
                    RepairAttempt(
                        attempt_index=len(repairs) + 1,
                        timestamp_utc=utc_now_iso(),
                        failure_code="COUNTERFACTUAL_BLOCKER",
                        target_component="contract",
                        diagnostic_summary=f"Applied {len(blockers)} spec clarification(s) (round {cf_round + 1})",
                        resolved=True,
                    )
                )
                changed_anything = True
            need_test_regen = bool(
                untested
                or trace_report.orphan_test_node_ids
                or (blockers and cf_round == 0)
            )
            if need_test_regen:
                blocker_notes = "; ".join(
                    f"{b.test_node_id}: {b.recommended_spec_clarification}" for b in blockers
                )
                tr_fb = (
                    f"Untested requirements: {untested}. "
                    f"Orphan test functions missing [REQ-XX] tag: {trace_report.orphan_test_node_ids}. "
                    + (f"Resolve counterfactual audit blockers: {blocker_notes}. " if blocker_notes else "")
                    + "Ensure EVERY test_* function puts `[REQ-XX]` in its docstring (NEVER use @pytest.mark.req!), "
                    "NEVER use deprecated `runner.isolated_filesystem()` (use `tmp_path`), "
                    "and EVERY requirement REQ-01..REQ-NN has at least one assertion-bearing test."
                )
                candidate_tr_tests = synthesize_blind_tests(
                    task_spec=spec,
                    instruction_md=instruction_md,
                    feature_test_filename=feature_test_filename,
                    gateway=self.gateway,
                    config=self.config,
                    repair_feedback=tr_fb,
                )
                hyg_tr = check_feature_test_hygiene(
                    candidate_tr_tests,
                    filename=feature_test_filename,
                    new_public_symbols=new_pub_syms,
                )
                tsec_tr = check_python_security_ast(candidate_tr_tests, filename=feature_test_filename)
                if hyg_tr.passed and tsec_tr.passed:
                    feature_test_code = candidate_tr_tests
                repairs.append(
                    RepairAttempt(
                        attempt_index=len(repairs) + 1,
                        timestamp_utc=utc_now_iso(),
                        failure_code="TRACEABILITY_GAP",
                        target_component="tests",
                        diagnostic_summary=tr_fb[:300],
                    )
                )
                changed_anything = True
            if not changed_anything:
                break
            trace_report = run_counterfactual_audit(
                task_slug=slug,
                instruction_md=instruction_md,
                contract=spec.contract,
                feature_test_code=feature_test_code,
                feature_test_filename=feature_test_filename,
                gateway=self.gateway,
                config=self.config,
            )

        gates.append(
            GateResult(
                gate_name="traceability_and_spec_sufficiency",
                passed=trace_report.passed,
                duration_sec=0.1,
                summary=f"coverage={trace_report.req_coverage_ratio * 100:.0f}%, sufficiency={trace_report.spec_sufficiency_score:.3f}",
                diagnostics=trace_report.orphan_test_node_ids + trace_report.leaked_tokens_in_instruction,
            )
        )
        rec = self._transition(
            run_id, rec, TaskLifecycleState.TRACEABILITY_AUDITED, "Completed bidirectional traceability audit"
        )

        # Stage 7 + 8: Local/Harbor nop & oracle verification + Packaging + Harbor lint
        nop_reward: float | None = None
        oracle_reward: float | None = None
        f2p_nodeids: list[str] = []
        harbor_lint_passed = False
        matrix_ok_final = False
        pkg = None

        for val_round in range(self.config.validation.max_repair_rounds + 1):
            local_p2p_subset = (
                [
                    nid
                    for nid in p2p_nodeids
                    if any(
                        f"tests/test_{Path(cf).stem}.py::" in nid
                        for cf in solution.changed_files
                    )
                ]
                if self.use_docker
                else p2p_nodeids
            )
            local_nop, local_oracle, f2p_nodeids, local_gates = self._local_nop_and_oracle_verify(
                base_commit=kg.base_commit,
                solution_patch=solution.patch_text,
                feature_test_code=feature_test_code,
                feature_test_filename=feature_test_filename,
                # When Docker Harbor is active, run targeted sibling P2P tests locally (0.3s)
                # for fast regression catch, then let Linux Docker grade all 2,410 P2P tests.
                p2p_nodeids=local_p2p_subset,
            )
            pkg = build_harbor_package(
                task_spec=spec,
                instruction_md=instruction_md,
                solution_patch=solution.patch_text,
                feature_test_code=feature_test_code,
                p2p_nodeids=p2p_nodeids,
                f2p_nodeids=f2p_nodeids,
                output_root=self.output_root,
                evidence_root=run_evidence_dir,
                config=self.config,
                runtime_lock=self.runtime_lock,
                base_image_override=self.base_image_override,
            )
            pkg_dir = Path(pkg.package_dir)
            rec = rec.model_copy(update={"package_dir": str(pkg_dir)})
            rec = self._transition(
                run_id, rec, TaskLifecycleState.PACKAGED, "Emitted Harbor v0.25.0 task package"
            )

            lf_gate = check_package_lf_only(pkg_dir)
            purity_gate = verify_package_purity(pkg_dir, pkg.verifier_mode)
            lint_ignore = set()
            if not (self.base_image_override and "@sha256:" in self.base_image_override) and not (
                self.runtime_lock and self.runtime_lock.python_312_slim_digest
            ):
                lint_ignore.add("unpinned-image")
            lint_gate = run_harbor_lint_gate(pkg_dir, ignore_rules=lint_ignore)
            harbor_lint_passed = lint_gate.passed

            if self.use_docker:
                if local_nop != 0.0 or local_oracle != 1.0:
                    # Fast-fail before spending Docker cycles; let the repair loop fix F2P first
                    nop_reward = local_nop
                    oracle_reward = local_oracle
                    val_gates = [lf_gate, purity_gate, lint_gate, *local_gates]
                    matrix_ok = False
                else:
                    nop_out, ora_out, h_gates = run_harbor_validation_matrix(pkg_dir, ev_dir)
                    nop_reward = nop_out.reward
                    oracle_reward = ora_out.reward
                    val_gates = [lf_gate, purity_gate, lint_gate, *h_gates]
                    matrix_ok = nop_out.passed and ora_out.passed and lint_gate.passed
            else:
                nop_reward = local_nop
                oracle_reward = local_oracle
                val_gates = [lf_gate, purity_gate, lint_gate, *local_gates]
                matrix_ok = (
                    local_nop == 0.0
                    and local_oracle == 1.0
                    and lint_gate.passed
                    and lf_gate.passed
                    and purity_gate.passed
                )

            if matrix_ok:
                matrix_ok_final = True
                gates.extend(val_gates)
                rec = self._transition(
                    run_id,
                    rec,
                    TaskLifecycleState.HARBOR_VALIDATED,
                    f"Validation matrix passed (nop={nop_reward}, oracle={oracle_reward})",
                )
                break

            diag_msg = "\n".join(
                f"{g.gate_name}: {g.summary}\n" + "\n".join(g.diagnostics[:5])
                for g in val_gates
                if not g.passed
            )
            # Route test vs solution repair cleanly:
            # - nop != 0.0 -> always repair tests
            # - deprecated isolated_filesystem / test-only bug -> repair tests
            # - src/click/ traceback -> repair solution (unless deprecated isolated_filesystem)
            # - alternate on odd rounds >= 1 when score plateaus on assertion mismatches
            is_deprecated_iso = "isolated_filesystem" in diag_msg
            is_test_call_signature_bug = (
                "positional argument" in diag_msg
                and "tests/test_feature_" in diag_msg
            )
            is_solution_traceback = (
                ("src/click/" in diag_msg)
                or ("src\\click\\" in diag_msg)
                or ("<Result TypeError(" in diag_msg)
                or ("<Result AttributeError(" in diag_msg)
                or ("Harbor P2P regressions" in diag_msg)
            ) and not is_deprecated_iso and not is_test_call_signature_bug
            repair_tests = (
                (local_nop != 0.0)
                or is_deprecated_iso
                or is_test_call_signature_bug
                or (val_round % 2 == 1 and local_oracle < 1.0 and not is_solution_traceback)
            )
            repairs.append(
                RepairAttempt(
                    attempt_index=len(repairs) + 1,
                    timestamp_utc=utc_now_iso(),
                    failure_code="HARBOR_VALIDATION_FAIL",
                    target_component="tests" if repair_tests else "solution",
                    diagnostic_summary=diag_msg[:400],
                )
            )
            if val_round < self.config.validation.max_repair_rounds:
                if repair_tests:
                    try:
                        candidate_tests = synthesize_blind_tests(
                            task_spec=spec,
                            instruction_md=instruction_md,
                            feature_test_filename=feature_test_filename,
                            gateway=self.gateway,
                            config=self.config,
                            repair_feedback=(
                                f"Previous test run failed (round {val_round + 1}). Fix ONLY the failing test(s) "
                                "and preserve all already-passing tests! Keep all [REQ-XX] docstring tags, "
                                "NEVER use runner.isolated_filesystem() (use tmp_path), and ensure every test "
                                "asserts at least one new API attribute/method so baseline nop stays 0/N:\n"
                                f"{diag_msg}\n\nPREVIOUS TESTS:\n```python\n{feature_test_code}\n```"
                            ),
                        )
                        hyg_c = check_feature_test_hygiene(
                            candidate_tests,
                            filename=feature_test_filename,
                            new_public_symbols=new_pub_syms,
                        )
                        tsec_c = check_python_security_ast(
                            candidate_tests, filename=feature_test_filename
                        )
                        tr_c = analyze_traceability(
                            instruction_md=instruction_md,
                            contract=spec.contract,
                            feature_test_code=candidate_tests,
                            feature_test_filename=feature_test_filename,
                        )
                        if hyg_c.passed and tsec_c.passed and tr_c.req_coverage_ratio == 1.0 and not tr_c.orphan_test_node_ids:
                            c_nop, c_ora, _, _ = self._local_nop_and_oracle_verify(
                                base_commit=kg.base_commit,
                                solution_patch=solution.patch_text,
                                feature_test_code=candidate_tests,
                                feature_test_filename=feature_test_filename,
                                p2p_nodeids=[],
                            )
                            # Monotonic guard: accept if nop improves (to 0.0) OR nop stays 0.0 and oracle does not regress
                            improves_nop = (local_nop > 0.0) and (c_nop < local_nop)
                            improves_ora = (c_nop == 0.0) and (c_ora >= local_oracle)
                            if improves_nop or improves_ora:
                                feature_test_code = candidate_tests
                    except Exception as exc:
                        repairs.append(
                            RepairAttempt(
                                attempt_index=len(repairs) + 1,
                                timestamp_utc=utc_now_iso(),
                                failure_code="TEST_REPAIR_ERROR",
                                target_component="tests",
                                diagnostic_summary=str(exc)[:300],
                            )
                        )
                else:
                    try:
                        candidate_sol = synthesize_solution(
                            task_spec=spec,
                            instruction_md=instruction_md,
                            knowledge_graph=kg,
                            repo_path=self.repo_path,
                            base_commit=kg.base_commit,
                            gateway=self.gateway,
                            config=self.config,
                            repair_feedback=(
                                f"Oracle validation failed (round {val_round + 1}):\n{diag_msg}"
                            ),
                            base_patch=solution.patch_text,
                        )
                        # Verify static gates + monotonic non-regression before accepting repaired solution
                        c_static_ok = True
                        c_static_errs: list[str] = []
                        with LFWorktree(self.repo_path, kg.base_commit) as wt_chk:
                            ok_c, err_c = check_patch_applies(wt_chk, candidate_sol.patch_text)
                            if not ok_c:
                                c_static_ok = False
                                c_static_errs.append(f"git apply failed: {err_c}")
                            else:
                                apply_patch(wt_chk, candidate_sol.patch_text)
                                if isinstance(adapter, ClickAdapter):
                                    c_imp = adapter.check_unix_allowed_imports(
                                        wt_chk,
                                        candidate_sol.changed_files,
                                        set(kg.allowed_eager_imports_unix),
                                    )
                                    if not c_imp.passed:
                                        c_static_ok = False
                                        c_static_errs.append(c_imp.summary)
                                    if c_static_ok and self.run_heavy_typecheck_gates:
                                        for g_chk in adapter.run_repo_static_gates(
                                            wt_chk, candidate_sol.changed_files, kg
                                        ):
                                            if not g_chk.passed:
                                                c_static_ok = False
                                                c_static_errs.append(
                                                    f"{g_chk.gate_name}: {'; '.join(g_chk.diagnostics[:3])}"
                                                )
                                                break
                        c_nop, c_ora, _, _ = self._local_nop_and_oracle_verify(
                            base_commit=kg.base_commit,
                            solution_patch=candidate_sol.patch_text,
                            feature_test_code=feature_test_code,
                            feature_test_filename=feature_test_filename,
                            p2p_nodeids=[],
                        )
                        if c_static_ok and c_ora >= local_oracle and c_nop == 0.0:
                            solution = candidate_sol
                        elif not c_static_ok:
                            repairs.append(
                                RepairAttempt(
                                    attempt_index=len(repairs) + 1,
                                    timestamp_utc=utc_now_iso(),
                                    failure_code="SOLUTION_REPAIR_STATIC_FAIL",
                                    target_component="solution",
                                    diagnostic_summary="; ".join(c_static_errs)[:300],
                                )
                            )
                    except Exception as exc:
                        repairs.append(
                            RepairAttempt(
                                attempt_index=len(repairs) + 1,
                                timestamp_utc=utc_now_iso(),
                                failure_code="SOLUTION_REPAIR_ERROR",
                                target_component="solution",
                                diagnostic_summary=str(exc)[:300],
                            )
                        )
            else:
                gates.extend(val_gates)

        if not matrix_ok_final:
            rec = self._transition(
                run_id,
                rec.model_copy(update={"repair_attempts": repairs}),
                TaskLifecycleState.QUARANTINED,
                "Quarantined after Harbor/oracle validation failures",
                error=f"nop={nop_reward}, oracle={oracle_reward}",
            )
            bundle = ValidationEvidenceBundle(
                generated_at_utc=utc_now_iso(),
                task_slug=slug,
                domain_id=spec.domain_id,
                mechanism_class=spec.mechanism_class,
                base_commit=kg.base_commit,
                harbor_version=harbor_version,
                verifier_mode=verifier_mode,
                gates=gates,
                harbor_lint_passed=harbor_lint_passed,
                harbor_nop_reward=nop_reward,
                harbor_oracle_reward=oracle_reward,
                p2p_total_count=len(p2p_nodeids),
                f2p_total_count=len(f2p_nodeids),
                traceability=trace_report,
                orthogonality_pre=spec.orthogonality,
                orthogonality_post=post_orth,
                file_sha256_manifest={e.rel_path: e.sha256 for e in pkg.files} if pkg else {},
                repair_history=[r.model_dump() for r in repairs],
                total_llm_cost_usd=round(self.gateway.ledger.total_usd - cost_before, 6),
                total_wall_time_sec=round(time.perf_counter() - t_start, 3),
                certified=False,
            )
            save_evidence_bundle(bundle, ev_dir)
            return bundle, []

        # Stage 9: Random-Order Independence Gate
        random_seeds_passed: list[int] = []
        with LFWorktree(self.repo_path, kg.base_commit) as wt_ro:
            apply_patch(wt_ro, solution.patch_text)
            random_seeds_passed, ro_gate = run_random_order_gate_local(
                patched_worktree=wt_ro,
                feature_test_code=feature_test_code,
                feature_test_filename=feature_test_filename,
                seeds=self.config.validation.random_order_seeds,
            )
        gates.append(ro_gate)
        if ro_gate.passed:
            rec = self._transition(
                run_id,
                rec,
                TaskLifecycleState.RANDOM_ORDER_VERIFIED,
                f"Passed pytest-randomly seeds {random_seeds_passed}",
            )

        # Stage 10: Diff-Scoped AST Mutation Engine (+ bounded hardening loop with retries)
        mutation_report: MutationReport | None = None
        tests_hardened = False
        for harden_round in range(self.config.validation.max_strengthen_rounds + 1):
            with LFWorktree(self.repo_path, kg.base_commit) as wt_mut:
                apply_patch(wt_mut, solution.patch_text)
                mutation_report = run_mutation_suite_local(
                    patched_worktree=wt_mut,
                    patch_text=solution.patch_text,
                    feature_test_code=feature_test_code,
                    feature_test_filename=feature_test_filename,
                    min_mutation_score=self.config.validation.min_mutation_score,
                    max_timeout_ratio=self.config.validation.max_timeout_ratio,
                    max_mutants=self.config.validation.max_mutants,
                    workers=self.config.validation.docker_workers,
                    strengthen_rounds_used=harden_round,
                )

            if mutation_report.passed or harden_round == self.config.validation.max_strengthen_rounds:
                break

            survived = [m for m in mutation_report.mutants if m.status == "SURVIVED"]
            if not survived:
                break

            accepted_hardening = False
            harden_fb: str | None = None
            for _sub in range(3):
                try:
                    candidate_hardened = strengthen_tests_for_mutants(
                        task_spec=spec,
                        instruction_md=instruction_md,
                        feature_test_code=feature_test_code,
                        survived_mutants=survived,
                        gateway=self.gateway,
                        config=self.config,
                        round_index=harden_round + 1,
                        repair_feedback=harden_fb,
                    )
                    hyg_h = check_feature_test_hygiene(
                        candidate_hardened,
                        filename=feature_test_filename,
                        new_public_symbols=new_pub_syms,
                    )
                    tsec_h = check_python_security_ast(
                        candidate_hardened, filename=feature_test_filename
                    )
                    tr_h = analyze_traceability(
                        instruction_md=instruction_md,
                        contract=spec.contract,
                        feature_test_code=candidate_hardened,
                        feature_test_filename=feature_test_filename,
                    )
                    if not (hyg_h.passed and tsec_h.passed and tr_h.req_coverage_ratio == 1.0 and not tr_h.orphan_test_node_ids):
                        harden_fb = (
                            f"Hygiene/traceability check failed: "
                            f"hygiene={hyg_h.diagnostics}, security={tsec_h.diagnostics}, "
                            f"orphans={tr_h.orphan_test_node_ids}, coverage={tr_h.req_coverage_ratio}"
                        )
                        continue
                    h_nop, h_ora, h_f2p, h_gates = self._local_nop_and_oracle_verify(
                        base_commit=kg.base_commit,
                        solution_patch=solution.patch_text,
                        feature_test_code=candidate_hardened,
                        feature_test_filename=feature_test_filename,
                        p2p_nodeids=[],
                    )
                    if h_nop == 0.0 and h_ora == 1.0 and h_f2p:
                        feature_test_code = candidate_hardened
                        f2p_nodeids = h_f2p
                        accepted_hardening = True
                        tests_hardened = True
                        break
                    harden_fb = "\n".join(
                        f"{g.gate_name}: {g.summary}\n" + "\n".join(g.diagnostics[:3])
                        for g in h_gates
                        if not g.passed
                    )
                except Exception as exc:
                    harden_fb = f"Hardening synthesis error: {exc}"

            if not accepted_hardening:
                break
            repairs.append(
                RepairAttempt(
                    attempt_index=len(repairs) + 1,
                    timestamp_utc=utc_now_iso(),
                    failure_code="LOW_MUTATION_SCORE",
                    target_component="tests",
                    diagnostic_summary=(
                        f"Mutation score {mutation_report.mutation_score:.2f} < "
                        f"{self.config.validation.min_mutation_score:.2f}; strengthened tests (round {harden_round + 1})"
                    ),
                    resolved=True,
                )
            )
            # Re-package with strengthened tests
            pkg = build_harbor_package(
                task_spec=spec,
                instruction_md=instruction_md,
                solution_patch=solution.patch_text,
                feature_test_code=feature_test_code,
                p2p_nodeids=p2p_nodeids,
                f2p_nodeids=f2p_nodeids,
                output_root=self.output_root,
                evidence_root=run_evidence_dir,
                config=self.config,
                runtime_lock=self.runtime_lock,
                base_image_override=self.base_image_override,
            )

        # If mutation hardening added new tests, re-verify random-order and live Harbor Docker receipts
        if tests_hardened and pkg is not None:
            with LFWorktree(self.repo_path, kg.base_commit) as wt_ro2:
                apply_patch(wt_ro2, solution.patch_text)
                random_seeds_passed, ro_gate = run_random_order_gate_local(
                    patched_worktree=wt_ro2,
                    feature_test_code=feature_test_code,
                    feature_test_filename=feature_test_filename,
                    seeds=self.config.validation.random_order_seeds,
                )
            gates.append(ro_gate)
            if self.use_docker:
                nop_out2, ora_out2, h_gates2 = run_harbor_validation_matrix(
                    Path(pkg.package_dir), ev_dir
                )
                nop_reward = nop_out2.reward
                oracle_reward = ora_out2.reward
                gates.extend(h_gates2)

        if mutation_report is not None:
            gates.append(
                GateResult(
                    gate_name="ast_mutation_testing",
                    passed=mutation_report.passed,
                    duration_sec=round(sum(m.duration_sec for m in mutation_report.mutants), 3),
                    summary=(
                        f"mutation_score={mutation_report.mutation_score * 100:.1f}% "
                        f"({mutation_report.killed + mutation_report.timeout_killed}/{mutation_report.evaluated})"
                    ),
                )
            )
            if mutation_report.passed:
                rec = self._transition(
                    run_id,
                    rec,
                    TaskLifecycleState.MUTATION_CERTIFIED,
                    f"Mutation certified at {mutation_report.mutation_score * 100:.1f}%",
                )

        # Stage 11: Final Certification Decision
        certified = (
            harbor_lint_passed
            and nop_reward == 0.0
            and oracle_reward == 1.0
            and ro_gate.passed
            and trace_report.passed
            and (mutation_report is not None and mutation_report.passed)
        )
        final_state = TaskLifecycleState.CERTIFIED if certified else TaskLifecycleState.QUARANTINED
        rec = self._transition(
            run_id,
            rec.model_copy(update={"repair_attempts": repairs}),
            final_state,
            "Task CERTIFIED across all validation gates"
            if certified
            else "Task QUARANTINED (one or more certification gates failed)",
        )

        file_manifest = {e.rel_path: e.sha256 for e in pkg.files} if pkg else {}
        bundle = ValidationEvidenceBundle(
            generated_at_utc=utc_now_iso(),
            task_slug=slug,
            domain_id=spec.domain_id,
            mechanism_class=spec.mechanism_class,
            base_commit=kg.base_commit,
            harbor_version=harbor_version,
            verifier_mode=verifier_mode,
            gates=gates,
            harbor_lint_passed=harbor_lint_passed,
            harbor_nop_reward=nop_reward,
            harbor_oracle_reward=oracle_reward,
            p2p_total_count=len(p2p_nodeids),
            f2p_total_count=len(f2p_nodeids),
            random_order_seeds_passed=random_seeds_passed,
            traceability=trace_report,
            mutation=mutation_report,
            orthogonality_pre=spec.orthogonality,
            orthogonality_post=post_orth,
            file_sha256_manifest=file_manifest,
            repair_history=[r.model_dump() for r in repairs],
            total_llm_cost_usd=round(self.gateway.ledger.total_usd - cost_before, 6),
            total_wall_time_sec=round(time.perf_counter() - t_start, 3),
            certified=certified,
        )
        save_evidence_bundle(bundle, ev_dir)
        return bundle, solution.changed_symbols
