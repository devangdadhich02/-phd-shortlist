# PhD Shortlist Builder

Generates a ranked list of PhD supervisors and programs tailored to a student's research profile. Each recommendation includes verifiable paper/grant evidence and a personalised outreach blurb.

---

## Quick Start

```bash
# 1. Clone and install
pip install -r requirements.txt

# 2. Set your API key
cp .env.example .env
# edit .env and set OPENAI_API_KEY=sk-...

# 3. Run the pipeline on the provided sample student
python main.py run --profile student_profiles/sample_student.json
```

Output lands in `sample_output/STU_20240101.json`.

---

## Architecture

```
Student Profile (JSON)
        │
        ▼
┌─────────────────────────────────────────────────┐
│  candidate_finder.py                            │
│  Semantic Scholar paper search + OpenAlex       │
│  author search — one batch per research area    │
└────────────────────┬────────────────────────────┘
                     │  raw candidates
                     ▼
┌─────────────────────────────────────────────────┐
│  verifier.py                                    │
│  Chain of checks:                               │
│  - minimum paper count (≥3)                     │
│  - career-stage heuristic (h-index + first pub) │
│  - recent activity (last pub year)              │
│  - personal fellowship title detector           │
│  - country hard-constraint enforcement          │
└────────────────────┬────────────────────────────┘
                     │  verified candidates
                     ▼
┌─────────────────────────────────────────────────┐
│  domain_filter.py                               │
│  Two-stage:                                     │
│  1. Fast token-overlap pre-filter               │
│  2. LLM batch scoring (gpt-4o-mini)             │
│     threshold: 0.45                             │
└────────────────────┬────────────────────────────┘
                     │  domain-relevant candidates
                     ▼
┌─────────────────────────────────────────────────┐
│  why_match.py                                   │
│  LLM generates 3-sentence personalised blurb   │
│  per supervisor, batched 5 at a time            │
└────────────────────┬────────────────────────────┘
                     │  (research_focus, why_match)
                     ▼
┌─────────────────────────────────────────────────┐
│  ranker.py                                      │
│  Weighted score: h-index + recency + citations  │
│  Coverage guarantee: ≥6 picks per area          │
│  Tier assignment: reach / target / safety       │
└────────────────────┬────────────────────────────┘
                     │
                     ▼
          sample_output/<student_id>.json
```

---

## Data Sources

| Source | What we use it for | Auth required |
|--------|--------------------|---------------|
| [Semantic Scholar Graph API](https://api.semanticscholar.org/graph/v1) | Paper search by keyword, author detail (h-index, affiliations, paper list) | No (optional key removes rate limit) |
| [OpenAlex](https://openalex.org/) | Author search by name + country filter | No (polite pool via email param) |

Both APIs are free and require no paid subscription.  A Semantic Scholar API key (free to request) raises the rate limit from ~1 req/s to ~10 req/s and is recommended for faster runs.

---

## Input Schema

See `schema.md` for full field documentation.  At a minimum a profile needs:

```json
{
  "student_id": "string",
  "name": "string",
  "research_interests": ["area 1", "area 2"],
  "target_countries": ["Canada", "United Kingdom"],
  "target_intake": "Fall 2025"
}
```

A complete example is in `student_profiles/sample_student.json`.

---

## Output Schema

See `schema.md` for the full documented schema.  Each recommendation contains:

- `supervisor_id`, `name`, `institution`, `country`
- `research_focus` — one-sentence PI summary
- `evidence` — list of papers with DOI links
- `why_match` — personalised 3-sentence blurb
- `tier` — `reach` / `target` / `safety`
- `h_index`, `citation_count`
- `verification_flags` — any quality warnings raised

---

## CLI Reference

```
python main.py run --profile <path>          # generate shortlist
python main.py ingest-outcomes --csv <path>  # load feedback CSV
python main.py feedback-summary              # print reputation store stats
python main.py --help                        # full help
```

---

## Configuration

All tuning knobs are in `phd_shortlist/config.py` and can be overridden via `.env`:

| Variable | Default | Effect |
|----------|---------|--------|
| `OPENAI_API_KEY` | (required for LLM features) | Enables domain filter + why_match |
| `OPENAI_MODEL` | `gpt-4o-mini` | Which model to use for LLM calls |
| `SEMANTIC_SCHOLAR_API_KEY` | (optional) | Removes S2 rate limit |
| `CANDIDATES_PER_AREA` | `30` | Raw candidates fetched per area×country pair |
| `MIN_PAPERS_FOR_PI` | `3` | Career-stage gate |
| `RECENT_PAPER_WINDOW` | `5` | Years looked back for recency check |

---

## Feedback Loop (Bonus §10)

When email outcomes come back, ingest them:

```bash
python main.py ingest-outcomes --csv outcomes/sample_outcomes.csv
```

The system maintains a Beta-Binomial reputation score per `(supervisor_id, area)` pair in `feedback_store.json`.  On the next pipeline run the ranker reads this store and down-weights supervisors with a history of `WRONG_PERSON` or `BOUNCE` outcomes while boosting those with `ADMIT` / `INTERVIEW` responses.

See `DECISIONS.md §10` for the full design rationale.

---

## Known Limitations

1. **Email harvesting** — contact emails are not reliably available via either API.  The field is populated when a homepage URL is found; scraping the actual address is out of scope for this exercise and would require institutional directory access.
2. **Open position detection** — we do not scrape lab pages for "PhD positions available" text; `is_accepting_students` is always `null` in the current implementation.
3. **Grant data** — neither S2 nor OpenAlex provides structured grant data in their free tiers.  The NIH Reporter / UKRI Gateway APIs could be added as additional evidence sources.
4. **Non-English institutions** — author affiliation names from non-English-speaking countries are sometimes returned in local scripts; country matching falls back to institution name token search which may miss some.
5. **§6.4 eligibility filter** — citizenship restrictions buried in PhD ad free text are not extracted in this version because we don't scrape individual ad pages.  The architecture is designed to accept a future `eligibility_checker` module.

---

## Latency

On a standard laptop with the default settings and an OpenAlex + S2 connection:

| Phase | Typical time |
|-------|-------------|
| Candidate discovery (5 areas × 3 countries) | 45–90 s |
| Enrichment + verification | 60–120 s |
| LLM domain filter (gpt-4o-mini) | 15–30 s |
| LLM why_match generation | 20–40 s |
| Ranking + serialisation | < 1 s |
| **Total** | **2–5 min** |

Well within the 15-minute target.

---

## Project Structure

```
.
├── main.py                         # CLI entry point
├── requirements.txt
├── .env.example
├── README.md
├── DECISIONS.md
├── schema.md
├── phd_shortlist/
│   ├── __init__.py
│   ├── config.py
│   ├── models.py                   # Pydantic input/output schemas
│   ├── fetchers.py                 # S2 + OpenAlex HTTP helpers
│   ├── candidate_finder.py         # Phase 1 – discovery
│   ├── verifier.py                 # Phase 2 – enrichment + checks
│   ├── domain_filter.py            # Phase 3 – LLM domain scoring
│   ├── why_match.py                # Phase 4 – LLM blurb generation
│   ├── ranker.py                   # Phase 5 – ranking + coverage
│   ├── pipeline.py                 # Orchestrator
│   └── feedback_loop.py            # Bonus §10 – outcome ingestion
├── student_profiles/
│   └── sample_student.json
├── sample_output/
│   └── STU_20240101.json           # generated after first run
└── outcomes/
    └── sample_outcomes.csv
```
