"""
Pydantic models for student profiles, supervisor candidates, and the final
shortlist JSON schema.  Everything the pipeline reads or writes is typed here
so that callers get validation for free.
"""

from __future__ import annotations

from enum import Enum
from typing import Optional

from pydantic import BaseModel, Field, HttpUrl


# ---------------------------------------------------------------------------
# Input schema
# ---------------------------------------------------------------------------

class Degree(BaseModel):
    degree: str                          # e.g. "B.Tech", "M.Sc"
    field: str                           # e.g. "Computer Science"
    institution: str
    country: str
    year_start: Optional[int] = None
    year_end: Optional[int] = None
    grade: Optional[str] = None          # e.g. "8.9/10 CGPA", "First Class"
    thesis_title: Optional[str] = None
    thesis_abstract: Optional[str] = None


class Publication(BaseModel):
    title: str
    venue: Optional[str] = None          # journal / conference
    year: Optional[int] = None
    url: Optional[str] = None
    abstract: Optional[str] = None


class StudentProfile(BaseModel):
    student_id: str
    name: str
    education: list[Degree] = Field(default_factory=list)
    skills: list[str] = Field(default_factory=list)
    projects: list[str] = Field(default_factory=list)       # short descriptions
    publications: list[Publication] = Field(default_factory=list)
    research_interests: list[str] = Field(min_length=1, max_length=5)
    target_countries: list[str] = Field(min_length=1)       # HARD CONSTRAINT
    target_intake: str                                       # e.g. "Fall 2025"
    intro_call_summary: Optional[str] = None
    raw_resume_text: Optional[str] = None


# ---------------------------------------------------------------------------
# Output schema
# ---------------------------------------------------------------------------

class Tier(str, Enum):
    reach = "reach"
    target = "target"
    safety = "safety"


class Evidence(BaseModel):
    title: str
    url: str
    year: Optional[int] = None
    venue: Optional[str] = None
    evidence_type: str = Field(description="'paper' or 'grant'")


class SupervisorRecommendation(BaseModel):
    supervisor_id: str              # Semantic Scholar Author ID where available
    name: str
    institution: str
    country: str
    department: Optional[str] = None
    contact_email: Optional[str] = None
    homepage: Optional[str] = None
    research_focus: str             # one-sentence summary of the PI's research
    evidence: list[Evidence] = Field(min_length=1)
    why_match: str                  # personalised match blurb (2-4 sentences)
    tier: Tier
    research_area_tag: str          # which of the student's interest areas this covers
    h_index: Optional[int] = None
    citation_count: Optional[int] = None
    linked_phd_programs: list[str] = Field(default_factory=list)
    open_positions_url: Optional[str] = None
    is_accepting_students: Optional[bool] = None
    verification_flags: list[str] = Field(
        default_factory=list,
        description="Any warnings raised during quality checks"
    )


class Shortlist(BaseModel):
    student_id: str
    generated_at: str               # ISO-8601 timestamp
    pipeline_version: str = "1.0.0"
    query_areas: list[str]          # research_interests used
    target_countries: list[str]
    total_candidates_considered: int
    recommendations: list[SupervisorRecommendation]
