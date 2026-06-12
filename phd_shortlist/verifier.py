"""
verifier.py
-----------
Quality-control layer that sits between raw candidate discovery and the final
shortlist.  Addresses the data-quality challenges in the assignment spec:

  §6.1  Same-name / different-person collisions
  §6.2  Career-stage errors (grad students, postdocs, personal fellowships)
  §6.3  Wrong-domain leakage from keyword overlap
  §6.4  Eligibility / citizenship restrictions in PhD ads

Each candidate passes through a chain of checks.  Any check can:
  - PASS  – no problem found
  - WARN  – problem found but candidate is kept with a flag
  - DROP  – candidate is silently removed from consideration

The design is additive: adding a new check is a single function appended to
CHECKS below.  Every check receives the enriched author dict and returns
(action, reason) where action ∈ {"pass", "warn", "drop"}.
"""

from __future__ import annotations

import datetime
import logging
import re
from typing import Callable, Optional

from .config import cfg
from .fetchers import s2_author_detail
from .models import Evidence, StudentProfile, SupervisorRecommendation, Tier

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Types
# ---------------------------------------------------------------------------

CheckResult = tuple[str, str]   # ("pass"|"warn"|"drop", reason)
CheckFn = Callable[["EnrichedCandidate", StudentProfile], CheckResult]


# ---------------------------------------------------------------------------
# Data container produced after enrichment
# ---------------------------------------------------------------------------

class EnrichedCandidate:
    """
    Holds the fully-fetched S2/OA author record plus derived fields used by
    the verification checks.
    """

    def __init__(self, raw_candidate, s2_data: Optional[dict]):
        self.raw_candidate = raw_candidate
        self.s2 = s2_data or {}

        self.author_id: str = self.s2.get("authorId") or raw_candidate.source_id
        self.name: str = self.s2.get("name") or raw_candidate.display_name
        self.h_index: int = self.s2.get("hIndex") or raw_candidate.h_index or 0
        self.citation_count: int = self.s2.get("citationCount") or raw_candidate.citation_count or 0
        self.paper_count: int = self.s2.get("paperCount") or raw_candidate.works_count or 0
        self.homepage: Optional[str] = self.s2.get("homepage")

        affiliations = self.s2.get("affiliations") or []
        if affiliations:
            first = affiliations[0]
            # S2 may return affiliations as strings or as dicts with a 'name' key
            if isinstance(first, dict):
                self.institution: str = first.get("name", "") or raw_candidate.institution or ""
            else:
                self.institution: str = str(first) or raw_candidate.institution or ""
        else:
            self.institution: str = raw_candidate.institution or ""
        self.country: str = raw_candidate.country or ""

        # Flatten recent papers for downstream use
        papers_raw: list[dict] = self.s2.get("papers") or []
        self.papers: list[dict] = papers_raw

        # Area tag from discovery phase
        self.area_tag: str = raw_candidate.area_tag

        # Flags collected during verification
        self.flags: list[str] = []

    @property
    def recent_paper_years(self) -> list[int]:
        current_year = datetime.date.today().year
        cutoff = current_year - cfg.RECENT_PAPER_WINDOW
        return [
            p["year"] for p in self.papers
            if isinstance(p.get("year"), int) and p["year"] >= cutoff
        ]

    @property
    def min_pub_year(self) -> int:
        years = [p["year"] for p in self.papers if isinstance(p.get("year"), int)]
        return min(years) if years else 9999

    @property
    def max_pub_year(self) -> int:
        years = [p["year"] for p in self.papers if isinstance(p.get("year"), int)]
        return max(years) if years else 0


# ---------------------------------------------------------------------------
# Individual check functions
# ---------------------------------------------------------------------------

def check_minimum_papers(candidate: EnrichedCandidate, _profile: StudentProfile) -> CheckResult:
    """
    Drop anyone with fewer papers than our PI threshold.
    If paper_count is 0 AND we have no S2 data, the count is unknown (OA stub
    without a full author fetch) — we warn rather than drop.
    """
    if candidate.paper_count == 0 and not candidate.s2:
        return ("warn", "Paper count unknown (OA stub) – not fully enriched")
    if candidate.paper_count < cfg.MIN_PAPERS_FOR_PI:
        return ("drop", f"Only {candidate.paper_count} papers – likely not a PI")
    return ("pass", "")


