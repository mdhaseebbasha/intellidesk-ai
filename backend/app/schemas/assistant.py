"""Pydantic schemas for the orchestrated POST /api/assistant endpoint."""

from typing import Optional

from pydantic import BaseModel, Field, field_validator, model_validator

from app.schemas.classification import ClassificationResponse
from app.schemas.escalation import EscalationResponse
from app.schemas.feedback import FeedbackResponse, ResolutionStatus
from app.schemas.retrieval import RetrievalResponse
from app.schemas.service_request import ServiceRequestResponse
from app.schemas.troubleshooting import TroubleshootResponse


class AssistantFeedbackInput(BaseModel):
    """Feedback submission payload accepted by POST /api/assistant."""

    resolution_status: ResolutionStatus
    rating: int = Field(..., ge=1, le=5)
    comment: Optional[str] = Field(default=None, max_length=2000)

    @field_validator("rating", mode="before")
    @classmethod
    def reject_boolean_rating(cls, value):
        """Reject boolean values that Python otherwise treats as int subclasses."""
        if isinstance(value, bool):
            raise ValueError("Rating must be an integer between 1 and 5.")
        return value

    @field_validator("comment")
    @classmethod
    def preserve_comment_or_none(cls, value: Optional[str]) -> Optional[str]:
        """Preserve non-empty comment text verbatim; map empty/whitespace to None."""
        if value is None or value.strip() == "":
            return None
        return value


class AssistantRequest(BaseModel):
    """Unified request payload for LangGraph multi-agent orchestration."""

    query: Optional[str] = Field(default=None, max_length=2000)
    conversation_id: Optional[int] = Field(default=None, gt=0)
    employee_id: Optional[int] = Field(default=None, gt=0)
    feedback: Optional[AssistantFeedbackInput] = None
    user_requested_human: bool = False
    failed_attempts: int = Field(default=0, ge=0, le=50)
    attempted_steps: list[str] = Field(default_factory=list)
    unresolved_symptoms: Optional[str] = Field(default=None, max_length=2000)
    create_ticket: bool = True
    top_k: int = Field(default=5, ge=1, le=20)
    relevance_threshold: float = Field(default=0.45, ge=0.0, le=1.0)
    classification_intent: Optional[str] = Field(default=None, max_length=64)
    service_request_category: Optional[str] = Field(default=None, max_length=100)
    approval_requirements: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_query_or_feedback(self) -> "AssistantRequest":
        """Ensure every request provides a non-empty query or feedback submission."""
        has_query = bool(self.query and self.query.strip())
        if not has_query and self.feedback is None:
            raise ValueError("Either a non-empty query or feedback payload is required.")
        if self.query is not None and not has_query:
            self.query = None
        return self


class AssistantResponse(BaseModel):
    """Unified structured response returned by POST /api/assistant."""

    active_agent: str
    answer: str
    conversation_id: Optional[int] = None
    employee_id: Optional[int] = None
    persisted_message_ids: list[int] = Field(default_factory=list)
    citations: list[str] = Field(default_factory=list)
    escalation_recommended: bool
    needs_feedback: bool
    classification: Optional[ClassificationResponse] = None
    retrieval: Optional[RetrievalResponse] = None
    troubleshooting: Optional[TroubleshootResponse] = None
    service_request: Optional[ServiceRequestResponse] = None
    feedback: Optional[FeedbackResponse] = None
    escalation: Optional[EscalationResponse] = None
