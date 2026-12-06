from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Verdict(Strict):
    evidence: dict[str, str] = Field(default_factory=dict)
    rome_code: str
    title: str
    priority_tier: Literal[1, 2, 3]
    match_score: float = Field(ge=35, le=100)
    criteria_met: list[str]
    criteria_missing: list[str]
    rationale: str


class Ranking(Strict):
    jobs: list[Verdict]


class JobEdit(Strict):
    is_selected: bool | None = None
    priority_tier: Literal[1, 2, 3] | None = None


class CustomJob(Strict):
    title: str = Field(min_length=1, max_length=250)
    rome_code: str = Field(default="", pattern=r"^([A-Z][0-9]{4})?$")
    priority_tier: Literal[1, 2, 3] = 2


class ApplicationEdit(Strict):
    status: (
        Literal[
            "shortlisted",
            "ready",
            "applied",
            "interview",
            "rejected",
            "ghosted",
            "offer",
        ]
        | None
    ) = None
    applied_at: str | None = None
    channel: str | None = None
    contact_info: str | None = None
    notes: str | None = None
    cv_doc_id: int | None = None
    cover_letter_doc_id: int | None = None
