"""
feedback_loop.py
----------------
Bonus section (§10) – ingests an outcomes CSV and adjusts supervisor scoring
for future shortlists.

Design
------
We model the outcome stream as a simple Bayesian prior update:

  For each (supervisor_id, institution, area) triple we maintain:
    - positive_outcomes: count of ADMIT + INTERVIEW + POSITIVE_REPLY
    - negative_outcomes: count of REJECT + BOUNCE + WRONG_PERSON + NOT_RECRUITING
    - neutral_outcomes : count of NO_REPLY + OUT_OF_OFFICE

  A supervisor's "reputation score" in a given area is:
    P(positive | supervisor, area) = (pos + alpha) / (pos + neg + alpha + beta)

  We use Beta(alpha=1, beta=1) as a weak uninformative prior (uniform over [0,1])
  so that a supervisor with 0 outcomes starts at 0.5.

  At scoring time (ranker.py) the reputation score scales the final rank score by
  a factor of  (0.7 + 0.3 * reputation_score),  i.e. a supervisor with a track
  record of rejections is penalised but not dropped entirely.

Persistence
-----------
Reputation data is persisted in a JSON file (feedback_store.json) next to the
project root.  This makes the system stateful across runs without requiring a
database dependency.

Why not a full ML model?
  - With <1000 outcome events the data is too sparse for gradient-based methods.
  - Beta-Binomial conjugate updates are interpretable and correct by construction.
  - We can always swap in a richer model when data volume justifies it.

CSV format expected (from the spec):
  student_id, supervisor_id, institution, area, sent_at, outcome
"""

from __future__ import annotations

import csv
import json
import logging
import math
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

POSITIVE = {"ADMIT", "INTERVIEW", "POSITIVE_REPLY"}
NEGATIVE = {"REJECT", "BOUNCE", "WRONG_PERSON", "NOT_RECRUITING"}
NEUTRAL  = {"NO_REPLY", "OUT_OF_OFFICE"}

STORE_PATH = Path(__file__).parent.parent / "feedback_store.json"


# ---------------------------------------------------------------------------
# Persistence helpers
# ---------------------------------------------------------------------------

def _load_store() -> dict:
    if STORE_PATH.exists():
        with open(STORE_PATH) as f:
            return json.load(f)
    return {}


def _save_store(store: dict) -> None:
    with open(STORE_PATH, "w") as f:
        json.dump(store, f, indent=2)


# ---------------------------------------------------------------------------
# Ingestion
# ---------------------------------------------------------------------------

def ingest_outcomes(csv_path: str) -> None:
    """
    Read an outcomes CSV and update the feedback store.
    Idempotent: safe to call multiple times with the same file (dedup by
    (student_id, supervisor_id, sent_at)).
    """
    store = _load_store()
    seen: set[str] = set(store.get("_seen_events", []))

    new_events = 0
    with open(csv_path, newline="") as f:
        reader = csv.DictReader(f, skipinitialspace=True)
        for row in reader:
            event_key = f"{row['student_id']}|{row['supervisor_id']}|{row['sent_at'].strip()}"
            if event_key in seen:
                continue
            seen.add(event_key)

            sup_id = row["supervisor_id"].strip()
            area   = row["area"].strip().lower()
            outcome = row["outcome"].strip().upper()

            key = f"{sup_id}::{area}"
            if key not in store:
                store[key] = {"pos": 0, "neg": 0, "neu": 0}

            if outcome in POSITIVE:
                store[key]["pos"] += 1
            elif outcome in NEGATIVE:
                store[key]["neg"] += 1
            elif outcome in NEUTRAL:
                store[key]["neu"] += 1

            new_events += 1

    store["_seen_events"] = list(seen)
    _save_store(store)
    logger.info("Ingested %d new outcome events; store now has %d entries", new_events, len(store) - 1)


# ---------------------------------------------------------------------------
# Scoring
# ---------------------------------------------------------------------------

def get_reputation_score(supervisor_id: str, area: str, store: Optional[dict] = None) -> float:
    """
    Returns the Beta posterior mean for P(positive outcome | supervisor, area).
    Defaults to 0.5 (uninformative prior) when no data exists.
    """
    if store is None:
        store = _load_store()

    key = f"{supervisor_id}::{area.lower()}"
    if key not in store:
        return 0.5

    d = store[key]
    pos, neg = d["pos"] + 1, d["neg"] + 1   # Beta(alpha=1, beta=1) prior
    return pos / (pos + neg)


def reputation_scale_factor(supervisor_id: str, area: str) -> float:
    """
    Returns a multiplier in [0.7, 1.0] to scale a supervisor's rank score.
    WRONG_PERSON / BOUNCE outcomes are the worst signal; we down-weight
    proportionally.
    """
    rep = get_reputation_score(supervisor_id, area)
    # Scale: reputation 0.5 (no data) → 0.85, reputation 1.0 → 1.0, 0.0 → 0.7
    return 0.7 + 0.3 * rep


# ---------------------------------------------------------------------------
# Analytics helper (for reporting / README)
# ---------------------------------------------------------------------------

def outcome_summary() -> dict:
    """Return a summary of the current feedback store."""
    store = _load_store()
    total_supervisors = sum(1 for k in store if not k.startswith("_") and "::" in k)
    total_pos = sum(v["pos"] for k, v in store.items() if "::" in k)
    total_neg = sum(v["neg"] for k, v in store.items() if "::" in k)
    total_neu = sum(v["neu"] for k, v in store.items() if "::" in k)

    return {
        "tracked_supervisor_area_pairs": total_supervisors,
        "positive_outcomes": total_pos,
        "negative_outcomes": total_neg,
        "neutral_outcomes": total_neu,
        "overall_positive_rate": (
            total_pos / (total_pos + total_neg) if (total_pos + total_neg) > 0 else None
        ),
    }
