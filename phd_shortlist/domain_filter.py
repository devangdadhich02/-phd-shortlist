"""
domain_filter.py
----------------
Addresses §6.3 – Wrong-domain leakage from keyword overlap.

The fundamental problem is that keyword search can pull in plausible-looking
but wrong-domain results.  Examples from the spec:
  - "biodegradable plastic cartridges" → military ammunition R&D
  - "high-elevation social-ecological systems" → Pacific NW fire archaeology
  - "trauma-informed" → literary history project on Roman antiquity
  - "DNA barcoding" → Hi-C chromatin work

Pure keyword matching cannot distinguish these.  We use an LLM to score
domain relevance in batches, which is cheap and fast with gpt-4o-mini.

To keep latency under 15 minutes, we batch candidates and call the LLM once
per batch rather than once per candidate.  Each batch call asks the model to
score N candidates 0-1 for relevance to the student's research interests.

We also expose a fast path: if the candidate's top-cited papers all have
titles clearly in the right domain (checked by simple token overlap), we skip
the LLM call entirely and mark them as passed.
"""

from __future__ import annotations

import json
import logging
import re
from typing import Optional

import openai

from .config import cfg
from .verifier import EnrichedCandidate

logger = logging.getLogger(__name__)

_client: Optional[openai.OpenAI] = None


def _get_client() -> openai.OpenAI:
    global _client
    if _client is None:
        _client = openai.OpenAI(api_key=cfg.OPENAI_API_KEY)
    return _client


# ---------------------------------------------------------------------------
# Fast-path: token overlap pre-filter
# ---------------------------------------------------------------------------

def _tokenise(text: str) -> set[str]:
    return set(re.findall(r"[a-z]+", text.lower()))


def _fast_relevance(candidate: EnrichedCandidate, interests: list[str]) -> Optional[bool]:
    """
    Returns True/False if we can make a confident call without the LLM,
    or None if we need the LLM to decide.

    Rule: if ALL of the candidate's top-5 paper titles share < 1 content token
    with ALL interest areas, flag as likely irrelevant (LLM confirms).
    If ≥ 3 papers share ≥ 2 content tokens with at least one interest area,
    we're confident enough to skip the LLM.
    """
    # Build token sets for all interest areas
    interest_tokens = [_tokenise(area) for area in interests]
    stopwords = {
        "the", "a", "an", "of", "in", "on", "for", "and", "or", "with",
        "to", "from", "by", "at", "is", "are", "was", "were", "be",
        "using", "based", "via", "towards", "toward",
    }
    interest_tokens = [t - stopwords for t in interest_tokens]

    hits = 0
    paper_titles = [p.get("title", "") for p in candidate.papers[:5] if p.get("title")]
    if not paper_titles:
        return None  # no data; defer to LLM

    for title in paper_titles:
        title_tokens = _tokenise(title) - stopwords
        for area_tokens in interest_tokens:
            overlap = len(title_tokens & area_tokens)
            if overlap >= 2:
                hits += 1
                break

    if hits >= 3:
        return True    # clearly relevant – skip LLM
    if hits == 0:
        return None    # uncertain – need LLM
    return None        # borderline – need LLM


# ---------------------------------------------------------------------------
# LLM domain-relevance scoring
# ---------------------------------------------------------------------------

def _build_batch_prompt(
    candidates: list[EnrichedCandidate],
    interests: list[str],
) -> str:
    interest_str = "; ".join(interests)
    entries = []
    for i, c in enumerate(candidates):
        titles = [p.get("title", "") for p in c.papers[:3] if p.get("title")]
        titles_str = " | ".join(titles) if titles else "N/A"
        entries.append(
            f"{i}. Name: {c.name}\n"
            f"   Institution: {c.institution or 'unknown'}\n"
            f"   Recent paper titles: {titles_str}"
        )

    entries_str = "\n".join(entries)

    return (
        f"You are a research-domain classifier.\n\n"
        f"Student's research interests: {interest_str}\n\n"
        f"For each researcher below, output a JSON array (same order) where each element "
        f"is an object with:\n"
        f"  - \"idx\": the integer index shown\n"
        f"  - \"score\": a float 0.0–1.0 (1.0 = perfect domain match, 0.0 = completely wrong domain)\n"
        f"  - \"reason\": one sentence explaining the score\n\n"
        f"Be strict about domain leakage. Common false positives:\n"
        f"  - Same keywords, completely different discipline (e.g. 'cartridge' in biology vs ballistics)\n"
        f"  - Social-science / humanities work mistaken for STEM\n"
        f"  - A keyword appearing in a grant title but describing a different application domain\n\n"
        f"Researchers:\n{entries_str}\n\n"
        f"Return ONLY the JSON array, no explanation outside it."
    )


def batch_domain_filter(
    candidates: list[EnrichedCandidate],
    interests: list[str],
    threshold: float = 0.45,
) -> list[EnrichedCandidate]:
    """
    Filter candidates by domain relevance.
    Returns only those whose relevance score >= threshold.
    Uses fast-path token matching first; falls back to LLM for uncertain cases.
    """
    if not cfg.OPENAI_API_KEY:
        logger.warning("No OPENAI_API_KEY – skipping LLM domain filter")
        return candidates

    fast_pass: list[EnrichedCandidate] = []
    need_llm: list[EnrichedCandidate] = []

    for c in candidates:
        fast = _fast_relevance(c, interests)
        if fast is True:
            fast_pass.append(c)
        else:
            need_llm.append(c)

    logger.info(
        "Domain filter: %d fast-pass, %d need LLM verification",
        len(fast_pass),
        len(need_llm),
    )

    llm_pass: list[EnrichedCandidate] = []
    batch_size = cfg.DOMAIN_VERIFY_BATCH
    client = _get_client()

    for batch_start in range(0, len(need_llm), batch_size):
        batch = need_llm[batch_start : batch_start + batch_size]
        prompt = _build_batch_prompt(batch, interests)

        try:
            resp = client.chat.completions.create(
                model=cfg.OPENAI_MODEL,
                messages=[{"role": "user", "content": prompt}],
                temperature=0,
                max_tokens=1024,
            )
            raw = resp.choices[0].message.content.strip()
            # Strip markdown code fences if present
            raw = re.sub(r"^```[a-z]*\n?", "", raw)
            raw = re.sub(r"\n?```$", "", raw)
            scores: list[dict] = json.loads(raw)

            for item in scores:
                idx = int(item["idx"])
                score = float(item["score"])
                reason = item.get("reason", "")
                candidate = batch[idx]
                if score >= threshold:
                    llm_pass.append(candidate)
                else:
                    candidate.flags.append(
                        f"Domain filter rejected (score={score:.2f}): {reason}"
                    )
                    logger.debug("Domain DROP %s – %s", candidate.name, reason)

        except Exception as exc:
            logger.warning("LLM domain filter failed for batch: %s – keeping all", exc)
            llm_pass.extend(batch)

    return fast_pass + llm_pass
