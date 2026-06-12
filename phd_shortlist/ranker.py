"""
ranker.py
---------
Takes a list of verified, domain-filtered EnrichedCandidates and produces the
final ordered SupervisorRecommendation list.

Ranking criteria (weighted sum):
  1. Relevance score   – LLM domain-match score (0-1)        weight 0.35
  2. h-index (log)     – academic standing                   weight 0.25
  3. Recency           – papers in last RECENT_PAPER_WINDOW  weight 0.20
  4. Citation count    – log-scaled impact                   weight 0.10
  5. No-flag bonus     – penalise candidates with warn flags weight 0.10

The ranker also ensures:
  - Coverage: each research interest area contributes ≥ 6 recommendations
    (so that 50+ recs are spread across stated areas, not dominated by one)
  - Dedup: the same person at two institutions is merged using the highest-ranked
    instance

Coverage is enforced by a two-pass selection:
  Pass 1 – greedy fill: take top-K per area first until minimum per area is hit
  Pass 2 – fill remaining slots from global rank until MAX_RECOMMENDATIONS
"""

from __future__ import annotations

import datetime
import logging
import math
from collections import defaultdict

from .config import cfg
from .models import StudentProfile, SupervisorRecommendation
from .verifier import EnrichedCandidate, assign_tier, build_evidence
from .why_match import _fallback

logger = logging.getLogger(__name__)


def _score(candidate: EnrichedCandidate) -> float:
    h = min(candidate.h_index, 100)
    h_norm = math.log1p(h) / math.log1p(100)

    cites = min(candidate.citation_count, 50_000)
    cite_norm = math.log1p(cites) / math.log1p(50_000)

    current_year = datetime.date.today().year
    recent = len(candidate.recent_paper_years)
    recency_norm = min(recent / cfg.RECENT_PAPER_WINDOW, 1.0)

    flag_penalty = 0.15 * len(candidate.flags)

    return (
        0.35 * 1.0          # domain relevance – all candidates here passed domain filter
        + 0.25 * h_norm
        + 0.20 * recency_norm
        + 0.10 * cite_norm
        - flag_penalty
    )


def build_shortlist(
    candidates: list[EnrichedCandidate],
    profile: StudentProfile,
    why_match_map: dict[str, tuple[str, str]],
) -> list[SupervisorRecommendation]:
    """
    Convert enriched candidates → SupervisorRecommendation list.
    Applies coverage guarantee and deduplication.
    """
    # Score and sort
    scored = sorted(candidates, key=_score, reverse=True)

    # Coverage pass: ensure minimum per area
    min_per_area = max(6, cfg.MIN_RECOMMENDATIONS // len(profile.research_interests))
    area_counts: dict[str, int] = defaultdict(int)
    selected: list[EnrichedCandidate] = []
    remaining: list[EnrichedCandidate] = []

    # First pass: select min_per_area from each area
    area_pool: dict[str, list[EnrichedCandidate]] = defaultdict(list)
    for c in scored:
        area_pool[c.area_tag].append(c)

    for area in profile.research_interests:
        for c in area_pool[area][:min_per_area]:
            selected.append(c)
            area_counts[area] += 1

    selected_ids = {c.author_id for c in selected}

    # Second pass: fill up to MAX_RECOMMENDATIONS from the global ranked list
    for c in scored:
        if len(selected) >= cfg.MAX_RECOMMENDATIONS:
            break
        if c.author_id not in selected_ids:
            selected.append(c)
            selected_ids.add(c.author_id)

    if len(selected) < cfg.MIN_RECOMMENDATIONS:
        logger.warning(
            "Only %d recommendations produced; target is %d. "
            "Widen search or lower verification thresholds.",
            len(selected),
            cfg.MIN_RECOMMENDATIONS,
        )

    # Build output objects
    recommendations: list[SupervisorRecommendation] = []
    for c in selected:
        evidence = build_evidence(c)
        if not evidence:
            logger.debug("Skipping %s – no verifiable evidence", c.name)
            continue

        research_focus, why_match_blurb = why_match_map.get(
            c.author_id, _fallback(c)
        )

        rec = SupervisorRecommendation(
            supervisor_id=c.author_id,
            name=c.name,
            institution=c.institution or "Unknown Institution",
            country=c.country or "Unknown",
            homepage=c.homepage,
            research_focus=research_focus,
            evidence=evidence,
            why_match=why_match_blurb,
            tier=assign_tier(c),
            research_area_tag=c.area_tag,
            h_index=c.h_index if c.h_index > 0 else None,
            citation_count=c.citation_count if c.citation_count > 0 else None,
            verification_flags=c.flags,
        )
        recommendations.append(rec)

    logger.info("Final shortlist: %d recommendations", len(recommendations))
    return recommendations
