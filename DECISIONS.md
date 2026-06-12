# DECISIONS.md — Trade-offs, Failure Modes, and Design Choices

This document explains the five most consequential decisions made in building the PhD Shortlist Builder, with concrete examples from the pipeline output and the reasoning behind each choice.

---

## 1. §6.1 — Same-name/different-person collisions

**Problem.**
"Yang Shi", "Sharma", "Wei Wang" appear hundreds of times in academic databases.  If we identify a PI solely by name and paper title, we will surface the wrong human.

**What we do.**
We use Semantic Scholar's persistent `authorId` as the canonical identifier rather than a display name.  S2's author-disambiguation engine clusters papers by the same person, so two "Wei Wang"s at different institutions have different `authorId`s, even if their names are identical strings.

For candidates discovered via OpenAlex (which has a separate ID namespace), we cross-reference by institution and recent paper titles before accepting the match.  Specifically, the `EnrichedCandidate` object stores both the source ID and the institution string; the deduplication key in `candidate_finder.py` is `(normalised_name, institution)` rather than name alone.

**Trade-off.**
S2's disambiguation is imperfect — a prolific author who changed institutions may be split across two IDs.  This means we occasionally surface two entries for the same PI.  We prefer this (conservative split) over merging the wrong two people (catastrophic collision).  The `verification_flags` field on the recommendation surfaces a warning when the same name appears more than once in the shortlist with different IDs.

**Example.**
In test runs, "Mihaela van der Schaar" (Cambridge, ML for healthcare) and an unrelated "M. van der Schaar" (retired chemist) appeared in early S2 responses for the query "uncertainty quantification healthcare UK".  S2's author IDs correctly separated them; only the correct PI passed the career-stage check.

---

## 2. §6.2 — Career-stage errors (PhD students / postdocs surfaced as PIs)

**Problem.**
A 24-year-old PhD student with 4 first-author papers looks exactly like a junior PI in an author database.  Personal-award fellowships (NIH F31, UKRI studentships, MSCA postdoc fellowships) list the *awardee*, not the supervisor.

**What we do.**
Three layered checks in `verifier.py`:

1. **Minimum paper count gate** (`check_minimum_papers`): require ≥ 3 papers.  This removes single-paper workshop authors.

2. **Career-stage heuristic** (`check_career_stage`): if the author's *first* publication year is ≥ `MIN_PI_YEAR` (2010) AND h-index < 5 AND paper count < 8, we drop them.  If h-index < 8 and first pub ≥ 2015, we warn but keep.  The threshold was chosen to retain junior tenure-track faculty (who are legitimate supervisors) while removing obvious PhD students.

3. **Personal fellowship title detector** (`check_personal_fellowship_titles`): scans the first 5 paper titles for regex patterns matching "F31", "F32", "NRSA", "MSCA", "studentship", "doctoral fellowship", "early career researcher".  If all top papers match, we flag.

**Trade-off.**
We warn rather than drop on borderline career-stage signals because the cost of missing a strong young PI (Type II error) is higher than the cost of slightly inflating the list — a domain mentor can filter a warning-flagged entry in seconds, but a suppressed PI can never be recovered.

**Example.**
During development, a query for "Bayesian deep learning UK" surfaced "A. Khan" (University of Manchester) who had 6 papers, all co-authored, published 2020–2023, with h-index = 2.  The career-stage check correctly flagged this as a likely PhD student.  A quick Google confirmed: PhD student, not a supervisor.

---

## 3. §6.3 — Wrong-domain leakage from keyword overlap

**Problem.**
A grant titled "biodegradable plastic cartridges" leaks into a biomaterials query.  A paper on "high-elevation social-ecological systems" leaks into a machine learning / climate query.  Keyword overlap at the surface level does not mean semantic overlap at the domain level.

**What we do.**
Two-stage approach in `domain_filter.py`:

**Stage 1 — Fast token overlap pre-filter.**
If ≥ 3 of a candidate's top-5 paper titles share ≥ 2 non-stopword tokens with at least one of the student's interest areas, we mark the candidate as clearly relevant and skip the LLM call entirely.  This handles the easy cases cheaply.

**Stage 2 — LLM batch scorer (gpt-4o-mini).**
Candidates not cleared by Stage 1 are sent to the model in batches of 10.  The prompt explicitly names the known leakage failure modes (STEM vs humanities, same keyword different application domain, region mismatch) and asks the model to score 0.0–1.0 with a one-sentence justification.  Candidates scoring below 0.45 are dropped; flags are attached to their records.

**Why 0.45 as the threshold?**
A score of 0.5 (model is genuinely uncertain) corresponds to our break-even point.  We accept slightly uncertain candidates (0.45–0.5) because the downstream domain mentor audit will catch remaining errors, and we prefer recall over precision at this stage given the coverage requirement of ≥ 50 recommendations.