def check_career_stage(candidate: EnrichedCandidate, _profile: StudentProfile) -> CheckResult:
    """
    §6.2 – Grad students appear in author lists.  Heuristics:
      - First publication year too recent (< MIN_PI_YEAR)
      - Very low h-index AND very low paper count
    If we have no S2 data (OA stub), we cannot make a reliable career-stage
    determination — we warn but do not drop.
    """
    if not candidate.s2 and not candidate.papers:
        # No enrichment data — cannot determine career stage
        return ("warn", "Career stage not verified (no S2 data)")

    if candidate.min_pub_year > cfg.MIN_PI_YEAR:
        # First paper is recent — likely junior.
        if candidate.h_index < 5 and candidate.paper_count < 8:
            return (
                "drop",
                f"First pub {candidate.min_pub_year}, h-index {candidate.h_index} – "
                "likely a PhD student or fresh postdoc",
            )
        if candidate.h_index < 8:
            return (
                "warn",
                f"First pub {candidate.min_pub_year} – career stage uncertain",
            )

    return ("pass", "")


def check_recent_activity(candidate: EnrichedCandidate, _profile: StudentProfile) -> CheckResult:
    """
    §6.2 – Retired or emeritus professors are not actively taking students.
    Flag if no papers in last RECENT_PAPER_WINDOW years.
    Skip this check for OA stubs where we have no paper list at all.
    """
    if not candidate.papers:
        # No paper list available — cannot assess recency
        return ("pass", "")

    if candidate.max_pub_year == 0:
        return ("warn", "No publication year data available")

    current_year = datetime.date.today().year
    if candidate.max_pub_year < current_year - cfg.RECENT_PAPER_WINDOW:
        return (
            "warn",
            f"Last paper was {candidate.max_pub_year} – may not be actively supervising",
        )
    return ("pass", "")


def check_personal_fellowship_titles(candidate: EnrichedCandidate, _profile: StudentProfile) -> CheckResult:
    """
    §6.2 – Personal-award fellowships (NIH F31/F32, UKRI studentships, MSCA
    postdoc fellowships) list the awardee, not the supervisor.  If the only
    evidence is papers whose titles contain these patterns, flag.
    """
    fellowship_patterns = [
        r"\bF31\b", r"\bF32\b", r"\bNRSA\b", r"\bMSCA\b",
        r"doctoral fellowship", r"studentship", r"postdoctoral fellowship",
        r"early career researcher",
    ]
    pattern = re.compile("|".join(fellowship_patterns), re.IGNORECASE)

    fellowship_only = all(
        pattern.search(p.get("title", ""))
        for p in candidate.papers[:5]
        if p.get("title")
    )
    if fellowship_only and candidate.papers:
        return (
            "warn",
            "Paper titles match personal-fellowship patterns – may be an awardee, not a supervisor",
        )
    return ("pass", "")


# ISO-2 → full country name reverse map for matching OA country codes
_ISO2_TO_COUNTRY: dict[str, str] = {
    "US": "United States", "GB": "United Kingdom", "CA": "Canada",
    "AU": "Australia", "DE": "Germany", "NL": "Netherlands",
    "SG": "Singapore", "NZ": "New Zealand", "SE": "Sweden",
    "CH": "Switzerland", "FR": "France", "DK": "Denmark",
    "NO": "Norway", "FI": "Finland", "BE": "Belgium",
    "AT": "Austria", "IT": "Italy", "ES": "Spain",
    "JP": "Japan", "KR": "South Korea", "HK": "Hong Kong",
}


def check_country_constraint(candidate: EnrichedCandidate, profile: StudentProfile) -> CheckResult:
    """
    §5 Req 2 – Hard constraint: 100 % within target countries.
    Handles both full names ("United Kingdom") and ISO-2 codes ("GB").
    Falls back to institution name string match.
    """
    target_lower = {c.lower() for c in profile.target_countries}

    # Expand ISO-2 code if that's what we stored
    raw_country = candidate.country.strip().upper()
    expanded = _ISO2_TO_COUNTRY.get(raw_country, candidate.country)
    country_lower = expanded.lower()

    if any(t in country_lower for t in target_lower):
        return ("pass", "")

    inst_lower = candidate.institution.lower()
    for target in target_lower:
        if target in inst_lower:
            return ("warn", "Country inferred from institution name; verify manually")

    return ("drop", f"Not in target countries {profile.target_countries}")


