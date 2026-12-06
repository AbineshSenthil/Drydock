"""4-Artifact BenchGuard Cross-Audit (TaskForge v2 Pillar 4).

Jointly inspects all 4 Harbor task package artifacts:
  1. `INST` — `instruction.md`
  2. `GT`   — `solution/solution.patch` (+ optional `solution/solution_alt.patch`)
  3. `EVAL` — `tests/test_feature_*.py` + `tests/grade.py`
  4. `ENV`  — `environment/Dockerfile` + `tests/Dockerfile` + `tests/test.sh` + `task.toml`

Emits deterministic structural findings plus cross-model LLM findings categorized by
`GT / EVAL / INST / ENV` with explicit `must_fix / should_fix / no_fix` triage.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel, Field

from ..llm.client import LLMGateway
from ..models.validation import BenchGuardFinding, BenchGuardReport
from .traceability import SPEC_LEAKAGE_TOKENS

_REQ_RE = re.compile(r"\bREQ-\d{2}\b")


class BenchGuardLLMOutput(BaseModel):
    findings: list[BenchGuardFinding] = Field(default_factory=list)


def run_deterministic_benchguard_checks(task_dir: Path) -> list[BenchGuardFinding]:
    """Run zero-LLM deterministic 4-artifact integrity checks across INST, GT, EVAL, and ENV."""
    findings: list[BenchGuardFinding] = []
    inst_path = task_dir / "instruction.md"
    patch_path = task_dir / "solution" / "solution.patch"
    env_df_path = task_dir / "environment" / "Dockerfile"
    ver_df_path = task_dir / "tests" / "Dockerfile"
    test_sh_path = task_dir / "tests" / "test.sh"
    grade_path = task_dir / "tests" / "grade.py"
    toml_path = task_dir / "task.toml"
    feature_tests = sorted((task_dir / "tests").glob("test_feature_*.py"))

    # 1. INST checks
    inst_text = inst_path.read_text(encoding="utf-8") if inst_path.exists() else ""
    inst_reqs = set(_REQ_RE.findall(inst_text))
    if not inst_reqs:
        findings.append(
            BenchGuardFinding(
                category="INST",
                subcategory="missing_req_ids",
                triage="must_fix",
                artifact="instruction.md",
                description="No explicit REQ-XX identifiers found in instruction.md.",
                recommended_fix="Enumerate REQ-01..REQ-NN clauses explicitly in instruction.md.",
            )
        )
    for tok in SPEC_LEAKAGE_TOKENS:
        if tok in inst_text:
            findings.append(
                BenchGuardFinding(
                    category="INST",
                    subcategory="spec_leakage",
                    triage="must_fix",
                    artifact="instruction.md",
                    description=f"Forbidden internal harness token leaked in instruction.md: {tok!r}",
                    recommended_fix=f"Remove reference to {tok!r} from instruction.md.",
                )
            )

    # 2. GT checks
    patch_text = patch_path.read_text(encoding="utf-8") if patch_path.exists() else ""
    if not patch_text.strip():
        findings.append(
            BenchGuardFinding(
                category="GT",
                subcategory="empty_oracle_patch",
                triage="must_fix",
                artifact="solution/solution.patch",
                description="solution/solution.patch is missing or empty.",
                recommended_fix="Generate a non-empty unified diff under src/click/.",
            )
        )
    elif "b/tests/" in patch_text or "b/pyproject.toml" in patch_text:
        findings.append(
            BenchGuardFinding(
                category="GT",
                subcategory="out_of_scope_patch",
                triage="must_fix",
                artifact="solution/solution.patch",
                description="Oracle patch modifies files outside src/click/ (tests/ or pyproject.toml).",
                recommended_fix="Restrict solution.patch strictly to src/click/.",
            )
        )

    # 3. EVAL checks
    if not feature_tests:
        findings.append(
            BenchGuardFinding(
                category="EVAL",
                subcategory="missing_feature_tests",
                triage="must_fix",
                artifact="tests/",
                description="No tests/test_feature_*.py file found.",
                recommended_fix="Emit feature acceptance tests under tests/test_feature_<slug>.py.",
            )
        )
    else:
        ft_text = feature_tests[0].read_text(encoding="utf-8")
        ft_reqs = set(_REQ_RE.findall(ft_text))
        uncovered = sorted(inst_reqs - ft_reqs)
        if uncovered:
            findings.append(
                BenchGuardFinding(
                    category="EVAL",
                    subcategory="uncovered_requirements",
                    triage="must_fix",
                    artifact=f"tests/{feature_tests[0].name}",
                    description=f"Requirements in instruction.md not tagged in feature tests: {uncovered}",
                    recommended_fix="Add tests covering every REQ-XX ID.",
                )
            )
        if "isolated_filesystem" in ft_text:
            findings.append(
                BenchGuardFinding(
                    category="EVAL",
                    subcategory="deprecated_api_in_test",
                    triage="must_fix",
                    artifact=f"tests/{feature_tests[0].name}",
                    description="Feature tests use deprecated CliRunner.isolated_filesystem().",
                    recommended_fix="Replace with pytest tmp_path fixture.",
                )
            )
        if "@pytest.mark.req" in ft_text:
            findings.append(
                BenchGuardFinding(
                    category="EVAL",
                    subcategory="unregistered_pytest_mark",
                    triage="must_fix",
                    artifact=f"tests/{feature_tests[0].name}",
                    description="Feature tests use unregistered @pytest.mark.req (crashes filterwarnings=error).",
                    recommended_fix="Use [REQ-XX] in test docstrings instead.",
                )
            )

    grade_text = grade_path.read_text(encoding="utf-8") if grade_path.exists() else ""
    if "CANARY_NODEID" not in grade_text and "canary_nodeid" not in grade_text:
        findings.append(
            BenchGuardFinding(
                category="EVAL",
                subcategory="missing_canary_gate",
                triage="should_fix",
                artifact="tests/grade.py",
                description="grade.py lacks mandatory-fail contradictory canary verification.",
                recommended_fix="Repackage with TaskForge v3 4-barrier grade.py template.",
            )
        )

    # 4. ENV checks
    env_df = env_df_path.read_text(encoding="utf-8") if env_df_path.exists() else ""
    if "git gc --prune=now" not in env_df and "rm -rf /app/.git" not in env_df:
        findings.append(
            BenchGuardFinding(
                category="ENV",
                subcategory="unsealed_git_metadata",
                triage="should_fix",
                artifact="environment/Dockerfile",
                description="environment/Dockerfile does not seal or prune git history metadata.",
                recommended_fix="Repackage with TaskForge v3 single-commit sealed-git environment template.",
            )
        )
    ver_df = ver_df_path.read_text(encoding="utf-8") if ver_df_path.exists() else ""
    test_sh = test_sh_path.read_text(encoding="utf-8") if test_sh_path.exists() else ""
    sup_path = task_dir / "tests" / "_taskforge_supervisor.py"
    sup_text = sup_path.read_text(encoding="utf-8") if sup_path.exists() else ""
    if ver_df and "useradd -m -u 1001" not in ver_df:
        findings.append(
            BenchGuardFinding(
                category="ENV",
                subcategory="missing_privilege_split",
                triage="should_fix",
                artifact="tests/Dockerfile",
                description="Verifier container lacks unprivileged UID 1001 tester isolation.",
                recommended_fix="Repackage with TaskForge v3 privilege-split verifier Dockerfile.",
            )
        )
    if test_sh and "pkill -9 -u tester" not in test_sh and "pkill" not in sup_text:
        findings.append(
            BenchGuardFinding(
                category="ENV",
                subcategory="missing_worker_reap",
                triage="should_fix",
                artifact="tests/test.sh",
                description="Verifier harness does not reap residual tester processes between runs.",
                recommended_fix="Repackage with TaskForge v3 4-barrier supervisor template.",
            )
        )
    if toml_path.exists():
        toml_text = toml_path.read_text(encoding="utf-8")
        if 'environment_mode = "separate"' not in toml_text and "separate" not in toml_text:
            findings.append(
                BenchGuardFinding(
                    category="ENV",
                    subcategory="shared_verifier_mode",
                    triage="should_fix",
                    artifact="task.toml",
                    description="Task does not declare separate verifier container mode.",
                    recommended_fix="Enable separate environment_mode in task.toml.",
                )
            )
    return findings


def _build_benchguard_llm_prompts(task_dir: Path) -> tuple[str, str]:
    inst_text = (task_dir / "instruction.md").read_text(encoding="utf-8")
    patch_text = (task_dir / "solution" / "solution.patch").read_text(encoding="utf-8")
    alt_path = task_dir / "solution" / "solution_alt.patch"
    alt_text = alt_path.read_text(encoding="utf-8") if alt_path.exists() else "(not generated yet)"
    ft_path = sorted((task_dir / "tests").glob("test_feature_*.py"))[0]
    ft_text = ft_path.read_text(encoding="utf-8")
    grade_text = (task_dir / "tests" / "grade.py").read_text(encoding="utf-8")
    env_df = (task_dir / "environment" / "Dockerfile").read_text(encoding="utf-8")
    ver_df_p = task_dir / "tests" / "Dockerfile"
    ver_df = ver_df_p.read_text(encoding="utf-8") if ver_df_p.exists() else "(shared mode)"
    test_sh = (task_dir / "tests" / "test.sh").read_text(encoding="utf-8")
    sup_p = task_dir / "tests" / "_taskforge_supervisor.py"
    sup_src = sup_p.read_text(encoding="utf-8")[:14000] if sup_p.exists() else "(none)"

    system = (
        "You are BenchGuard — a Principal RLVR Benchmark Quality Auditor performing a joint 4-artifact "
        "cross-audit across `INST` (instruction.md), `GT` (solution.patch), `EVAL` (feature tests + grade.py), "
        "and `ENV` (Dockerfiles + test.sh).\n\n"
        "AUDIT TAXONOMY:\n"
        "- `INST`: Ambiguous API signatures, contradictory clauses, missing edge-case semantics, or spec leakage.\n"
        "- `GT`: Solution violates Click invariants, relies on private/undocumented behavior, or mismatches spec.\n"
        "- `EVAL`: Over-narrow assertions (e.g. brittle exact error prose or private helper assertions that reject "
        "valid independent implementations), weak tests that miss a spec clause, or grader bugs.\n"
        "- `ENV`: Container privilege leaks, reward-hack vectors, non-hermetic network/git leaks, or flaky setup.\n\n"
        "TRIAGE RULES (STRICT — ZERO HALLUCINATED FALSE POSITIVES):\n"
        "- Verify EVERY line you cite verbatim against the exact patch/test/Dockerfile shown below before flagging.\n"
        "- Note: `\" \".join(lines)` inserts a space between lines (NOT concatenation), `Group.__init__(**attrs)` forwards "
        "kwargs to `Command.__init__`, and `self.stream_mixer.output.flush()` IS an explicit flush.\n"
        "- `must_fix`: ONLY empirically verified correctness, duplicate-class/syntax, spec-test contradiction, or security "
        "defects that would wrongly reject a valid independent solver or admit a broken/cheating solver.\n"
        "- `should_fix`: Non-blocking polish improvements or minor clarity enhancements.\n"
        "- `no_fix`: Verified observation / informational note requiring no code change.\n"
        "If all 4 artifacts are clean, consistent, and watertight, return an empty `findings` list or `no_fix` notes only."
    )
    user = (
        f"TASK SLUG: {task_dir.name}\n\n"
        f"=== [INST] instruction.md ===\n{inst_text}\n\n"
        f"=== [GT] solution/solution.patch ===\n```diff\n{patch_text[:18000]}\n```\n\n"
        f"=== [GT-ALT] solution/solution_alt.patch ===\n```diff\n{alt_text[:10000]}\n```\n\n"
        f"=== [EVAL] tests/{ft_path.name} ===\n```python\n{ft_text[:18000]}\n```\n\n"
        f"=== [EVAL] tests/grade.py ===\n```python\n{grade_text[:16000]}\n```\n\n"
        f"=== [ENV] environment/Dockerfile ===\n```dockerfile\n{env_df}\n```\n\n"
        f"=== [ENV] tests/Dockerfile ===\n```dockerfile\n{ver_df}\n```\n\n"
        f"=== [ENV] tests/test.sh ===\n```bash\n{test_sh}\n```\n\n"
        f"=== [ENV] tests/_taskforge_supervisor.py ===\n```python\n{sup_src}\n```\n\n"
        "Return `BenchGuardLLMOutput` with strictly grounded findings."
    )
    return system, user


def run_benchguard_audit(
    *,
    task_dir: Path,
    gateway: LLMGateway | None = None,
    auditor_model: str = "",
) -> BenchGuardReport:
    """Execute full 4-artifact BenchGuard cross-audit (deterministic + optional cross-model LLM audit)."""
    findings = run_deterministic_benchguard_checks(task_dir)

    if gateway is not None and auditor_model:
        sys_p, usr_p = _build_benchguard_llm_prompts(task_dir)
        llm_out = gateway.complete_structured(
            schema=BenchGuardLLMOutput,
            system=sys_p,
            user=usr_p,
            stage="benchguard_4artifact_audit",
            task_slug=task_dir.name,
            model=auditor_model,
            use_cache=True,
        )
        findings.extend(llm_out.findings)

    must_fix = sum(1 for f in findings if f.triage == "must_fix")
    should_fix = sum(1 for f in findings if f.triage == "should_fix")
    no_fix = sum(1 for f in findings if f.triage == "no_fix")
    return BenchGuardReport(
        task_slug=task_dir.name,
        generated_at_utc=datetime.now(UTC).isoformat(),
        auditor_model=auditor_model or "deterministic-only",
        findings=findings,
        must_fix_count=must_fix,
        should_fix_count=should_fix,
        no_fix_count=no_fix,
        passed=(must_fix == 0),
    )
