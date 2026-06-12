"""
why_match.py
------------
Generates personalised why_match blurbs for each supervisor recommendation.

Requirement §5.4: the blurb must reference specific PI work that maps onto the
student's profile, NOT generic praise like "Prof X is an expert in your area."

We pass the model:
  - The student's profile summary (interests, background, publications)
  - The PI's name, institution, and top 3 paper titles + abstracts

The model is asked to write a 3-sentence paragraph that:
  1. Names a specific paper/project of the PI's
  2. Connects it to a specific aspect of the student's background or interest
  3. States what the student could contribute

We batch to save on API cost and latency: N candidates per completion call.
"""

from __future__ import annotations

import json
import logging
import re
from typing import Optional

import openai

from .config import cfg
from .models import StudentProfile
from .verifier import EnrichedCandidate

logger = logging.getLogger(__name__)

_client: Optional[openai.OpenAI] = None


def _get_client() -> openai.OpenAI:
    global _client
    if _client is None:
        _client = openai.OpenAI(api_key=cfg.OPENAI_API_KEY)
    return _client


def _student_summary(profile: StudentProfile) -> str:
    """Compact profile description fed to the prompt."""
    lines = []
    if profile.education:
        ed = profile.education[-1]  # most recent degree
        lines.append(f"Most recent degree: {ed.degree} in {ed.field} from {ed.institution}")
        if ed.thesis_title:
            lines.append(f"Thesis: {ed.thesis_title}")
    lines.append(f"Research interests: {', '.join(profile.research_interests)}")
    if profile.skills:
        lines.append(f"Key skills: {', '.join(profile.skills[:8])}")
    if profile.publications:
        pub_titles = [p.title for p in profile.publications[:3]]
        lines.append(f"Own publications: {'; '.join(pub_titles)}")
    if profile.intro_call_summary:
        lines.append(f"Student statement: {profile.intro_call_summary[:400]}")
    return "\n".join(lines)


def _pi_context(candidate: EnrichedCandidate) -> str:
    """One-paragraph PI description fed to the prompt."""
    papers = candidate.papers[:3]
    paper_lines = []
    for p in papers:
        title = p.get("title", "")
        abstract = (p.get("abstract") or "")[:200]
        year = p.get("year", "")
        venue = p.get("venue", "")
        paper_lines.append(
            f"  - \"{title}\" ({venue}, {year})"
            + (f": {abstract}..." if abstract else "")
        )
    papers_str = "\n".join(paper_lines) if paper_lines else "  (No recent paper data)"
    return (
        f"PI: {candidate.name}\n"
        f"Institution: {candidate.institution or 'unknown'}\n"
        f"Research area: {candidate.area_tag}\n"
        f"Notable papers:\n{papers_str}"
    )


def _build_batch_prompt(
    student_summary: str,
    batch: list[EnrichedCandidate],
) -> str:
    entries = []
    for i, c in enumerate(batch):
        entries.append(f"[{i}]\n{_pi_context(c)}")

    entries_str = "\n\n".join(entries)

    return (
        "You are a PhD application advisor writing personalised outreach notes.\n\n"
        "Student profile:\n"
        f"{student_summary}\n\n"
        "For each professor below, write a why_match blurb (exactly 3 sentences):\n"
        "  Sentence 1: Reference ONE specific paper or project of the PI's and why it matters.\n"
        "  Sentence 2: Link it to a specific part of this student's background, thesis, or skills.\n"
        "  Sentence 3: What unique contribution the student could make to this PI's lab.\n\n"
        "Rules:\n"
        "  - Do NOT use generic praise ('leading expert', 'renowned', 'perfect fit')\n"
        "  - Do NOT fabricate paper titles or results not shown above\n"
        "  - Keep each blurb to 60-100 words\n"
        "  - Be specific and professional; write as if the student will copy-paste this\n\n"
        "Return a JSON array (same order as professors below), each element:\n"
        "  {\"idx\": <int>, \"research_focus\": \"<one sentence PI summary>\", "
        "\"why_match\": \"<3-sentence blurb>\"}\n\n"
        "Return ONLY the JSON array.\n\n"
        f"Professors:\n{entries_str}"
    )


def generate_why_match_batch(
    candidates: list[EnrichedCandidate],
    profile: StudentProfile,
    batch_size: int = 5,
) -> dict[str, tuple[str, str]]:
    """
    Generate why_match blurbs for all candidates.
    Returns a dict keyed by candidate.author_id → (research_focus, why_match).
    Falls back to a templated string if the API call fails.
    """
    if not cfg.OPENAI_API_KEY:
        logger.warning("No OPENAI_API_KEY – using fallback why_match templates")
        return {c.author_id: _fallback(c) for c in candidates}

    student_summary = _student_summary(profile)
    client = _get_client()
    results: dict[str, tuple[str, str]] = {}

    for batch_start in range(0, len(candidates), batch_size):
        batch = candidates[batch_start : batch_start + batch_size]
        prompt = _build_batch_prompt(student_summary, batch)

        try:
            resp = client.chat.completions.create(
                model=cfg.OPENAI_MODEL,
                messages=[{"role": "user", "content": prompt}],
                temperature=0.3,
                max_tokens=2048,
            )
            raw = resp.choices[0].message.content.strip()
            raw = re.sub(r"^```[a-z]*\n?", "", raw)
            raw = re.sub(r"\n?```$", "", raw)
            items: list[dict] = json.loads(raw)

            for item in items:
                idx = int(item["idx"])
                candidate = batch[idx]
                results[candidate.author_id] = (
                    item.get("research_focus", f"Research in {candidate.area_tag}"),
                    item.get("why_match", _fallback(candidate)[1]),
                )

        except Exception as exc:
            logger.warning("why_match batch failed (start=%d): %s – using fallback", batch_start, exc)
            for c in batch:
                results[c.author_id] = _fallback(c)

    return results


def _fallback(candidate: EnrichedCandidate) -> tuple[str, str]:
    """
    Template-based fallback used when the LLM is unavailable.
    Still references a real paper title to avoid being purely generic.
    """
    first_paper = ""
    if candidate.papers:
        first_paper = candidate.papers[0].get("title", "")

    focus = f"Research in {candidate.area_tag} at {candidate.institution or 'their institution'}"
    blurb = (
        f"Professor {candidate.name}'s work"
        + (f', including "{first_paper}",' if first_paper else "")
        + f" aligns closely with the student's interest in {candidate.area_tag}. "
        f"The student's background and skills in this area provide a strong foundation "
        f"to contribute meaningfully to this research group. "
        f"A collaboration would allow the student to advance their doctoral research "
        f"under experienced supervision in a relevant programme."
    )
    return (focus, blurb)
