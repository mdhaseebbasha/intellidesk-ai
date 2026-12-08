"""Orchestrated multi-agent assistant route powered by LangGraph."""

from functools import lru_cache
import logging
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.agents.classification_agent import get_classification_agent
from app.agents.escalation_agent import get_escalation_agent
from app.agents.feedback_agent import get_feedback_agent
from app.agents.retrieval_agent import get_retrieval_agent
from app.agents.service_request_agent import get_service_request_agent
from app.agents.troubleshooting_agent import get_troubleshooting_agent
from app.database import get_db
from app.orchestration import HelpDeskOrchestrator, HelpDeskState, OrchestrationError
from app.schemas.assistant import AssistantRequest, AssistantResponse
from app.schemas.feedback import FeedbackRequest
from app.schemas.service_request import ServiceRequestResponse
from app.services import (
    EmailService,
    get_chroma_service,
    get_email_service,
    get_embedding_service,
    get_groq_service,
    notify_it_team_for_ticket,
    service_request_requires_manager_approval,
)
from app.services.chroma_service import ChromaServiceError
from app.services.embedding_service import EmbeddingServiceError
from app.services.groq_service import GroqServiceError

router = APIRouter(prefix="/api", tags=["Assistant"])
logger = logging.getLogger("intellidesk.routes.assistant")


@lru_cache(maxsize=1)
def get_helpdesk_orchestrator() -> HelpDeskOrchestrator:
    """Return a singleton HelpDeskOrchestrator reusing shared services and agents."""
    groq_service = get_groq_service()
    embedding_service = get_embedding_service()
    chroma_service = get_chroma_service()
    return HelpDeskOrchestrator(
        classification_agent=get_classification_agent(groq_service=groq_service),
        retrieval_agent=get_retrieval_agent(
            embedding_service=embedding_service,
            chroma_service=chroma_service,
            groq_service=groq_service,
        ),
        troubleshooting_agent=get_troubleshooting_agent(groq_service=groq_service),
        service_request_agent=get_service_request_agent(groq_service=groq_service),
        feedback_agent=get_feedback_agent(),
        escalation_agent=get_escalation_agent(),
    )


@router.post("/assistant", response_model=AssistantResponse)
def run_assistant(
    payload: AssistantRequest,
    db: Session = Depends(get_db),
    orchestrator: HelpDeskOrchestrator = Depends(get_helpdesk_orchestrator),
    email_service: Optional[EmailService] = Depends(get_email_service),
) -> AssistantResponse:
    """Execute the LangGraph multi-agent workflow for query resolution or feedback."""
    fb_request = (
        FeedbackRequest(
            conversation_id=payload.conversation_id,
            employee_id=payload.employee_id,
            resolution_status=payload.feedback.resolution_status,
            rating=payload.feedback.rating,
            comment=payload.feedback.comment,
        )
        if payload.feedback is not None
        else None
    )

    initial_state: HelpDeskState = {
        "query": payload.query,
        "conversation_id": payload.conversation_id,
        "employee_id": payload.employee_id,
        "user_requested_human": payload.user_requested_human,
        "failed_attempts": payload.failed_attempts,
        "attempted_steps": payload.attempted_steps,
        "unresolved_symptoms": payload.unresolved_symptoms,
        "create_ticket": payload.create_ticket,
        "top_k": payload.top_k,
        "relevance_threshold": payload.relevance_threshold,
        "feedback_input": fb_request,
        "classification_intent": payload.classification_intent,
        "service_request_category": payload.service_request_category,
        "approval_requirements": payload.approval_requirements,
    }

    try:
        final_state = orchestrator.run(db, initial_state)
    except (
        OrchestrationError,
        ChromaServiceError,
        EmbeddingServiceError,
        GroqServiceError,
    ) as exc:
        db.rollback()
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc

    esc_result = final_state.get("escalation_result")
    if (
        esc_result is not None
        and esc_result.ticket.ticket_status == "created"
        and esc_result.ticket.database_id is not None
    ):
        cls_result = final_state.get("classification")
        ts_result = final_state.get("troubleshooting")
        sr_result = final_state.get("service_request")

        effective_intent = (
            cls_result.intent
            if cls_result is not None
            else payload.classification_intent
        )
        effective_sr = sr_result
        if effective_sr is None and (
            payload.classification_intent == "service_request"
            or bool(payload.service_request_category)
            or len(payload.approval_requirements) > 0
        ):
            effective_sr = ServiceRequestResponse(
                query=(payload.query or esc_result.support_package.original_issue).strip()
                or "Service Request",
                request_category=payload.service_request_category or "general_service_request",
                summary=esc_result.structured_summary,
                required_information=[],
                approval_requirements=list(payload.approval_requirements),
                next_steps=[],
                sufficient_knowledge_found=True,
                escalation_recommended=True,
                escalation_guidance=None,
                citations=list(esc_result.support_package.citations or []),
                sources=[],
            )
        had_service_request = effective_sr is not None

        resolved_email_service = (
            email_service if isinstance(email_service, EmailService) else get_email_service()
        )
        it_notification = None
        try:
            it_notification = notify_it_team_for_ticket(
                db,
                ticket_id=esc_result.ticket.database_id,
                email_service=resolved_email_service,
                classification_intent=effective_intent,
                had_troubleshooting=ts_result is not None,
                had_service_request=had_service_request,
                service_request=effective_sr,
                troubleshooting_summary=ts_result.summary if ts_result is not None else None,
                extra_attempted_steps=ts_result.steps if ts_result is not None else None,
            )
        except Exception as exc:
            logger.error(
                "Post-commit IT notification failed unexpectedly for ticket '%s' (%s).",
                esc_result.ticket.ticket_id,
                type(exc).__name__,
            )

        answer_text = final_state.get("final_answer", "")
        if it_notification is None:
            from app.database import EscalationTicket

            persisted_ticket = db.get(EscalationTicket, esc_result.ticket.database_id)
            if service_request_requires_manager_approval(
                service_request=effective_sr,
                ticket=persisted_ticket,
            ):
                final_state["final_answer"] = (
                    f"{answer_text}\n\nApproval Status: Open — please select a manager and "
                    "submit this request for manager approval before IT fulfillment."
                ).strip()
        elif had_service_request and esc_result.priority == "P4" and it_notification.email_status == "sent":
            final_state["final_answer"] = (
                f"{answer_text}\n\nFulfillment Status: Submitted to IT Support Team — "
                "routed directly to IT for fulfillment without requiring additional manager approval."
            ).strip()

    return AssistantResponse(
        active_agent=final_state.get("active_agent", "orchestrator"),
        answer=final_state.get("final_answer", ""),
        conversation_id=final_state.get("resolved_conversation_id"),
        employee_id=final_state.get("resolved_employee_id"),
        persisted_message_ids=final_state.get("persisted_message_ids", []),
        citations=final_state.get("citations", []),
        escalation_recommended=bool(final_state.get("escalation_recommended", False)),
        needs_feedback=bool(final_state.get("needs_feedback", False)),
        classification=final_state.get("classification"),
        retrieval=final_state.get("retrieval"),
        troubleshooting=final_state.get("troubleshooting"),
        service_request=final_state.get("service_request"),
        feedback=final_state.get("feedback_result"),
        escalation=final_state.get("escalation_result"),
    )
