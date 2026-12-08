"""Pydantic schemas for the IntelliDesk AI Escalation Agent."""

from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field, field_validator

from app.schemas.feedback import ResolutionStatus

EscalationPriority = Literal["P1", "P2", "P3", "P4"]
TicketStatus = Literal["created", "recommended_only", "not_required"]


class EscalationFeedbackInput(BaseModel):
    """Optional feedback context supplied to the Escalation Agent."""

    feedback_id: Optional[int] = Field(default=None, gt=0)
    resolution_status: Optional[ResolutionStatus] = None
    rating: Optional[int] = Field(default=None, ge=1, le=5)
    comment: Optional[str] = Field(default=None, max_length=2000)
    escalation_needed: Optional[bool] = None
    escalation_reason: Optional[str] = Field(default=None, max_length=500)

    @field_validator("rating", mode="before")
    @classmethod
    def reject_boolean_rating(cls, value):
        """Reject boolean values that Python otherwise treats as int subclasses."""
        if isinstance(value, bool):
            raise ValueError("Rating must be an integer between 1 and 5.")
        return value


class EscalationRequest(BaseModel):
    """Request payload for POST /api/escalate."""

    issue: str = Field(
        ...,
        min_length=1,
        max_length=2000,
        description="Original employee issue description.",
    )
    source_agent: str = Field(
        default="manual",
        min_length=1,
        max_length=64,
        description="Originating agent or source (e.g., troubleshooting_agent, feedback_agent).",
    )
    resolution_status: Optional[ResolutionStatus] = Field(
        default=None,
        description="Current issue resolution status if known.",
    )
    feedback_id: Optional[int] = Field(
        default=None,
        gt=0,
        description="Optional persisted Feedback record ID to load and merge.",
    )
    feedback: Optional[EscalationFeedbackInput] = Field(
        default=None,
        description="Optional inline feedback details.",
    )
    attempted_steps: list[str] = Field(
        default_factory=list,
        description="Troubleshooting or resolution steps already attempted.",
    )
    unresolved_symptoms: Optional[str] = Field(
        default=None,
        max_length=2000,
        description="Remaining unresolved symptoms reported by the employee.",
    )
    citations: list[str] = Field(
        default_factory=list,
        description="Relevant knowledge-base citations from prior agents.",
    )
    conversation_id: Optional[int] = Field(default=None, gt=0)
    employee_id: Optional[int] = Field(default=None, gt=0)
    user_requested_human: bool = Field(
        default=False,
        description="Whether the employee explicitly asked for a human technician.",
    )
    failed_attempts: int = Field(
        default=0,
        ge=0,
        le=50,
        description="Number of failed troubleshooting attempts.",
    )
    create_ticket: bool = Field(
        default=True,
        description="Whether to persist an escalation ticket when escalation is recommended.",
    )
    classification_intent: Optional[str] = Field(
        default=None,
        max_length=64,
        description="Optional upstream classification intent preserved from the initial assistant turn.",
    )
    classification_reason: Optional[str] = Field(
        default=None,
        max_length=500,
        description="Optional upstream classification rationale.",
    )
    service_request_category: Optional[str] = Field(
        default=None,
        max_length=100,
        description="Optional upstream service request category preserved across follow-ups.",
    )
    approval_requirements: list[str] = Field(
        default_factory=list,
        description="Optional approval requirements preserved from upstream service request guidance.",
    )

    @field_validator("issue")
    @classmethod
    def validate_non_empty_issue(cls, value: str) -> str:
        """Preserve the original issue text while rejecting whitespace-only strings."""
        if not value.strip():
            raise ValueError("Issue must not be empty or whitespace only.")
        return value

    @field_validator("source_agent")
    @classmethod
    def normalize_source_agent(cls, value: str) -> str:
        """Normalize source_agent identifier cleanly."""
        cleaned = value.strip().lower().replace(" ", "_")
        if not cleaned:
            raise ValueError("source_agent must not be empty.")
        return cleaned


class EscalationSupportPackage(BaseModel):
    """Preserved structured handoff information for human IT support."""

    original_issue: str
    source_agent: str
    resolution_status: Optional[str] = None
    unresolved_symptoms: Optional[str] = None
    attempted_steps: list[str]
    feedback_details: Optional[EscalationFeedbackInput] = None
    citations: list[str]
    conversation_id: Optional[int] = None
    employee_id: Optional[int] = None


class EscalationTicketInfo(BaseModel):
    """Explicit ticket persistence status distinguishing recommendations from persisted tickets."""

    ticket_status: TicketStatus
    ticket_id: Optional[str] = None
    database_id: Optional[int] = None
    status: Optional[str] = None
    created_at: Optional[datetime] = None


class EscalationResponse(BaseModel):
    """Structured escalation decision, summary, and ticket status."""

    escalation_recommended: bool
    escalation_reason: str
    priority: Optional[EscalationPriority] = None
    policy_reference: Optional[str] = None
    structured_summary: str
    support_package: EscalationSupportPackage
    missing_information: list[str]
    ticket: EscalationTicketInfo