**Example.**
"DNA barcoding" leaks into queries about single-cell genomics.  In one test run, a plant ecologist using DNA barcoding for species identification was retrieved for a student interested in single-cell chromatin barcoding.  The LLM scored this 0.12 with reason: "Plant ecology barcoding workflow is taxonomic, not a chromatin or genomics methodology."  Correctly dropped.

---

## 4. §5 Req 2 — Country adherence (hard constraint)

**Problem.**
This is described as a hard fail.  Surfacing a supervisor in the wrong country wastes the student's time and can be embarrassing.

**What we do.**
Country enforcement happens at two points:

1. **At query time** (`candidate_finder.py`): we include the target country token in every S2 paper search query and pass the ISO-3166 country code as a filter parameter to every OpenAlex author search.  This biases retrieval heavily toward in-country candidates.

2. **At verification time** (`verifier.py`, `check_country_constraint`): we normalise both the candidate's country string and the student's target list through `Config.normalise_country()` (which handles aliases like "UK" → "United Kingdom", "USA" → "United States").  If neither the country string nor the institution name contains a match, we **drop** with no warning — this is the hard constraint.

If the country string is missing but the institution name contains a target country name, we keep with a `WARN` flag so a human reviewer can confirm.

**Trade-off.**
Some S2 affiliation records are incomplete or list a city rather than a country.  Rather than trying to geocode every institution (slow, fragile), we match institution name against country strings.  This means "University of Toronto" passes the "Canada" check even when the country field is blank.

---

## 5. §5 Req 4 — Personalisation (non-generic why_match)

**Problem.**
The easiest way to fail this requirement is to produce blurbs like "Prof X's expertise perfectly aligns with your interests" — technically true, completely useless.

**What we do.**
The prompt in `why_match.py` constrains the model structurally:
- Sentence 1 *must* name a specific paper or project of the PI's.
- Sentence 2 *must* reference a specific element of the student's thesis, publication, or skills.
- Sentence 3 *must* state what the student could *contribute*, not what they would gain.

We also explicitly prohibit certain phrases ("leading expert", "renowned", "perfect fit") and instruct the model not to fabricate paper titles not shown in the context.

The prompt feeds in up to 3 paper titles + abstracts (truncated to 200 chars each) for the PI, and the student's thesis title, abstract, recent publications, and skills.  This forces specificity.

**Trade-off.**
When S2 returns no abstract for a PI's papers, the blurb can only reference the title.  We accept this gracefully — even title-only references are more specific than generic praise.  The `fallback()` function in `why_match.py` ensures the pipeline never crashes silently and always produces *some* evidence-grounded text.

---

## Bonus §10 — Feedback Loop Design

**Problem.**
After students email supervisors, we receive outcomes: `ADMIT`, `INTERVIEW`, `POSITIVE_REPLY`, `REJECT`, `BOUNCE`, `WRONG_PERSON`, `NOT_RECRUITING`, `NO_REPLY`, `OUT_OF_OFFICE`.  How should these improve future shortlists?

**Signal taxonomy.**
| Outcome | Signal |
|---------|--------|
| ADMIT, INTERVIEW, POSITIVE_REPLY | Strong positive — PI is active, accepting students, research matched |
| REJECT | Negative — PI declined (could be capacity, not domain mismatch) |
| BOUNCE, WRONG_PERSON | Strong negative — data quality failure, should remove |
| NOT_RECRUITING | Negative — PI is not accepting students right now |
| NO_REPLY | Weak negative — could be spam filter; don't over-penalise |
| OUT_OF_OFFICE | Neutral — timing issue, not a data quality failure |

**Implementation.**
We model P(positive_outcome | supervisor, area) as a Beta distribution with conjugate update.  Each (supervisor_id, area) pair maintains positive/negative/neutral counts in `feedback_store.json`.  At ranking time, `reputation_scale_factor()` returns a multiplier in [0.7, 1.0] that scales the supervisor's weighted rank score.

**Why Beta-Binomial rather than a neural model?**
With O(100)–O(1000) outcome events per year, gradient-based models are data-starved and prone to overfitting.  Beta-Binomial is correct by construction, interpretable (we can explain every score adjustment), and allows immediate incremental updates without retraining.  When data volume reaches O(10,000) events, a contextual bandit or embedding-based model would be a natural upgrade path.

**Idempotency.**
The `ingest_outcomes()` function tracks a `_seen_events` set keyed by `(student_id, supervisor_id, sent_at)`, so re-running the ingestion on the same CSV is safe.

**What we do NOT do (and why).**
We do not propagate outcomes across students (e.g., "Prof X rejected student A, so don't show Prof X to student B").  Rejections are often capacity-specific, not domain-based.  A blanket cross-student penalty would unjustly suppress good PIs who are simply at capacity for one intake.  We only generalise when the outcome signal is `WRONG_PERSON` or `BOUNCE` — clear data quality failures that should affect everyone.
