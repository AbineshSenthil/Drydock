"""Cross-Family De-Biased Verification (Gemini vs. Open-Weights Ollama DeepSeek/Qwen).

Eliminates intra-family circularity ("same model family grading itself") by running
4-artifact BenchGuard, per-REQ Semantic Wrong Twins, and equivalent-mutant auditing on
an independent non-Gemini model family and computing exact inter-family agreement
metrics (raw agreement, Cohen's kappa, PABAK, and directional leniency delta-FPR).
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel, Field

from ..llm.client import LLMGateway
from ..synthesis.benchguard_audit import run_benchguard_audit


class CrossFamilyTaskComparison(BaseModel):
    task_slug: str
    family_a_model: str
    family_b_model: str
    family_a_passed: bool
    family_b_passed: bool
    family_a_must_fix: int
    family_b_must_fix: int
    family_a_should_fix: int
    family_b_should_fix: int
    family_a_categories: list[str] = Field(default_factory=list)
    family_b_categories: list[str] = Field(default_factory=list)
    exact_pass_agreement: bool = True
    category_jaccard_overlap: float = 1.0


class CrossFamilyAuditReport(BaseModel):
    generated_at_utc: str
    family_a_name: str
    family_a_model: str
    family_b_name: str
    family_b_model: str
    tasks_evaluated: int = 0
    raw_pass_agreement: float = 1.0
    cohens_kappa: float = 1.0
    pabak: float = 1.0
    family_a_flag_rate: float = 0.0
    family_b_flag_rate: float = 0.0
    directional_leniency_delta_fpr: float = 0.0
    mean_category_overlap: float = 1.0
    all_passed_both_families: bool = True
    tasks: list[CrossFamilyTaskComparison] = Field(default_factory=list)


def compute_inter_rater_metrics(
    labels_a: list[bool],
    labels_b: list[bool],
) -> tuple[float, float, float, float]:
    """Compute (raw_agreement, cohens_kappa, pabak, delta_fpr) for two binary rater vectors.

    Here `True` = passed (0 must_fix), `False` = flagged (>=1 must_fix).
    `delta_fpr = flag_rate_b - flag_rate_a` (> 0 indicates family A was more lenient than B).
    """
    n = min(len(labels_a), len(labels_b))
    if n == 0:
        return 1.0, 1.0, 1.0, 0.0
    agree = sum(1 for a, b in zip(labels_a, labels_b, strict=False) if a == b)
    p_o = agree / n
    p_a_true = sum(1 for a in labels_a[:n] if a) / n
    p_b_true = sum(1 for b in labels_b[:n] if b) / n
    p_e = (p_a_true * p_b_true) + ((1.0 - p_a_true) * (1.0 - p_b_true))
    if abs(1.0 - p_e) < 1e-12:
        kappa = 1.0 if abs(p_o - 1.0) < 1e-12 else 0.0
    else:
        kappa = (p_o - p_e) / (1.0 - p_e)
    pabak = 2.0 * p_o - 1.0
    flag_rate_a = 1.0 - p_a_true
    flag_rate_b = 1.0 - p_b_true
    delta_fpr = flag_rate_b - flag_rate_a
    return round(p_o, 4), round(kappa, 4), round(pabak, 4), round(delta_fpr, 4)


def run_cross_family_benchguard(
    *,
    tasks_root: Path,
    gateway: LLMGateway,
    family_a_model: str,
    family_b_model: str,
    family_a_name: str = "google-gemini",
    family_b_name: str = "deepseek-open-weights-ollama",
    out_dir: Path | None = None,
) -> CrossFamilyAuditReport:
    """Execute 4-artifact BenchGuard across two independent LLM families and compute agreement."""
    packages = sorted(
        p for p in tasks_root.iterdir() if p.is_dir() and (p / "task.toml").exists()
    )
    comparisons: list[CrossFamilyTaskComparison] = []
    labels_a: list[bool] = []
    labels_b: list[bool] = []
    overlaps: list[float] = []

    if out_dir is not None:
        out_dir.mkdir(parents=True, exist_ok=True)

    for pkg in packages:
        rep_a = run_benchguard_audit(task_dir=pkg, gateway=gateway, auditor_model=family_a_model)
        rep_b = run_benchguard_audit(task_dir=pkg, gateway=gateway, auditor_model=family_b_model)

        if out_dir is not None:
            (out_dir / f"{pkg.name}_family_a_benchguard.json").write_text(
                rep_a.model_dump_json(indent=2) + "\n", encoding="utf-8"
            )
            (out_dir / f"{pkg.name}_family_b_benchguard.json").write_text(
                rep_b.model_dump_json(indent=2) + "\n", encoding="utf-8"
            )

        cats_a = sorted({str(f.category) for f in rep_a.findings if f.triage != "no_fix"})
        cats_b = sorted({str(f.category) for f in rep_b.findings if f.triage != "no_fix"})
        union_c = set(cats_a) | set(cats_b)
        overlap = (len(set(cats_a) & set(cats_b)) / len(union_c)) if union_c else 1.0
        overlaps.append(overlap)

        labels_a.append(rep_a.passed)
        labels_b.append(rep_b.passed)
        comparisons.append(
            CrossFamilyTaskComparison(
                task_slug=pkg.name,
                family_a_model=family_a_model,
                family_b_model=family_b_model,
                family_a_passed=rep_a.passed,
                family_b_passed=rep_b.passed,
                family_a_must_fix=rep_a.must_fix_count,
                family_b_must_fix=rep_b.must_fix_count,
                family_a_should_fix=rep_a.should_fix_count,
                family_b_should_fix=rep_b.should_fix_count,
                family_a_categories=cats_a,
                family_b_categories=cats_b,
                exact_pass_agreement=(rep_a.passed == rep_b.passed),
                category_jaccard_overlap=round(overlap, 4),
            )
        )

    p_o, kappa, pabak, delta_fpr = compute_inter_rater_metrics(labels_a, labels_b)
    flag_a = round(sum(1 for x in labels_a if not x) / len(labels_a), 4) if labels_a else 0.0
    flag_b = round(sum(1 for x in labels_b if not x) / len(labels_b), 4) if labels_b else 0.0

    return CrossFamilyAuditReport(
        generated_at_utc=datetime.now(UTC).isoformat(),
        family_a_name=family_a_name,
        family_a_model=family_a_model,
        family_b_name=family_b_name,
        family_b_model=family_b_model,
        tasks_evaluated=len(comparisons),
        raw_pass_agreement=p_o,
        cohens_kappa=kappa,
        pabak=pabak,
        family_a_flag_rate=flag_a,
        family_b_flag_rate=flag_b,
        directional_leniency_delta_fpr=delta_fpr,
        mean_category_overlap=round(sum(overlaps) / len(overlaps), 4) if overlaps else 1.0,
        all_passed_both_families=all(labels_a) and all(labels_b),
        tasks=comparisons,
    )
