"""Synthetic M6 evaluation benchmark measuring precision, recall, and baseline delta."""

from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import datetime

from app.jd_intelligence import StructuredJDExtraction
from app.profile import CandidateProfile
from app.ranking import JobInput, RankingVerdict, ScoringConfig, score_job


@dataclass(slots=True)
class LabeledFixtureCase:
    """One labeled synthetic job case for deterministic M6 regression benchmarking."""

    job: JobInput
    expected_relevant: bool
    extraction: StructuredJDExtraction | None = None


@dataclass(slots=True)
class EvaluationReport:
    """Measured fixture metrics separated cleanly from unmeasured live throughput."""

    total_cases: int
    relevant_total: int
    top_k: int
    top_k_precision: float
    relevant_recall: float
    title_only_baseline_recall: float
    ineligible_leaked_into_top: int
    elapsed_seconds: float
    fixture_only: bool = True


def _is_title_only_match(title: str, role_families: list[str]) -> bool:
    low = title.lower()
    for fam in role_families:
        tokens = [t for t in fam.replace("_", " ").lower().split() if t]
        if tokens and any(tok in low for tok in tokens):
            return True
    return False


def evaluate_ranking_against_labeled_set(
    cases: list[LabeledFixtureCase],
    *,
    profile: CandidateProfile,
    scoring_config: ScoringConfig,
    now: datetime,
    top_k: int = 10,
    min_relevant_score: int = 55,
) -> EvaluationReport:
    """Run deterministic ranking on labeled synthetic cases and compare to title-only baseline."""
    t0 = time.monotonic()
    scored: list[tuple[LabeledFixtureCase, RankingVerdict]] = []
    for case in cases:
        verdict = score_job(
            case.job,
            profile,
            scoring_config,
            now=now,
            extraction=case.extraction,
        )
        scored.append((case, verdict))

    def _order_key(
        pair: tuple[LabeledFixtureCase, RankingVerdict],
    ) -> tuple[int, int, int, int, int]:
        case, v = pair
        elig_rank = {"eligible": 0, "needs_review": 1, "ineligible": 2}[v.eligibility]
        return (elig_rank, -v.fit_lower, -v.score, case.job.id or 0, 0)

    ordered = sorted(scored, key=_order_key)
    effective_k = min(top_k, len(ordered))
    top_slice = ordered[:effective_k]

    top_hits = sum(1 for case, _v in top_slice if case.expected_relevant)
    top_k_precision = top_hits / effective_k if effective_k > 0 else 0.0
    ineligible_in_top = sum(
        1 for _c, v in top_slice if v.eligibility == "ineligible" and v.score >= min_relevant_score
    )

    relevant_cases = [(case, v) for case, v in ordered if case.expected_relevant]
    relevant_total = len(relevant_cases)
    surfaced_relevant = sum(
        1
        for _case, v in relevant_cases
        if v.eligibility != "ineligible" and v.score >= min_relevant_score
    )
    relevant_recall = surfaced_relevant / relevant_total if relevant_total > 0 else 0.0

    baseline_hits = sum(
        1
        for case, _v in relevant_cases
        if _is_title_only_match(case.job.title, profile.preferences.role_families)
    )
    title_only_recall = baseline_hits / relevant_total if relevant_total > 0 else 0.0

    return EvaluationReport(
        total_cases=len(cases),
        relevant_total=relevant_total,
        top_k=effective_k,
        top_k_precision=round(top_k_precision, 4),
        relevant_recall=round(relevant_recall, 4),
        title_only_baseline_recall=round(title_only_recall, 4),
        ineligible_leaked_into_top=ineligible_in_top,
        elapsed_seconds=round(time.monotonic() - t0, 4),
        fixture_only=True,
    )
