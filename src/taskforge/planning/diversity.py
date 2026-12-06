"""Pure-Python 6-axis orthogonal diversity scorer with TF-IDF cosine + AST symbol Jaccard."""

from __future__ import annotations

import math
import re
from collections import Counter

from ..config import DiversitySettings
from ..models.knowledge import UpstreamDeltaCorpus
from ..models.task_spec import OrthogonalityScore, TaskSpec

_WORD_RE = re.compile(r"[a-z0-9_]{2,}")

# Weighted composite orthogonality weights summing to 1.0
AXIS_WEIGHTS = (
    0.20,  # domain_distance
    0.25,  # symbol_jaccard_distance
    0.15,  # mechanism_distance
    0.10,  # surface_jaccard_distance
    0.15,  # semantic_distance
    0.15,  # upstream_novelty_distance
)


def _tokenize_features(text: str) -> Counter[str]:
    """Build hybrid word-(1,2)-gram + character-3-gram term counts (zero external ML deps)."""
    norm = re.sub(r"\s+", " ", text.lower()).strip()
    words = _WORD_RE.findall(norm)
    counts: Counter[str] = Counter()
    for w in words:
        counts[f"w:{w}"] += 1
    for i in range(len(words) - 1):
        counts[f"b:{words[i]}_{words[i + 1]}"] += 1
    # Character 3-grams over alphanumeric chunks capture identifier morphology
    compact = re.sub(r"[^a-z0-9_]+", " ", norm)
    for token in compact.split():
        if len(token) >= 3:
            for j in range(len(token) - 2):
                counts[f"c:{token[j : j + 3]}"] += 1
    return counts


def tfidf_cosine_similarity(doc_a: str, doc_b: str, corpus_docs: list[str] | None = None) -> float:
    """Compute TF-IDF cosine similarity in [0.0, 1.0] between two texts using pure Python."""
    docs = [doc_a, doc_b, *(corpus_docs or [])]
    tf_list = [_tokenize_features(d) for d in docs]
    n_docs = len(tf_list)
    df: Counter[str] = Counter()
    for tf in tf_list:
        for term in tf:
            df[term] += 1

    def _vec(tf: Counter[str]) -> dict[str, float]:
        vec: dict[str, float] = {}
        for term, cnt in tf.items():
            idf = math.log((n_docs + 1.0) / (df[term] + 1.0)) + 1.0
            vec[term] = (1.0 + math.log(cnt)) * idf
        return vec

    va = _vec(tf_list[0])
    vb = _vec(tf_list[1])
    if not va or not vb:
        return 0.0
    dot = sum(val * vb.get(term, 0.0) for term, val in va.items())
    norm_a = math.sqrt(sum(v * v for v in va.values()))
    norm_b = math.sqrt(sum(v * v for v in vb.values()))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return max(0.0, min(1.0, dot / (norm_a * norm_b)))


def jaccard_distance(set_a: set[str], set_b: set[str]) -> float:
    """Return 1 - |A ∩ B| / |A ∪ B|, or 1.0 if both sets are empty."""
    if not set_a and not set_b:
        return 1.0
    union = set_a | set_b
    if not union:
        return 1.0
    return 1.0 - (len(set_a & set_b) / len(union))


def spec_to_text(spec: TaskSpec, *, include_paths: bool = True) -> str:
    """Render a TaskSpec's behavioral semantics into a compact text document for TF-IDF scoring."""
    parts = [
        spec.slug.replace("-", " "),
        spec.contract.feature_title,
        spec.contract.summary,
        " ".join(spec.contract.public_api_changes),
        " ".join(r.statement for r in spec.contract.requirements),
    ]
    if include_paths:
        parts.extend([" ".join(spec.target_files), " ".join(spec.target_symbols)])
    return "\n".join(p for p in parts if p)


