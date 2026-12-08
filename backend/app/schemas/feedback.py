"""Pydantic schemas for the IntelliDesk AI Feedback Agent."""

from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

ResolutionStatus = Literal["resolved", "partially_resolved", "unresolved"]


class FeedbackRequest(BaseModel):
    """Request payload for POST /api/feedback."""

    conversation_id: Optional[int] = Field(
        default=None,
        gt=0,
        description="Optional ID of the associated conversation.",
    )
    employee_id: Optional[int] = Field(
        default=None,
        gt=0,
        description="Optional ID of the employee submitting feedback.",
    )
    resolution_status: ResolutionStatus = Field(
        ...,
        description="Whether the issue was resolved, partially_resolved, or unresolved.",
    )
    rating: int = Field(
        ...,
        ge=1,
        le=5,
        description="Satisfaction rating from 1 (lowest) to 5 (highest).",
    )
    comment: Optional[str] = Field(
        default=None,
        max_length=2000,
        description="Optional employee feedback comment.",
    )

    @field_validator("rating", mode="before")
    @classmethod
    def reject_boolean_rating(cls, value):
        """Reject boolean values that Python otherwise treats as int subclasses."""
        if isinstance(value, bool):
            raise ValueError("Rating must be an integer between 1 and 5, not a boolean.")
        return value

    @field_validator("comment")
    @classmethod
    def preserve_comment_or_none(cls, value: Optional[str]) -> Optional[str]:
        """Preserve submitted comment text without altering wording; map empty to None."""
        if value is None:
            return None
        if value.strip() == "":
            return None
        return value


class FeedbackSummary(BaseModel):
    """Persisted feedback record summary."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    conversation_id: Optional[int] = None
    employee_id: Optional[int] = None
    resolution_status: ResolutionStatus
    rating: int
    comment: Optional[str] = None
    escalation_needed: bool
    escalation_reason: Optional[str] = None
    created_at: datetime


class FeedbackResponse(BaseModel):
    """Response returned after validating and persisting employee feedback."""

    status: str = "recorded"
    confirmation_message: str
    escalation_needed: bool
    follow_up_action: str
    feedback: FeedbackSummary
