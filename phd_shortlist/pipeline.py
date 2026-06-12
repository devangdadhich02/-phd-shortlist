"""
pipeline.py
-----------
Orchestrates the full end-to-end shortlist generation:

  1. Load student profile
  2. Discover raw candidates (S2 + OpenAlex)
  3. Enrich + verify each candidate (career stage, country, minimum papers)
  4. Domain filter (LLM batch scoring for §6.3 leakage)
  5. Generate why_match blurbs (LLM)
  6. Rank + enforce area coverage
  7. Serialise to JSON

The pipeline is designed to be importable as a library OR called directly via
the CLI (main.py).  It emits progress to stdout via `rich` so that a human
watching can see which phase is running.
"""

from __future__ import annotations

import datetime
import json
import logging
import time
from pathlib import Path

from rich.console import Console
from rich.progress import Progress, SpinnerColumn, TextColumn, TimeElapsedColumn

from .candidate_finder import find_candidates
from .config import cfg
from .domain_filter import batch_domain_filter
from .models import Shortlist, StudentProfile
from .ranker import build_shortlist
from .verifier import enrich_and_verify
from .why_match import generate_why_match_batch

logger = logging.getLogger(__name__)
console = Console()


def run_pipeline(profile: StudentProfile, output_dir: Path) -> Path:
    """
    Run the full pipeline and write the output JSON.

    Parameters
    ----------
    profile     : validated StudentProfile
    output_dir  : directory to write <student_id>.json into

    Returns
    -------
    Path to the written JSON file.
    """
    output_dir.mkdir(parents=True, exist_ok=True)
    start_time = time.time()

    # ------------------------------------------------------------------
    # Phase 1 – Candidate discovery
    # ------------------------------------------------------------------
    console.rule("[bold blue]Phase 1 – Candidate Discovery")
    candidates_raw = find_candidates(profile)
    console.print(f"[green]Found {len(candidates_raw)} raw candidates across {len(profile.research_interests)} areas")

    # ------------------------------------------------------------------
    # Phase 2 – Enrichment + verification
    # ------------------------------------------------------------------
    console.rule("[bold blue]Phase 2 – Enrichment & Verification")
    enriched = []
    dropped = 0

    # Cap enrichment to avoid excessive API calls on the unauthenticated S2 tier.
    # S2 author_detail costs one API call per candidate; cap to top 60 unique
    # S2 authors (first-seen = highest paper relevance rank).  OA candidates
    # are cheaper because we don't call S2 for them.
    s2_cands = [c for c in candidates_raw if c.source == "s2"]
    oa_cands = [c for c in candidates_raw if c.source == "openalex"]

    seen_s2_ids: set[str] = set()
    capped_s2: list = []
    for c in s2_cands:
        if c.source_id not in seen_s2_ids:
            seen_s2_ids.add(c.source_id)
            capped_s2.append(c)
        if len(capped_s2) >= 60:
            break

    enrich_queue = capped_s2 + oa_cands
    console.print(f"Enrichment queue: {len(capped_s2)} S2 authors + {len(oa_cands)} OA authors")

    with Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        TimeElapsedColumn(),
        console=console,
    ) as progress:
        task = progress.add_task("Verifying candidates...", total=len(enrich_queue))
        for raw in enrich_queue:
            result = enrich_and_verify(raw, profile)
            if result is not None:
                enriched.append(result)
            else:
                dropped += 1
            progress.advance(task)
            # S2 unauthenticated: ~1 req/s sustained; give it breathing room
            if raw.source == "s2":
                time.sleep(1.2)

    console.print(
        f"[green]{len(enriched)} passed verification "
        f"[red]({dropped} dropped)"
    )

    # ------------------------------------------------------------------
    # Phase 3 – Domain filter (LLM)
    # ------------------------------------------------------------------
    console.rule("[bold blue]Phase 3 – Domain Filter (LLM)")
    if cfg.OPENAI_API_KEY:
        enriched = batch_domain_filter(enriched, profile.research_interests)
        console.print(f"[green]{len(enriched)} candidates after domain filter")
    else:
        console.print("[yellow]OPENAI_API_KEY not set – skipping LLM domain filter")

    # ------------------------------------------------------------------
    # Phase 4 – why_match generation (LLM)
    # ------------------------------------------------------------------
    console.rule("[bold blue]Phase 4 – Personalised why_match Generation")
    if cfg.OPENAI_API_KEY:
        why_match_map = generate_why_match_batch(enriched, profile)
        console.print(f"[green]Generated {len(why_match_map)} why_match blurbs")
    else:
        console.print("[yellow]OPENAI_API_KEY not set – using template fallback")
        why_match_map = {}

    # ------------------------------------------------------------------
    # Phase 5 – Rank + build final shortlist
    # ------------------------------------------------------------------
    console.rule("[bold blue]Phase 5 – Ranking & Shortlist Assembly")
    recommendations = build_shortlist(enriched, profile, why_match_map)

    elapsed = time.time() - start_time
    console.print(
        f"[bold green]Pipeline complete: {len(recommendations)} recommendations "
        f"in {elapsed:.1f}s ({elapsed/60:.1f} min)"
    )

    # ------------------------------------------------------------------
    # Phase 6 – Serialise
    # ------------------------------------------------------------------
    shortlist = Shortlist(
        student_id=profile.student_id,
        generated_at=datetime.datetime.utcnow().isoformat() + "Z",
        query_areas=profile.research_interests,
        target_countries=profile.target_countries,
        total_candidates_considered=len(candidates_raw),
        recommendations=recommendations,
    )

    out_path = output_dir / f"{profile.student_id}.json"
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(shortlist.model_dump(mode="json"), f, indent=2, ensure_ascii=False)

    console.print(f"[bold]Output written → {out_path}")
    return out_path
