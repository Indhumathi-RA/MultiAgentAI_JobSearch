from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, field_validator


class JobCreate(BaseModel):
    source: str = Field(default="rest", min_length=1, max_length=80)
    external_id: str | None = Field(default=None, max_length=255)
    company: str = Field(min_length=1, max_length=200)
    role: str = Field(min_length=1, max_length=200)
    location: str | None = Field(default=None, max_length=200)
    description: str = Field(min_length=1)
    url: HttpUrl

    @field_validator("source", "company", "role", "description")
    @classmethod
    def reject_blank_text(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("This field must not be blank.")
        return normalized

    @field_validator("external_id")
    @classmethod
    def normalize_external_id(cls, value: str | None) -> str | None:
        normalized = value.strip() if value else ""
        return normalized or None


class JobRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    source: str
    external_id: str | None
    company: str
    role: str
    location: str | None
    description: str
    url: str
    status: str
    match_score: float | None
    resume_draft: str | None
    cover_letter: str | None
    created_at: datetime


class CoverLetterUpdate(BaseModel):
    cover_letter: str = Field(min_length=1, max_length=20_000)

    @field_validator("cover_letter")
    @classmethod
    def reject_blank_cover_letter(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("Cover letter must not be blank.")
        return normalized


class ApprovalRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    job_id: int
    status: str
    created_at: datetime
    reviewed_at: datetime | None
    job: JobRead


class ApplicationRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    job_id: int | None
    company: str | None
    role: str | None
    score: float | None
    status: str | None
    notes: str | None
    submission_message: str | None
    applied_at: datetime | None
    created_at: datetime | None
    updated_at: datetime | None
    job_url: str | None
    job: JobRead | None


APPLICATION_STATUSES = (
    "awaiting_final_review",
    "approved_for_manual_submission",
    "applied",
    "interview",
    "offer",
    "rejected",
    "withdrawn",
    "submission_status_unknown",
)

ApplicationStatus = Literal[
    "awaiting_final_review",
    "approved_for_manual_submission",
    "applied",
    "interview",
    "offer",
    "rejected",
    "withdrawn",
    "submission_status_unknown",
]


class ApplicationUpdate(BaseModel):
    status: ApplicationStatus
    notes: str | None = Field(default=None, max_length=10_000)
