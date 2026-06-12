"""
Central configuration loaded from environment variables / .env file.
"""

from __future__ import annotations

import os

from dotenv import load_dotenv

load_dotenv()


class Config:
    OPENAI_API_KEY: str = os.environ.get("OPENAI_API_KEY", "")
    OPENAI_MODEL: str = os.environ.get("OPENAI_MODEL", "gpt-4o-mini")

    # Semantic Scholar – free tier: 1 req/s; with key: ~10 req/s
    S2_API_KEY: str = os.environ.get("SEMANTIC_SCHOLAR_API_KEY", "")
    S2_BASE: str = "https://api.semanticscholar.org/graph/v1"

    # OpenAlex – free, no key needed; polite pool if email provided
    OPENALEX_BASE: str = "https://api.openalex.org"
    OPENALEX_EMAIL: str = os.environ.get("OPENALEX_EMAIL", "agent@phd-shortlist.local")

    # Pipeline tuning
    CANDIDATES_PER_AREA: int = 30       # how many author candidates to fetch per area
    MIN_RECOMMENDATIONS: int = 50
    MAX_RECOMMENDATIONS: int = 200
    MIN_PAPERS_FOR_PI: int = 3          # require at least N papers to treat as PI
    MIN_PI_YEAR: int = 2010             # ignore authors whose first paper is too old
    RECENT_PAPER_WINDOW: int = 5        # years within which a PI must have published

    # Domain verification via LLM – how many candidates to verify in a single batch
    DOMAIN_VERIFY_BATCH: int = 10

    # Tier thresholds (h-index based, rough heuristic)
    REACH_H_INDEX: int = 30
    TARGET_H_INDEX: int = 12
    # h-index < TARGET_H_INDEX => safety

    # HTTP timeouts
    HTTP_TIMEOUT: int = 30
    HTTP_RETRIES: int = 4

    # Country name normalisation map (common aliases)
    COUNTRY_ALIASES: dict[str, str] = {
        "usa": "United States",
        "us": "United States",
        "u.s.": "United States",
        "u.s.a.": "United States",
        "uk": "United Kingdom",
        "u.k.": "United Kingdom",
        "britain": "United Kingdom",
        "great britain": "United Kingdom",
        "england": "United Kingdom",
        "australia": "Australia",
        "aus": "Australia",
        "canada": "Canada",
        "ca": "Canada",
        "germany": "Germany",
        "de": "Germany",
        "netherlands": "Netherlands",
        "the netherlands": "Netherlands",
        "holland": "Netherlands",
        "singapore": "Singapore",
        "sg": "Singapore",
        "new zealand": "New Zealand",
        "nz": "New Zealand",
        "sweden": "Sweden",
        "switzerland": "Switzerland",
        "ch": "Switzerland",
        "france": "France",
        "fr": "France",
    }

    @classmethod
    def normalise_country(cls, raw: str) -> str:
        return cls.COUNTRY_ALIASES.get(raw.strip().lower(), raw.strip().title())


cfg = Config()
