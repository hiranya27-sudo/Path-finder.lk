from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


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


CandidateReviewRequest = (
    ApproveNewRequest | MergeExistingRequest | RejectRequest
)
