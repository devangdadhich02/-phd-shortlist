"""
candidate_finder.py
-------------------
Turns a StudentProfile into a raw list of (author_id, source, raw_data) tuples
by querying Semantic Scholar and OpenAlex.

Strategy
--------
For every research interest area:
  1. Query S2 paper search with area + country keywords → extract authors
  2. Query OpenAlex author search with area keyword, filtered by country

Authors are deduplicated by (normalised name, institution) before returning so
that the downstream verifier doesn't do redundant work.
"""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass, field
from typing import Optional

from .config import cfg
from .fetchers import oa_search_authors, oa_search_works, s2_search_papers
from .models import StudentProfile

logger = logging.getLogger(__name__)

# ISO-3166-alpha-2 for countries we commonly see in target lists.
# OpenAlex expects alpha-2 for country filters.
_COUNTRY_TO_ISO2: dict[str, str] = {
    "United States": "US",
    "United Kingdom": "GB",
    "Canada": "CA",
    "Australia": "AU",
    "Germany": "DE",
    "Netherlands": "NL",
    "Singapore": "SG",
    "New Zealand": "NZ",
    "Sweden": "SE",
    "Switzerland": "CH",
    "France": "FR",
    "Denmark": "DK",
    "Norway": "NO",
    "Finland": "FI",
    "Belgium": "BE",
    "Austria": "AT",
    "Italy": "IT",
    "Spain": "ES",
    "Japan": "JP",
    "South Korea": "KR",
    "Hong Kong": "HK",
}


@dataclass
class RawCandidate:
    """Minimal information needed before full author enrichment."""
    source: str                     # "s2" | "openalex"
    source_id: str                  # S2 authorId or OA author ID
    display_name: str
    institution: Optional[str]
    country: Optional[str]
    h_index: Optional[int]
    citation_count: Optional[int]
    works_count: Optional[int]
    area_tag: str                   # which interest area triggered this hit
    raw: dict = field(default_factory=dict)


def find_candidates(profile: StudentProfile) -> list[RawCandidate]:
    """
    Entry point.  Returns a deduplicated list of raw candidates from both
    data sources, one batch per research interest area.
    """
    seen: set[str] = set()  # dedup key: lowercased "name||institution"
    candidates: list[RawCandidate] = []

    for area in profile.research_interests:
        logger.info("Searching candidates for area: %s", area)

        # One combined S2 query per area (not per country) — country filtering
        # happens at verification time.  This halves the number of API calls.
        _s2_batch(area, None, None, seen, candidates)
        time.sleep(2.0)

        for country in profile.target_countries:
            iso2 = _COUNTRY_TO_ISO2.get(country)
            _oa_batch(area, iso2, seen, candidates)
            time.sleep(0.5)

    logger.info("Total raw candidates found: %d", len(candidates))
    return candidates


# ---------------------------------------------------------------------------
# Source-specific batch collectors
# ---------------------------------------------------------------------------

def _s2_batch(
    area: str,
    country: Optional[str],
    iso2: Optional[str],
    seen: set[str],
    out: list[RawCandidate],
) -> None:
    country_token = iso2 or country or ""
    query = f"{area} {country_token}".strip()
    try:
        papers = s2_search_papers(
            query=query,
            fields="authors,year,title,venue,externalIds",
            limit=cfg.CANDIDATES_PER_AREA,
        )
    except Exception as exc:
        logger.warning("S2 paper search failed for '%s': %s", query, exc)
        return

    for paper in papers:
        for author in paper.get("authors", []):
            author_id = author.get("authorId", "")
            name = author.get("name", "").strip()
            if not author_id or not name:
                continue

            dedup_key = _dedup_key(name, "")
            if dedup_key in seen:
                continue
            seen.add(dedup_key)

            out.append(
                RawCandidate(
                    source="s2",
                    source_id=author_id,
                    display_name=name,
                    institution=None,       # enriched later
                    country=country,        # assumed from query scope
                    h_index=None,
                    citation_count=None,
                    works_count=None,
                    area_tag=area,
                    raw=author,
                )
            )


def _oa_batch(
    area: str,
    iso2: Optional[str],
    seen: set[str],
    out: list[RawCandidate],
) -> None:
    try:
        authors = oa_search_authors(area, iso2, per_page=cfg.CANDIDATES_PER_AREA)
    except Exception as exc:
        logger.warning("OA author search failed for '%s': %s", area, exc)
        return

    for a in authors:
        oa_id = a.get("id", "")
        name = a.get("display_name", "").strip()
        if not oa_id or not name:
            continue

        inst = a.get("last_known_institution") or {}
        institution = inst.get("display_name", "")
        raw_country = inst.get("country_code", "")

        dedup_key = _dedup_key(name, institution)
        if dedup_key in seen:
            continue
        seen.add(dedup_key)

        out.append(
            RawCandidate(
                source="openalex",
                source_id=oa_id,
                display_name=name,
                institution=institution or None,
                country=raw_country or None,
                h_index=a.get("summary_stats", {}).get("h_index"),
                citation_count=a.get("cited_by_count"),
                works_count=a.get("works_count"),
                area_tag=area,
                raw=a,
            )
        )


def _dedup_key(name: str, institution: str) -> str:
    """Normalise name + institution into a stable dedup key."""
    def _clean(s: str) -> str:
        return re.sub(r"\s+", " ", s.lower().strip())

    return f"{_clean(name)}||{_clean(institution)}"
