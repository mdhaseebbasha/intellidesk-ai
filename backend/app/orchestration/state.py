"""Typed LangGraph state definition for IntelliDesk AI multi-agent orchestration."""

from typing import Any, Optional, TypedDict

from app.schemas.classification import ClassificationResponse
from app.schemas.escalation import EscalationResponse
from app.schemas.feedback import FeedbackRequest, FeedbackResponse
from app.schemas.retrieval import RetrievalResponse
from app.schemas.service_request import ServiceRequestResponse
from app.schemas.troubleshooting import TroubleshootResponse


class HelpDeskState(TypedDict, total=False):
    """Shared state passed between LangGraph nodes in HelpDeskOrchestrator."""

    # Request inputs
    query: Optional[str]
    conversation_id: Optional[int]
    employee_id: Optional[int]
    user_requested_human: bool
    failed_attempts: int
    attempted_steps: list[str]
    unresolved_symptoms: Optional[str]
    create_ticket: bool
    top_k: int
    relevance_threshold: float
    feedback_input: Optional[FeedbackRequest]
    classification_intent: Optional[str]
    service_request_category: Optional[str]
    approval_requirements: list[str]

    # Resolved execution context
    resolved_conversation_id: Optional[int]
    resolved_employee_id: Optional[int]
    effective_issue: str
    user_message_pending: Optional[str]

    # Agent outputs
    classification: Optional[ClassificationResponse]
    retrieval: Optional[RetrievalResponse]
    troubleshooting: Optional[TroubleshootResponse]
    service_request: Optional[ServiceRequestResponse]
    feedback_result: Optional[FeedbackResponse]
    escalation_result: Optional[EscalationResponse]

    # Final response and tracking
    active_agent: str
    final_answer: str
    citations: list[str]
    escalation_recommended: bool
    needs_feedback: bool
    out_of_scope: bool
    clarification_needed: bool
    persisted_message_ids: list[int]
    error: Optional[dict[str, Any]]