def score_candidate_orthogonality(
    *,
    candidate: TaskSpec,
    accepted: list[TaskSpec],
    upstream_corpus: UpstreamDeltaCorpus,
    settings: DiversitySettings,
    evaluation_phase: str = "pre_synthesis",
    actual_symbols_override: list[str] | None = None,
    accepted_actual_symbols: dict[str, list[str]] | None = None,
) -> OrthogonalityScore:
    """Evaluate a candidate TaskSpec across all 6 orthogonal diversity axes."""
    cand_text = spec_to_text(candidate)
    cand_semantic_only = spec_to_text(candidate, include_paths=False)
    cand_symbols = set(actual_symbols_override or candidate.target_symbols or candidate.target_files)
    cand_surfaces = {s.lower() for s in candidate.cli_surfaces}

    # Axis 6: Upstream anti-collision novelty distance (semantic-only so touching core.py isn't penalized)
    corpus_docs = upstream_corpus.corpus_documents
    max_up_sim = 0.0
    for doc in corpus_docs:
        sim = tfidf_cosine_similarity(cand_semantic_only, doc, corpus_docs)
        if sim > max_up_sim:
            max_up_sim = sim

    # Direct high-signal upstream PR phrase collision guard
    lower_cand = cand_text.lower()
    blocked_hits: list[str] = []
    for commit in upstream_corpus.blocked_commits:
        subj = commit.subject.lower()
        # Catch exact PR feature collisions such as Parameter.spec / context_settings on CliRunner.invoke
        for marker in ("parameter.spec", "human_readable_name", "echoingstdin", "non-hyphenated"):
            if marker in subj and marker in lower_cand:
                blocked_hits.append(f"Collides with post-8.5.1 upstream commit: {commit.subject}")
        if (
            "context_settings" in subj
            and "clirunner" in subj
            and "context_settings" in lower_cand
            and "clirunner" in lower_cand
        ):
            blocked_hits.append(f"Collides with post-8.5.1 upstream commit: {commit.subject}")

    upstream_dist = 0.0 if blocked_hits else round(1.0 - max_up_sim, 4)

    if not accepted:
        domain_dist = 1.0
        symbol_dist = 1.0
        mech_dist = 1.0
        surface_dist = 1.0
        sem_dist = 1.0
    else:
        accepted_domains = {s.domain_id for s in accepted}
        accepted_mechs = {s.mechanism_class for s in accepted}
        domain_dist = 0.0 if candidate.domain_id in accepted_domains else 1.0
        mech_dist = 0.0 if candidate.mechanism_class in accepted_mechs else 1.0

        sym_dists: list[float] = []
        surf_dists: list[float] = []
        sem_dists: list[float] = []
        all_spec_docs = [cand_text, *(spec_to_text(a) for a in accepted)]

        for other in accepted:
            other_syms = set(
                (accepted_actual_symbols or {}).get(other.slug)
                or other.target_symbols
                or other.target_files
            )
            sym_dists.append(jaccard_distance(cand_symbols, other_syms))
            surf_dists.append(jaccard_distance(cand_surfaces, {s.lower() for s in other.cli_surfaces}))
            sim = tfidf_cosine_similarity(cand_text, spec_to_text(other), all_spec_docs)
            sem_dists.append(1.0 - sim)

        symbol_dist = round(min(sym_dists), 4)
        surface_dist = round(min(surf_dists), 4)
        sem_dist = round(min(sem_dists), 4)

    composite = round(
        AXIS_WEIGHTS[0] * domain_dist
        + AXIS_WEIGHTS[1] * symbol_dist
        + AXIS_WEIGHTS[2] * mech_dist
        + AXIS_WEIGHTS[3] * surface_dist
        + AXIS_WEIGHTS[4] * sem_dist
        + AXIS_WEIGHTS[5] * upstream_dist,
        4,
    )

    reasons: list[str] = list(blocked_hits)
    if domain_dist < settings.min_domain_distance:
        reasons.append(f"domain_distance {domain_dist:.2f} < {settings.min_domain_distance:.2f}")
    if symbol_dist < settings.min_symbol_jaccard_distance:
        reasons.append(
            f"symbol_jaccard_distance {symbol_dist:.2f} < {settings.min_symbol_jaccard_distance:.2f}"
        )
    if mech_dist < settings.min_mechanism_distance:
        reasons.append(f"mechanism_distance {mech_dist:.2f} < {settings.min_mechanism_distance:.2f}")
    if surface_dist < settings.min_surface_jaccard_distance:
        reasons.append(
            f"surface_jaccard_distance {surface_dist:.2f} < {settings.min_surface_jaccard_distance:.2f}"
        )
    if sem_dist < settings.min_semantic_distance:
        reasons.append(f"semantic_distance {sem_dist:.2f} < {settings.min_semantic_distance:.2f}")
    if upstream_dist < settings.min_upstream_novelty_distance:
        reasons.append(
            f"upstream_novelty_distance {upstream_dist:.2f} < {settings.min_upstream_novelty_distance:.2f}"
        )
    if composite < settings.min_composite_score:
        reasons.append(f"composite_score {composite:.2f} < {settings.min_composite_score:.2f}")

    return OrthogonalityScore(
        evaluation_phase="post_synthesis" if evaluation_phase == "post_synthesis" else "pre_synthesis",
        domain_distance=domain_dist,
        symbol_jaccard_distance=symbol_dist,
        mechanism_distance=mech_dist,
        surface_jaccard_distance=surface_dist,
        semantic_distance=sem_dist,
        upstream_novelty_distance=upstream_dist,
        composite_score=composite,
        passed=len(reasons) == 0,
        rejection_reasons=reasons,
    )


def compute_portfolio_distance_matrices(
    specs: list[TaskSpec],
    *,
    actual_symbols: dict[str, list[str]] | None = None,
) -> tuple[dict[str, dict[str, float]], dict[str, dict[str, float]]]:
    """Compute NxN pairwise symbol-Jaccard and TF-IDF semantic distance matrices for reporting/UI."""
    docs = {s.slug: spec_to_text(s) for s in specs}
    all_docs = list(docs.values())
    sym_matrix: dict[str, dict[str, float]] = {}
    sem_matrix: dict[str, dict[str, float]] = {}

    for a in specs:
        sym_a = set((actual_symbols or {}).get(a.slug) or a.target_symbols or a.target_files)
        sym_matrix[a.slug] = {}
        sem_matrix[a.slug] = {}
        for b in specs:
            if a.slug == b.slug:
                sym_matrix[a.slug][b.slug] = 0.0
                sem_matrix[a.slug][b.slug] = 0.0
            else:
                sym_b = set((actual_symbols or {}).get(b.slug) or b.target_symbols or b.target_files)
                sym_matrix[a.slug][b.slug] = round(jaccard_distance(sym_a, sym_b), 4)
                sem_matrix[a.slug][b.slug] = round(
                    1.0 - tfidf_cosine_similarity(docs[a.slug], docs[b.slug], all_docs), 4
                )
    return sym_matrix, sem_matrix