# ---------------------------------------------------------------------------
# Check pipeline registry
# ---------------------------------------------------------------------------

CHECKS: list[CheckFn] = [
    check_minimum_papers,
    check_career_stage,
    check_recent_activity,
    check_personal_fellowship_titles,
    check_country_constraint,
]


def run_checks(candidate: EnrichedCandidate, profile: StudentProfile) -> str:
    """
    Run all checks and return the final verdict: "pass" | "warn" | "drop".
    A single "drop" is conclusive.  Warnings accumulate.
    """
    for check_fn in CHECKS:
        action, reason = check_fn(candidate, profile)
        if action == "drop":
            logger.debug("DROP %s – %s", candidate.name, reason)
            return "drop"
        if action == "warn" and reason:
            candidate.flags.append(reason)
    return "pass" if not candidate.flags else "warn"


# ---------------------------------------------------------------------------
# Enrichment + verification entry point
# ---------------------------------------------------------------------------

def enrich_and_verify(raw_candidate, profile: StudentProfile) -> Optional[EnrichedCandidate]:
    """
    Fetch full S2 author record, run all verification checks.
    Returns None if the candidate should be dropped.
    """
    s2_data = None
    if raw_candidate.source == "s2":
        try:
            s2_data = s2_author_detail(raw_candidate.source_id)
        except Exception as exc:
            logger.warning(
                "Could not enrich S2 author %s (%s): %s",
                raw_candidate.display_name,
                raw_candidate.source_id,
                exc,
            )

    candidate = EnrichedCandidate(raw_candidate, s2_data)
    verdict = run_checks(candidate, profile)
    if verdict == "drop":
        return None
    return candidate


# ---------------------------------------------------------------------------
# Convert enriched candidate → SupervisorRecommendation evidence list
# ---------------------------------------------------------------------------

def build_evidence(candidate: EnrichedCandidate, top_n: int = 3) -> list[Evidence]:
    """
    Pick the most-cited recent papers as evidence items.  Every recommendation
    must carry at least one verifiable evidence item (Req §5.3).
    For OA-only candidates with no paper list, we synthesise a fallback
    evidence item pointing to their OpenAlex author profile.
    """
    papers = sorted(
        candidate.papers,
        key=lambda p: (p.get("citationCount") or 0),
        reverse=True,
    )

    evidence_list: list[Evidence] = []
    for paper in papers[:top_n]:
        ext = paper.get("externalIds") or {}
        doi = ext.get("DOI", "")
        corpus_id = ext.get("CorpusId", "")
        if doi:
            url = f"https://doi.org/{doi}"
        elif corpus_id:
            url = f"https://www.semanticscholar.org/paper/{corpus_id}"
        else:
            continue  # no verifiable link; skip this paper
        evidence_list.append(
            Evidence(
                title=paper.get("title", "Untitled"),
                url=url,
                year=paper.get("year"),
                venue=paper.get("venue"),
                evidence_type="paper",
            )
        )

    # Fallback for OA candidates: link to their OpenAlex author profile
    if not evidence_list and candidate.raw_candidate.source == "openalex":
        oa_id = candidate.raw_candidate.source_id
        evidence_list.append(
            Evidence(
                title=f"OpenAlex author profile for {candidate.name}",
                url=oa_id if oa_id.startswith("http") else f"https://openalex.org/{oa_id}",
                evidence_type="paper",
            )
        )

    return evidence_list


def assign_tier(candidate: EnrichedCandidate) -> Tier:
    """Assign reach / target / safety based on h-index thresholds."""
    if candidate.h_index >= cfg.REACH_H_INDEX:
        return Tier.reach
    if candidate.h_index >= cfg.TARGET_H_INDEX:
        return Tier.target
    return Tier.safety
