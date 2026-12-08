"""Pydantic schemas for the IntelliDesk AI manager email approval workflow."""

from datetime import datetime
import re
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

ApprovalDecisionStatus = Literal["pending", "approved", "rejected"]
ApprovalDecisionInput = Literal["approved", "rejected"]
ApprovalEmailStatus = Literal["pending", "sent", "failed"]

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _validate_optional_email(value: Optional[str]) -> Optional[str]:
    """Validate an optional single email address without newline or multi-recipient characters."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("manager_email must be a string.")
    cleaned = value.strip()
    if not cleaned:
        return None
    if "\r" in cleaned or "\n" in cleaned or "," in cleaned or ";" in cleaned:
        raise ValueError("manager_email must contain exactly one email address.")
    if not _EMAIL_RE.match(cleaned):
        raise ValueError("manager_email must be a valid email address.")
    return cleaned


class ApprovalRequestPayload(BaseModel):
    """Request body for POST /api/tickets/{ticket_reference}/request-approval."""

    manager_email: Optional[str] = Field(
        default=None,
        max_length=255,
        description="Manager email address to receive the approval request (falls back to MANAGER_EMAIL if configured).",
    )

    @field_validator("manager_email", mode="before")
    @classmethod
    def validate_manager_email(cls, value: Optional[str]) -> Optional[str]:
        return _validate_optional_email(value)


class ApprovalDecisionPayload(BaseModel):
    """Decision payload accepted by POST /api/approvals/{token}/decision."""

    decision: ApprovalDecisionInput = Field(
        ...,
        description="Manager decision: 'approved' or 'rejected'.",
    )
    manager_comment: Optional[str] = Field(
        default=None,
        max_length=1000,
        description="Optional manager comment recorded with the decision.",
    )

    @field_validator("decision", mode="before")
    @classmethod
    def normalize_decision(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip().lower()
        return value

    @field_validator("manager_comment")
    @classmethod
    def clean_comment(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None


class TicketApprovalSummary(BaseModel):
    """Public approval record summary (never exposes approval_token)."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    manager_email: str
    decided_by_email: Optional[str] = None
    decision: ApprovalDecisionStatus
    manager_comment: Optional[str] = None
    email_status: ApprovalEmailStatus
    email_error: Optional[str] = None
    sent_at: Optional[datetime] = None
    decided_at: Optional[datetime] = None
    created_at: datetime


class ApprovalRequestResponse(BaseModel):
    """Response returned by POST /api/tickets/{ticket_reference}/request-approval."""

    ticket_reference: str
    ticket_status: str
    approval: TicketApprovalSummary
    message: str


class ApprovalDecisionResponse(BaseModel):
    """JSON response returned by POST /api/approvals/{token}/decision."""

    ticket_reference: str
    ticket_status: ApprovalDecisionInput
    approval: TicketApprovalSummary
    message: str


class TicketStatusResponse(BaseModel):
    """Response returned by GET /api/tickets/{ticket_reference} (never exposes approval tokens)."""

    ticket_reference: str
    status: str
    priority: Optional[str] = None
    escalation_reason: str
    structured_summary: str
    created_at: datetime
    latest_approval: Optional[TicketApprovalSummary] = None
    available_managers: list[str] = Field(default_factory=list)


class AvailableManagersResponse(BaseModel):
    """Response returned by GET /api/approvals/managers."""

    managers: list[str] = Field(default_factory=list)
