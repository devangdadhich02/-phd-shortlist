"""
Low-level HTTP helpers for Semantic Scholar and OpenAlex.

Design decisions:
- Both APIs are accessed without authentication by default; optional S2 key
  removes rate limits.
- Tenacity handles transient 429/5xx failures with exponential back-off so the
  pipeline never crashes on a single bad response.
- All functions are synchronous – the pipeline is I/O-bound but not at a scale
  that justifies async complexity inside 72 hours.
"""

from __future__ import annotations

import logging
import time
from typing import Any, Optional

import httpx
from tenacity import (
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from .config import cfg

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# HTTP client (shared, reused across calls)
# ---------------------------------------------------------------------------

_s2_headers: dict[str, str] = {"Accept": "application/json"}
if cfg.S2_API_KEY:
    _s2_headers["x-api-key"] = cfg.S2_API_KEY

_s2_client = httpx.Client(
    base_url=cfg.S2_BASE,
    headers=_s2_headers,
    timeout=cfg.HTTP_TIMEOUT,
)

_oa_client = httpx.Client(
    base_url=cfg.OPENALEX_BASE,
    timeout=cfg.HTTP_TIMEOUT,
    params={"mailto": cfg.OPENALEX_EMAIL},
)


# ---------------------------------------------------------------------------
# Retry decorator factory
# ---------------------------------------------------------------------------

def _build_retry():
    return retry(
        retry=retry_if_exception_type((httpx.HTTPStatusError, httpx.TimeoutException)),
        stop=stop_after_attempt(cfg.HTTP_RETRIES),
        wait=wait_exponential(multiplier=1, min=2, max=30),
        reraise=True,
    )


# ---------------------------------------------------------------------------
# Semantic Scholar helpers
# ---------------------------------------------------------------------------

@_build_retry()
def s2_search_papers(query: str, fields: str, limit: int = 50) -> list[dict]:
    """Search for papers matching *query*; return the items list."""
    params = {"query": query, "fields": fields, "limit": limit}
    resp = _s2_client.get("/paper/search", params=params)
    _handle_rate_limit(resp)
    resp.raise_for_status()
    return resp.json().get("data", [])


@_build_retry()
def s2_author_detail(author_id: str) -> dict:
    """Fetch a single author record with papers, affiliations, h-index."""
    fields = (
        "authorId,name,homepage,hIndex,citationCount,"
        "paperCount,papers.year,papers.title,papers.venue,"
        "papers.externalIds,papers.abstract,papers.citationCount"
    )
    resp = _s2_client.get(f"/author/{author_id}", params={"fields": fields})
    _handle_rate_limit(resp)
    resp.raise_for_status()
    return resp.json()


@_build_retry()
def s2_author_search(name: str, limit: int = 5) -> list[dict]:
    """Fuzzy-search S2 by author name; returns candidate author records."""
    fields = "authorId,name,affiliations,hIndex,citationCount,paperCount,homepage"
    params = {"query": name, "fields": fields, "limit": limit}
    resp = _s2_client.get("/author/search", params=params)
    _handle_rate_limit(resp)
    resp.raise_for_status()
    return resp.json().get("data", [])


# ---------------------------------------------------------------------------
# OpenAlex helpers
# ---------------------------------------------------------------------------

@_build_retry()
def oa_search_works(query: str, country_code: Optional[str], per_page: int = 50) -> list[dict]:
    """
    Search OpenAlex works.  Optionally filter by author institution country.
    Returns the results list.
    """
    params: dict[str, Any] = {
        "search": query,
        "per-page": per_page,
        "sort": "cited_by_count:desc",
        "select": (
            "id,title,publication_year,doi,primary_location,"
            "authorships,concepts,abstract_inverted_index"
        ),
    }
    if country_code:
        params["filter"] = f"authorships.institutions.country_code:{country_code.upper()}"

    resp = _oa_client.get("/works", params=params)
    _handle_rate_limit(resp)
    resp.raise_for_status()
    return resp.json().get("results", [])


@_build_retry()
def oa_author_detail(oa_author_id: str) -> dict:
    """Retrieve a single OpenAlex author object."""
    resp = _oa_client.get(
        f"/authors/{oa_author_id}",
        params={
            "select": (
                "id,display_name,affiliations,x_concepts,works_count,"
                "cited_by_count,summary_stats,last_known_institution"
            )
        },
    )
    _handle_rate_limit(resp)
    resp.raise_for_status()
    return resp.json()


@_build_retry()
def oa_search_authors(
    query: str,
    country_code: Optional[str],
    per_page: int = 25,
) -> list[dict]:
    """
    Search OpenAlex for researchers matching a keyword, optionally filtered
    by country.  Because the /authors endpoint does not support combining a
    free-text search with a country filter in a single request, we go through
    /works (which does support both) and extract unique authors from the
    returned authorships.  Authors are then deduplicated and returned in the
    same schema shape expected by candidate_finder.
    """
    works_params: dict[str, Any] = {
        "search": query,
        "per-page": per_page,
        "sort": "cited_by_count:desc",
        "select": "id,authorships",
    }
    if country_code:
        works_params["filter"] = (
            f"authorships.institutions.country_code:{country_code.upper()}"
        )

    resp = _oa_client.get("/works", params=works_params)
    _handle_rate_limit(resp)
    resp.raise_for_status()
    works = resp.json().get("results", [])

    # Collect unique author stubs; we only get id + display_name here.
    # Caller (candidate_finder) has enough to build a RawCandidate.
    seen_ids: set[str] = set()
    authors: list[dict] = []
    for work in works:
        for authorship in work.get("authorships", []):
            author = authorship.get("author") or {}
            aid = author.get("id", "")
            if not aid or aid in seen_ids:
                continue
            seen_ids.add(aid)
            # Carry institution from the authorship record
            institutions = authorship.get("institutions") or []
            inst = institutions[0] if institutions else {}
            authors.append({
                "id": aid,
                "display_name": author.get("display_name", ""),
                "works_count": None,
                "cited_by_count": None,
                "summary_stats": {},
                "last_known_institution": {
                    "display_name": inst.get("display_name", ""),
                    "country_code": inst.get("country_code", ""),
                },
                "x_concepts": [],
            })
    return authors


# ---------------------------------------------------------------------------
# Private helpers
# ---------------------------------------------------------------------------

def _handle_rate_limit(resp: httpx.Response) -> None:
    """
    If 429 is received, sleep for the indicated duration.
    We do NOT raise here — the caller will raise_for_status() after us,
    which means tenacity will see a 429 HTTPStatusError and retry with
    exponential back-off.  We just add the explicit sleep on top so we
    don't hammer the server immediately.
    """
    if resp.status_code == 429:
        retry_after = int(resp.headers.get("Retry-After", "10"))
        logger.warning("Rate limited – sleeping %ds before retry", retry_after)
        time.sleep(retry_after)
