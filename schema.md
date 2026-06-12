# Output JSON Schema

This document describes every field in `sample_output/<student_id>.json`.

---

## Top-level object

```json
{
  "student_id": "STU_20240101",
  "generated_at": "2024-11-15T10:30:00Z",
  "pipeline_version": "1.0.0",
  "query_areas": ["uncertainty quantification in machine learning", "..."],
  "target_countries": ["United Kingdom", "Canada", "Australia"],
  "total_candidates_considered": 342,
  "recommendations": [ ... ]
}
```

| Field | Type | Description |
|-------|------|-------------|
| `student_id` | string | Matches the `student_id` from the input profile |
| `generated_at` | string (ISO-8601) | UTC timestamp of generation |
| `pipeline_version` | string | Semantic version of the pipeline code |
| `query_areas` | string[] | The student's `research_interests` used as search queries |
| `target_countries` | string[] | The hard-constraint country list from the profile |
| `total_candidates_considered` | integer | Number of raw candidates retrieved before verification |
| `recommendations` | object[] | Ordered list of supervisor recommendations (best first) |

---

## Recommendation object

Each element of `recommendations` has the following structure:

```json
{
  "supervisor_id": "A5031856973",
  "name": "Mihaela van der Schaar",
  "institution": "University of Cambridge",
  "country": "United Kingdom",
  "department": "Department of Applied Mathematics and Theoretical Physics",
  "contact_email": null,
  "homepage": "https://www.vanderschaar-lab.com/",
  "research_focus": "Machine learning for healthcare with emphasis on temporal modelling and causal inference.",
  "evidence": [
    {
      "title": "AutoPrognosis 2.0: Democratizing Diagnostic and Prognostic Modeling in Healthcare with Automated Machine Learning",
      "url": "https://doi.org/10.1371/journal.pdig.0000276",
      "year": 2023,
      "venue": "PLOS Digital Health",
      "evidence_type": "paper"
    }
  ],
  "why_match": "Professor van der Schaar's AutoPrognosis 2.0 framework directly addresses automated pipeline construction for clinical prediction tasks, which aligns with the student's EMNLP paper on calibrated uncertainty in clinical NLP. Priya's hands-on experience with conformal prediction on MIMIC-III provides a concrete methodological complement to the lab's Bayesian AutoML stack. Joining this group would allow Priya to extend conformal coverage guarantees to the lab's survival analysis models — a gap currently noted in their open problems page.",
  "tier": "reach",
  "research_area_tag": "safe and reliable AI for healthcare",
  "h_index": 61,
  "citation_count": 28400,
  "linked_phd_programs": [],
  "open_positions_url": null,
  "is_accepting_students": null,
  "verification_flags": []
}
```

### Recommendation fields

| Field | Type | Nullable | Description |
|-------|------|----------|-------------|
| `supervisor_id` | string | no | Semantic Scholar author ID where available; OpenAlex ID otherwise |
| `name` | string | no | Full display name of the PI |
| `institution` | string | no | Full institutional name |
| `country` | string | no | Country of the institution (normalised) |
| `department` | string | yes | Department or school name if available |
| `contact_email` | string | yes | Email address if found on homepage; `null` if not obtainable |
| `homepage` | string (URL) | yes | Lab or personal homepage URL |
| `research_focus` | string | no | One-sentence summary of the PI's primary research direction |
| `evidence` | Evidence[] | no | At least one verifiable paper or grant (see Evidence object below) |
| `why_match` | string | no | 3-sentence personalised blurb connecting PI's work to the student's profile |
| `tier` | enum | no | `"reach"` / `"target"` / `"safety"` — see tier criteria below |
| `research_area_tag` | string | no | Which of the student's `research_interests` this recommendation covers |
| `h_index` | integer | yes | Hirsch index from Semantic Scholar; `null` if unknown |
| `citation_count` | integer | yes | Total citations from Semantic Scholar; `null` if unknown |
| `linked_phd_programs` | string[] | no | Names of PhD programs the PI is associated with (empty if unknown) |
| `open_positions_url` | string (URL) | yes | Direct link to open PhD position if found; `null` otherwise |
| `is_accepting_students` | boolean | yes | `true`/`false` if known from scraping; `null` if unknown |
| `verification_flags` | string[] | no | Any quality warnings (empty list = clean) — see flag catalogue below |

---

## Evidence object

```json
{
  "title": "string — full paper or grant title",
  "url": "string — DOI URL or direct link",
  "year": 2023,
  "venue": "NeurIPS",
  "evidence_type": "paper"
}
```

| Field | Type | Nullable | Description |
|-------|------|----------|-------------|
| `title` | string | no | Full title of the paper or grant |
| `url` | string | no | Resolvable URL (DOI preferred; falls back to S2 paper URL) |
| `year` | integer | yes | Publication year |
| `venue` | string | yes | Conference, journal, or funding body name |
| `evidence_type` | string | no | `"paper"` or `"grant"` |

---

## Tier criteria

| Tier | Condition |
|------|-----------|
| `reach` | h-index ≥ 30 |
| `target` | h-index 12–29 |
| `safety` | h-index < 12 |

Note: tier is an approximate guide based on academic standing.  A "safety" PI at a strong institution may be harder to get into than a "reach" PI at a less competitive one.

---

## Verification flag catalogue

| Flag pattern | Meaning | Action for student |
|---|---|---|
| `"Only N papers – likely not a PI"` | Paper count below threshold | Review manually |
| `"First pub YYYY – career stage uncertain"` | May be a junior postdoc | Confirm on institution webpage |
| `"Last paper was YYYY – may not be actively supervising"` | No recent publications | Check if retired or on leave |
| `"Paper titles match personal-fellowship patterns"` | Could be an awardee, not PI | Verify PI status |
| `"Country inferred from institution name; verify manually"` | Country field incomplete | Check institution country |
| `"Domain filter rejected (score=X.XX): <reason>"` | Borderline domain match | Read PI homepage before contacting |

---

## Input schema (StudentProfile)

```json
{
  "student_id": "string",
  "name": "string",
  "education": [
    {
      "degree": "M.Sc",
      "field": "Artificial Intelligence",
      "institution": "University of Edinburgh",
      "country": "United Kingdom",
      "year_start": 2021,
      "year_end": 2022,
      "grade": "Distinction",
      "thesis_title": "string or null",
      "thesis_abstract": "string or null"
    }
  ],
  "skills": ["Python", "PyTorch"],
  "projects": ["short description 1"],
  "publications": [
    {
      "title": "string",
      "venue": "string or null",
      "year": 2023,
      "url": "string or null",
      "abstract": "string or null"
    }
  ],
  "research_interests": ["area 1", "area 2"],
  "target_countries": ["United Kingdom", "Canada"],
  "target_intake": "Fall 2025",
  "intro_call_summary": "string or null",
  "raw_resume_text": "string or null"
}
```

All fields marked `or null` are optional.  Required fields: `student_id`, `name`, `research_interests` (1–5 items), `target_countries` (≥1 item), `target_intake`.
