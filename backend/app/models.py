from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator


class CandidateItem(BaseModel):
    candidate_id: int
    raw_term: str
    status: str
    canonical_skill_id: int | None
    first_seen_at: datetime
    last_seen_at: datetime
    frequency_30d: int
    meets_review_threshold: bool


class CandidateQueueResponse(BaseModel):
    items: list[CandidateItem]
    limit: int
    offset: int


class ApproveNewRequest(BaseModel):
    action: Literal["approve_new"]
    canonical_name: str = Field(min_length=2, max_length=100)
    domain_cluster: str = Field(min_length=2, max_length=100)
    notes: str | None = Field(default=None, max_length=2000)


class MergeExistingRequest(BaseModel):
    action: Literal["merge_existing"]
    target_skill_id: int = Field(gt=0)
    notes: str | None = Field(default=None, max_length=2000)


class RejectRequest(BaseModel):
    action: Literal["reject"]
    notes: str | None = Field(default=None, max_length=2000)


CandidateReviewRequest = ApproveNewRequest | MergeExistingRequest | RejectRequest


class ProfileCreate(BaseModel):
    full_name: str = Field(min_length=2, max_length=150)
    email: str = Field(
        min_length=3,
        max_length=254,
        pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$",
    )
    education_level: str | None = Field(default=None, max_length=150)

    @field_validator("full_name")
    @classmethod
    def normalize_full_name(cls, value: str) -> str:
        value = " ".join(value.split())
        if not value:
            raise ValueError("full_name must not be blank")
        return value

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: str) -> str:
        return value.strip().lower()

    @field_validator("education_level")
    @classmethod
    def normalize_education_level(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = " ".join(value.split())
        return value or None


class ProfileUpdate(BaseModel):
    full_name: str | None = Field(default=None, min_length=2, max_length=150)
    email: str | None = Field(
        default=None,
        min_length=3,
        max_length=254,
        pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$",
    )
    education_level: str | None = Field(default=None, max_length=150)

    @field_validator("full_name")
    @classmethod
    def normalize_full_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = " ".join(value.split())
        if not value:
            raise ValueError("full_name must not be blank")
        return value

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: str | None) -> str | None:
        return value.strip().lower() if value is not None else None

    @field_validator("education_level")
    @classmethod
    def normalize_education_level(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = " ".join(value.split())
        return value or None


class ProfileItem(BaseModel):
    user_id: int
    full_name: str
    email: str
    education_level: str | None
    created_at: datetime
    updated_at: datetime


class SkillProficiencyRequest(BaseModel):
    proficiency_level: int = Field(ge=0, le=5, strict=True)


class SkillProficiencyRequestWithId(BaseModel):
    skill_id: int = Field(gt=0)
    proficiency_level: int = Field(ge=0, le=5, strict=True)


class BulkSkillProficiencyRequest(BaseModel):
    skills: list[SkillProficiencyRequestWithId] = Field(
        min_length=1,
        max_length=100,
    )

    @field_validator("skills")
    @classmethod
    def reject_duplicate_skill_ids(
        cls,
        skills: list[SkillProficiencyRequestWithId],
    ) -> list[SkillProficiencyRequestWithId]:
        ids = [item.skill_id for item in skills]
        if len(ids) != len(set(ids)):
            raise ValueError("skills must not contain duplicate skill_id values")
        return skills


class SkillProficiencyItem(BaseModel):
    skill_id: int
    canonical_name: str
    domain_cluster: str
    proficiency_level: int = Field(ge=0, le=5)
    assessed_at: datetime


class CalibrationLevel(BaseModel):
    level: int = Field(ge=0, le=5)
    label: str
    description: str


class CalibrationScaleResponse(BaseModel):
    status: Literal["proposed"] = "proposed"
    levels: list[CalibrationLevel]
