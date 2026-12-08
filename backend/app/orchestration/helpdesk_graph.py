"""LangGraph orchestration graph coordinating all six IntelliDesk AI agents."""

import logging
from typing import Any, Optional

from langgraph.graph import END, START, StateGraph
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.agents.classification_agent import ClassificationAgent, ClassificationError
from app.agents.escalation_agent import (
    EscalationAgent,
    EscalationError,
    is_critical_p1_incident,
)
from app.agents.feedback_agent import FeedbackAgent, FeedbackError
from app.agents.retrieval_agent import RetrievalAgent, RetrievalError
from app.agents.service_request_agent import ServiceRequestAgent, ServiceRequestError
from app.agents.troubleshooting_agent import TroubleshootingAgent, TroubleshootingError
from app.agents.utils import (
    build_ambiguous_software_account_clarification,
    build_missing_software_details_clarification,
    build_out_of_scope_response,
    dedupe_clean_strings,
    extract_requested_software_name,
    is_ambiguous_software_account_query,
    is_incomplete_software_install_query,
    is_out_of_scope_non_it_query,
)
from app.services.notification_service import (
    _is_already_approved_software_request,
    service_request_requires_manager_approval,
)
from app.database.models import Conversation, Employee, Message
from app.orchestration.state import HelpDeskState
from app.schemas.escalation import EscalationRequest
from app.schemas.feedback import FeedbackRequest
from app.schemas.retrieval import RetrievalResponse
from app.schemas.service_request import ServiceRequestResponse
from app.schemas.troubleshooting import TroubleshootResponse
from app.services.chroma_service import ChromaServiceError
from app.services.embedding_service import EmbeddingServiceError
from app.services.groq_service import GroqServiceError

logger = logging.getLogger("intellidesk.orchestration.graph")


class OrchestrationError(Exception):
    """Structured error raised when LangGraph execution encounters a domain/service failure."""

    def __init__(self, message: str, status_code: int = 500, stage: str = "orchestration") -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.stage = stage


def _format_troubleshoot_answer(res: TroubleshootResponse) -> str:
    """Format a readable employee-facing troubleshooting response."""
    sections = [res.summary]
    if res.safety_warnings:
        sections.append("Safety Warnings:\n" + "\n".join(f"- {w}" for w in res.safety_warnings))
    if res.steps:
        sections.append("Recommended Steps:\n" + "\n".join(res.steps))
    if res.verification:
        sections.append(f"Verification: {res.verification}")
    if res.escalation_guidance:
        sections.append(f"Escalation Guidance: {res.escalation_guidance}")
    return "\n\n".join(sections)


def _format_service_request_answer(res: ServiceRequestResponse) -> str:
    """Format a readable employee-facing service request response."""
    sections = [res.summary]
    if res.required_information:
        sections.append(
            "Required Information:\n" + "\n".join(f"- {item}" for item in res.required_information)
        )
    if res.approval_requirements:
        sections.append(
            "Approval Requirements:\n" + "\n".join(f"- {item}" for item in res.approval_requirements)
        )
    if res.next_steps:
        sections.append("Next Steps:\n" + "\n".join(res.next_steps))
    if res.escalation_guidance:
        sections.append(f"Escalation Guidance: {res.escalation_guidance}")
    return "\n\n".join(sections)


def _align_software_service_request(
    *,
    query: str,
    sr_result: Optional[ServiceRequestResponse],
    citations: Optional[list[str]] = None,
) -> Optional[ServiceRequestResponse]:
    """Align software installation/purchase service requests with manager/IT routing workflows."""
    cleaned_query = (query or "").strip()
    if not cleaned_query or is_ambiguous_software_account_query(cleaned_query):
        return sr_result

    candidate_sr = sr_result or ServiceRequestResponse(
        query=cleaned_query,
        request_category="general_service_request",
        summary="",
        required_information=[],
        approval_requirements=[],
        next_steps=[],
        sufficient_knowledge_found=False,
        escalation_recommended=True,
        escalation_guidance=None,
        citations=list(citations or []),
        sources=[],
    )

    # Do not rewrite already-approved direct-IT requests as manager-approval requests,
    # and never apply manager-approval rewrites to technical malfunctions.
    if _is_already_approved_software_request(service_request=candidate_sr):
        app_name = extract_requested_software_name(cleaned_query)
        target_label = app_name or "the approved software"
        req_info = dedupe_clean_strings(
            [
                f"Software name ({app_name})" if app_name else "Software name",
                "Target device / device ID",
                *candidate_sr.required_information,
            ]
        )
        approvals = dedupe_clean_strings(
            [
                "Already approved / catalog-cleared — no additional manager approval required",
                *candidate_sr.approval_requirements,
            ]
        )
        steps = candidate_sr.next_steps or [
            "1. Provide software name and target device / device ID.",
            "2. Request is routed directly to the IT support team for installation.",
        ]
        summary = (
            f"Your request to install {target_label} is already approved and will be routed directly to "
            "the IT support team for installation without requesting another manager approval."
        )
        return candidate_sr.model_copy(
            update={
                "request_category": (
                    "software_installation"
                    if candidate_sr.request_category == "unsupported_request"
                    else candidate_sr.request_category
                ),
                "summary": summary,
                "required_information": req_info,
                "approval_requirements": approvals,
                "next_steps": steps,
                "escalation_recommended": True,
                "escalation_guidance": "Routed directly to IT Support for installation.",
            }
        )

    if not service_request_requires_manager_approval(service_request=candidate_sr):
        return sr_result

    app_name = extract_requested_software_name(cleaned_query)
    is_license_purchase = any(
        word in cleaned_query.lower()
        for word in ("purchase", "buy", "procure", "procurement", "license")
    )
    resolved_category = candidate_sr.request_category
    if not resolved_category or resolved_category in ("unsupported_request", "general_service_request"):
        resolved_category = "software_license" if is_license_purchase else "software_installation"

    is_software_flow = resolved_category in ("software_installation", "software_license") or bool(
        app_name
    ) or any(
        word in cleaned_query.lower()
        for word in ("install", "installed", "software", "license", "purchase")
    )
    if not is_software_flow:
        return sr_result

    target_label = app_name or "the requested software"
    req_info = dedupe_clean_strings(
        [
            f"Software name ({app_name})" if app_name else "Software name",
            "Target device / device ID",
            "Business purpose",
            *candidate_sr.required_information,
        ]
    )
    approvals = dedupe_clean_strings(
        [
            "Manager / business authorization required before IT fulfillment",
            *candidate_sr.approval_requirements,
        ]
    )
    steps = [
        "1. Provide software name, target device / device ID, and business purpose.",
        "2. Manager approval request is sent to the configured manager(s) for business authorization.",
        "3. Once approved, ticket status updates to Approved – Awaiting IT Action for IT fulfillment.",
    ]

    missing_tech_note = ""
    if (
        sr_result is None
        or not sr_result.sufficient_knowledge_found
        or sr_result.request_category == "unsupported_request"
    ):
        missing_tech_note = (
            " Note: while the knowledge base does not contain an application-specific technical "
            "installation guide, the service request and manager approval workflow below applies."
        )
    elif candidate_sr.citations:
        missing_tech_note = f" ({candidate_sr.citations[0]})"

    action_phrase = (
        f"procure a license for {target_label}"
        if is_license_purchase
        else f"install {target_label}"
    )
    summary = (
        f"Your request to {action_phrase} is a new software service request that requires "
        "manager/business approval before IT fulfillment. Please make sure the software name, "
        f"target device, and business purpose are provided.{missing_tech_note}"
    )
    return candidate_sr.model_copy(
        update={
            "request_category": resolved_category,
            "summary": summary,
            "required_information": req_info,
            "approval_requirements": approvals,
            "next_steps": steps,
            "escalation_recommended": True,
            "escalation_guidance": "Manager/business authorization is required before IT fulfillment proceeds.",
        }
    )


def _format_escalation_answer(
    *,
    base_answer: str,
    escalation_result,
) -> str:
    """Append verified escalation and ticket status without inventing details."""
    ticket = escalation_result.ticket
    reason_lower = (escalation_result.escalation_reason or "").lower()
    if ticket.ticket_status == "created" and ticket.ticket_id:
        if escalation_result.priority == "P4" and "already-approved software" in reason_lower:
            ticket_note = (
                f"Service Request Ticket Created: {ticket.ticket_id} (Priority: P4). "
                "Routed directly to IT Support for fulfillment."
            )
        elif escalation_result.priority == "P4" and "manager approval" in reason_lower:
            ticket_note = (
                f"Service Request Ticket Created: {ticket.ticket_id} (Priority: P4). "
                "Workflow: Manager Approval required before IT fulfillment."
            )
        else:
            ticket_note = f"Escalation Ticket Created: {ticket.ticket_id} (Priority: {escalation_result.priority or 'Unassigned'})."
    elif ticket.ticket_status == "recommended_only":
        ticket_note = (
            f"Escalation Recommended (Priority: {escalation_result.priority or 'Unassigned'}). "
            "No support ticket was created because automatic ticket creation is disabled."
        )
    else:
        ticket_note = "Escalation not required."

    parts = [p for p in (base_answer, escalation_result.structured_summary, ticket_note) if p]
    return "\n\n".join(parts)


class HelpDeskOrchestrator:
    """Compiles and runs the LangGraph StateGraph over existing IntelliDesk AI agents."""

    def __init__(
        self,
        *,
        classification_agent: Optional[ClassificationAgent] = None,
        retrieval_agent: Optional[RetrievalAgent] = None,
        troubleshooting_agent: Optional[TroubleshootingAgent] = None,
        service_request_agent: Optional[ServiceRequestAgent] = None,
        feedback_agent: Optional[FeedbackAgent] = None,
        escalation_agent: Optional[EscalationAgent] = None,
    ) -> None:
        self.classification_agent = classification_agent or ClassificationAgent()
        self.retrieval_agent = retrieval_agent or RetrievalAgent()
        self.troubleshooting_agent = troubleshooting_agent or TroubleshootingAgent()
        self.service_request_agent = service_request_agent or ServiceRequestAgent()
        self.feedback_agent = feedback_agent or FeedbackAgent()
        self.escalation_agent = escalation_agent or EscalationAgent()

    def build_graph(self, db: Session):
        """Build and compile the StateGraph bound to the request-scoped SQLAlchemy session."""

        def resolve_context_node(state: HelpDeskState) -> HelpDeskState:
            conv_id = state.get("conversation_id")
            emp_id = state.get("employee_id")
            query = (state.get("query") or "").strip()
            feedback_input = state.get("feedback_input")

            try:
                if conv_id is not None:
                    conversation = db.get(Conversation, conv_id)
                    if conversation is None:
                        return {
                            "error": {
                                "code": 404,
                                "message": f"Conversation with id {conv_id} was not found.",
                                "stage": "resolve_context",
                            }
                        }
                    if emp_id is not None:
                        employee = db.get(Employee, emp_id)
                        if employee is None:
                            return {
                                "error": {
                                    "code": 404,
                                    "message": f"Employee with id {emp_id} was not found.",
                                    "stage": "resolve_context",
                                }
                            }
                        if conversation.employee_id != emp_id:
                            return {
                                "error": {
                                    "code": 422,
                                    "message": "Provided employee_id does not match the employee associated with this conversation.",
                                    "stage": "resolve_context",
                                }
                            }
                    else:
                        emp_id = conversation.employee_id

                elif emp_id is not None:
                    employee = db.get(Employee, emp_id)
                    if employee is None:
                        return {
                            "error": {
                                "code": 404,
                                "message": f"Employee with id {emp_id} was not found.",
                                "stage": "resolve_context",
                            }
                        }
                    title_source = query or (
                        feedback_input.comment if feedback_input and feedback_input.comment else "IT Support Session"
                    )
                    new_conv = Conversation(
                        employee_id=emp_id,
                        title=title_source[:255],
                        status="active",
                    )
                    db.add(new_conv)
                    db.flush()
                    conv_id = new_conv.id

                effective_issue = query
                if not effective_issue and conv_id is not None:
                    last_emp_msg = (
                        db.query(Message)
                        .filter(
                            Message.conversation_id == conv_id,
                            Message.sender_type == "employee",
                        )
                        .order_by(Message.id.desc())
                        .first()
                    )
                    if last_emp_msg and last_emp_msg.content.strip():
                        effective_issue = last_emp_msg.content.strip()

                if not effective_issue and feedback_input and feedback_input.comment:
                    effective_issue = feedback_input.comment.strip()
                if not effective_issue and feedback_input is not None:
                    effective_issue = "Follow-up on IT support interaction"

                return {
                    "resolved_conversation_id": conv_id,
                    "resolved_employee_id": emp_id,
                    "effective_issue": effective_issue,
                    "user_message_pending": query if (query and conv_id is not None and feedback_input is None) else None,
                    "persisted_message_ids": [],
                }
            except SQLAlchemyError as exc:
                db.rollback()
                logger.exception("Database error in resolve_context_node.")
                return {
                    "error": {
                        "code": 500,
                        "message": f"Database error while resolving context: {type(exc).__name__}",
                        "stage": "resolve_context",
                    }
                }

        def classify_node(state: HelpDeskState) -> HelpDeskState:
            try:
                cls_result = self.classification_agent.classify(state["effective_issue"])
                return {
                    "classification": cls_result,
                    "active_agent": "classification_agent",
                }
            except (ClassificationError, GroqServiceError) as exc:
                return {
                    "error": {
                        "code": exc.status_code,
                        "message": exc.message,
                        "stage": "classification",
                    }
                }

        def retrieve_node(state: HelpDeskState) -> HelpDeskState:
            classification = state.get("classification")
            intent = classification.intent if classification else "other"
            should_generate_answer = intent == "other"

            try:
                ret_result: RetrievalResponse = self.retrieval_agent.retrieve(
                    state["effective_issue"],
                    classification=classification,
                    top_k=state.get("top_k", 5),
                    relevance_threshold=state.get("relevance_threshold", 0.45),
                    generate_answer=should_generate_answer,
                )
            except (
                RetrievalError,
                EmbeddingServiceError,
                ChromaServiceError,
                GroqServiceError,
            ) as exc:
                return {
                    "error": {
                        "code": exc.status_code,
                        "message": exc.message,
                        "stage": "retrieval",
                    }
                }

            citations = dedupe_clean_strings(
                [f"{s.source_filename} (Page {s.page_number})" for s in ret_result.sources]
            )
            update: HelpDeskState = {
                "retrieval": ret_result,
                "active_agent": "retrieval_agent",
                "citations": citations,
                "out_of_scope": False,
                "clarification_needed": False,
            }
            if (
                not state.get("user_requested_human")
                and state.get("feedback_input") is None
                and is_ambiguous_software_account_query(state["effective_issue"])
            ):
                update["clarification_needed"] = True
                update["final_answer"] = build_ambiguous_software_account_clarification(
                    state["effective_issue"]
                )
                update["escalation_recommended"] = False
                update["needs_feedback"] = False
                return update
            if (
                not state.get("user_requested_human")
                and state.get("feedback_input") is None
                and is_incomplete_software_install_query(state["effective_issue"])
            ):
                clarification_msg = build_missing_software_details_clarification(
                    state["effective_issue"]
                )
                update["clarification_needed"] = True
                update["service_request"] = ServiceRequestResponse(
                    query=state["effective_issue"],
                    request_category="software_installation",
                    summary=clarification_msg,
                    required_information=[
                        "Software / application name",
                        "Target device / device ID",
                        "Business purpose",
                    ],
                    approval_requirements=[
                        "Manager / business authorization required before IT fulfillment"
                    ],
                    next_steps=[
                        "1. Specify the software or application name, target device, and business purpose.",
                        "2. Once provided, the request proceeds to manager approval before IT installation.",
                    ],
                    sufficient_knowledge_found=ret_result.sufficient_knowledge_found,
                    escalation_recommended=False,
                    escalation_guidance=(
                        "Please provide the missing software name and request details before ticket creation."
                    ),
                    citations=citations,
                    sources=ret_result.sources,
                )
                update["final_answer"] = clarification_msg
                update["escalation_recommended"] = False
                update["needs_feedback"] = False
                return update
            if should_generate_answer and ret_result.sufficient_knowledge_found:
                update["final_answer"] = ret_result.answer
                update["escalation_recommended"] = False
                update["needs_feedback"] = True
            elif (
                not ret_result.sufficient_knowledge_found
                and is_out_of_scope_non_it_query(
                    state["effective_issue"],
                    classification_intent=intent,
                    classification_reason=classification.reason if classification else None,
                    user_requested_human=bool(state.get("user_requested_human", False)),
                )
            ):
                update["out_of_scope"] = True
                update["final_answer"] = build_out_of_scope_response(state["effective_issue"])
                update["escalation_recommended"] = False
                update["needs_feedback"] = False
            return update

        def troubleshoot_node(state: HelpDeskState) -> HelpDeskState:
            try:
                ts_result = self.troubleshooting_agent.generate_troubleshooting_guide(
                    state["effective_issue"],
                    state["retrieval"],  # type: ignore[arg-type]
                )
            except (TroubleshootingError, GroqServiceError) as exc:
                return {
                    "error": {
                        "code": exc.status_code,
                        "message": exc.message,
                        "stage": "troubleshooting",
                    }
                }

            return {
                "troubleshooting": ts_result,
                "active_agent": "troubleshooting_agent",
                "final_answer": _format_troubleshoot_answer(ts_result),
                "citations": ts_result.citations,
                "escalation_recommended": ts_result.escalation_recommended,
                "needs_feedback": not ts_result.escalation_recommended,
            }

        def service_request_node(state: HelpDeskState) -> HelpDeskState:
            try:
                sr_result = self.service_request_agent.process_service_request(
                    state["effective_issue"],
                    state["retrieval"],  # type: ignore[arg-type]
                )
            except (ServiceRequestError, GroqServiceError) as exc:
                return {
                    "error": {
                        "code": exc.status_code,
                        "message": exc.message,
                        "stage": "service_request",
                    }
                }

            sr_result = _align_software_service_request(
                query=state["effective_issue"],
                sr_result=sr_result,
                citations=sr_result.citations,
            ) or sr_result

            return {
                "service_request": sr_result,
                "active_agent": "service_request_agent",
                "final_answer": _format_service_request_answer(sr_result),
                "citations": sr_result.citations,
                "escalation_recommended": sr_result.escalation_recommended,
                "needs_feedback": not sr_result.escalation_recommended,
            }

        def feedback_node(state: HelpDeskState) -> HelpDeskState:
            raw_fb = state["feedback_input"]
            assert raw_fb is not None
            fb_req = FeedbackRequest(
                conversation_id=state.get("resolved_conversation_id"),
                employee_id=state.get("resolved_employee_id"),
                resolution_status=raw_fb.resolution_status,
                rating=raw_fb.rating,
                comment=raw_fb.comment,
            )
            try:
                fb_result = self.feedback_agent.submit_feedback(db, fb_req, commit=False)
            except FeedbackError as exc:
                db.rollback()
                return {
                    "error": {
                        "code": exc.status_code,
                        "message": exc.message,
                        "stage": "feedback",
                    }
                }
            except SQLAlchemyError as exc:
                db.rollback()
                logger.exception("Database error while staging feedback.")
                return {
                    "error": {
                        "code": 500,
                        "message": f"Database error while saving feedback: {type(exc).__name__}",
                        "stage": "feedback",
                    }
                }

            return {
                "feedback_result": fb_result,
                "active_agent": "feedback_agent",
                "final_answer": f"{fb_result.confirmation_message}\n\n{fb_result.follow_up_action}",
                "escalation_recommended": fb_result.escalation_needed,
                "needs_feedback": False,
            }

        def escalate_node(state: HelpDeskState) -> HelpDeskState:
            fb_result = state.get("feedback_result")
            ts_result = state.get("troubleshooting")
            sr_result = state.get("service_request")
            ret_result = state.get("retrieval")

            effective_intent = state.get("classification_intent")
            cls_result = state.get("classification")
            if cls_result is not None and cls_result.intent:
                effective_intent = cls_result.intent

            if (
                sr_result is None
                and ts_result is None
                and state.get("service_request_category")
                in (None, "", "software_installation", "software_license", "unsupported_request")
                and effective_intent in (None, "service_request", "other")
            ):
                inferred_sr = _align_software_service_request(
                    query=state["effective_issue"],
                    sr_result=None,
                    citations=list(state.get("citations") or []),
                )
                if inferred_sr is not None:
                    sr_result = inferred_sr

            resolution_status = None
            if fb_result is not None:
                resolution_status = fb_result.feedback.resolution_status
            elif ts_result is not None and ts_result.escalation_recommended:
                resolution_status = "unresolved"
            elif ret_result is not None and not ret_result.sufficient_knowledge_found:
                resolution_status = "unresolved"

            attempted_steps = list(state.get("attempted_steps") or [])
            if not attempted_steps and ts_result is not None and ts_result.steps:
                attempted_steps = ts_result.steps

            effective_sr_category = (
                sr_result.request_category
                if sr_result is not None
                else state.get("service_request_category")
            )
            effective_approval_reqs = (
                list(sr_result.approval_requirements)
                if sr_result is not None
                else list(state.get("approval_requirements") or [])
            )

            citations = list(state.get("citations") or [])
            esc_req = EscalationRequest(
                issue=state["effective_issue"],
                source_agent=(
                    "service_request_agent"
                    if sr_result is not None and state.get("active_agent") == "retrieval_agent"
                    else (state.get("active_agent") or "orchestrator")
                ),
                resolution_status=resolution_status,
                feedback_id=fb_result.feedback.id if fb_result is not None else None,
                attempted_steps=attempted_steps,
                unresolved_symptoms=state.get("unresolved_symptoms"),
                citations=citations,
                conversation_id=state.get("resolved_conversation_id"),
                employee_id=state.get("resolved_employee_id"),
                user_requested_human=bool(state.get("user_requested_human", False)),
                failed_attempts=int(state.get("failed_attempts", 0)),
                create_ticket=bool(state.get("create_ticket", True)),
                classification_intent=(
                    "service_request"
                    if sr_result is not None
                    else effective_intent
                ),
                classification_reason=cls_result.reason if cls_result is not None else None,
                service_request_category=effective_sr_category,
                approval_requirements=effective_approval_reqs,
            )

            try:
                esc_result = self.escalation_agent.evaluate_and_escalate(
                    db,
                    esc_req,
                    commit=False,
                )
            except (
                EscalationError,
                ChromaServiceError,
                EmbeddingServiceError,
                GroqServiceError,
            ) as exc:
                db.rollback()
                return {
                    "error": {
                        "code": exc.status_code,
                        "message": exc.message,
                        "stage": "escalation",
                    }
                }
            except SQLAlchemyError as exc:
                db.rollback()
                logger.exception("Database error while staging escalation ticket.")
                return {
                    "error": {
                        "code": 500,
                        "message": f"Database error during escalation: {type(exc).__name__}",
                        "stage": "escalation",
                    }
                }

            base_answer = (
                fb_result.confirmation_message
                if fb_result is not None
                else (
                    _format_service_request_answer(sr_result)
                    if sr_result is not None
                    else (state.get("final_answer") or "")
                )
            )
            combined_answer = _format_escalation_answer(
                base_answer=base_answer,
                escalation_result=esc_result,
            )
            escalate_update: HelpDeskState = {
                "escalation_result": esc_result,
                "active_agent": "escalation_agent",
                "final_answer": combined_answer,
                "citations": esc_result.support_package.citations,
                "escalation_recommended": esc_result.escalation_recommended,
                "needs_feedback": False,
            }
            if sr_result is not None:
                escalate_update["service_request"] = sr_result
            return escalate_update

        def persist_turn_node(state: HelpDeskState) -> HelpDeskState:
            if state.get("error"):
                db.rollback()
                return {}

            assistant_msg_text = (state.get("final_answer") or "").strip()
            if not assistant_msg_text:
                db.rollback()
                return {
                    "error": {
                        "code": 500,
                        "message": "Workflow completed without generating a valid assistant response.",
                        "stage": "persist_turn",
                    }
                }

            conv_id = state.get("resolved_conversation_id")
            user_msg_text = state.get("user_message_pending")

            try:
                created_ids: list[int] = []
                if conv_id is not None:
                    if user_msg_text:
                        user_msg = Message(
                            conversation_id=conv_id,
                            sender_type="employee",
                            content=user_msg_text,
                        )
                        db.add(user_msg)
                        db.flush()
                        created_ids.append(user_msg.id)

                    assistant_msg = Message(
                        conversation_id=conv_id,
                        sender_type="assistant",
                        content=assistant_msg_text,
                    )
                    db.add(assistant_msg)
                    db.flush()
                    created_ids.append(assistant_msg.id)

                db.commit()
                return {
                    "persisted_message_ids": created_ids,
                    "user_message_pending": None,
                }
            except SQLAlchemyError as exc:
                db.rollback()
                logger.exception("Failed to persist conversation turn.")
                return {
                    "error": {
                        "code": 500,
                        "message": f"Failed to persist conversation turn: {type(exc).__name__}",
                        "stage": "persist_turn",
                    }
                }

        def route_after_context(state: HelpDeskState) -> str:
            if state.get("error"):
                return END
            if state.get("feedback_input") is not None:
                return "feedback"
            # Route critical security/safety P1 incidents & explicit human requests before retrieval/troubleshooting.
            if state.get("user_requested_human") or is_critical_p1_incident(state.get("effective_issue", "")):
                return "escalate"
            return "classify"

        def route_after_classify(state: HelpDeskState) -> str:
            if state.get("error"):
                return END
            return "retrieve"

        def route_after_retrieve(state: HelpDeskState) -> str:
            if state.get("error"):
                return END
            if state.get("out_of_scope") or state.get("clarification_needed"):
                return "persist_turn"
            ret = state.get("retrieval")
            if ret is None or not ret.sufficient_knowledge_found:
                return "escalate"
            cls = state.get("classification")
            intent = cls.intent if cls else "other"
            if intent == "technical_issue":
                return "troubleshoot"
            if intent == "service_request":
                return "service_request"
            return "persist_turn"

        def route_after_domain_agent(state: HelpDeskState) -> str:
            if state.get("error"):
                return END
            if state.get("escalation_recommended"):
                return "escalate"
            return "persist_turn"

        def route_after_feedback(state: HelpDeskState) -> str:
            if state.get("error"):
                return END
            if state.get("escalation_recommended") or state.get("user_requested_human"):
                return "escalate"
            return "persist_turn"

        def route_after_escalate(state: HelpDeskState) -> str:
            if state.get("error"):
                return END
            return "persist_turn"

        graph = StateGraph(HelpDeskState)
        graph.add_node("resolve_context", resolve_context_node)
        graph.add_node("classify", classify_node)
        graph.add_node("retrieve", retrieve_node)
        graph.add_node("troubleshoot", troubleshoot_node)
        graph.add_node("service_request", service_request_node)
        graph.add_node("feedback", feedback_node)
        graph.add_node("escalate", escalate_node)
        graph.add_node("persist_turn", persist_turn_node)

        graph.add_edge(START, "resolve_context")
        graph.add_conditional_edges(
            "resolve_context",
            route_after_context,
            {
                "feedback": "feedback",
                "escalate": "escalate",
                "classify": "classify",
                END: END,
            },
        )
        graph.add_conditional_edges(
            "classify",
            route_after_classify,
            {"retrieve": "retrieve", END: END},
        )
        graph.add_conditional_edges(
            "retrieve",
            route_after_retrieve,
            {
                "escalate": "escalate",
                "troubleshoot": "troubleshoot",
                "service_request": "service_request",
                "persist_turn": "persist_turn",
                END: END,
            },
        )
        graph.add_conditional_edges(
            "troubleshoot",
            route_after_domain_agent,
            {"escalate": "escalate", "persist_turn": "persist_turn", END: END},
        )
        graph.add_conditional_edges(
            "service_request",
            route_after_domain_agent,
            {"escalate": "escalate", "persist_turn": "persist_turn", END: END},
        )
        graph.add_conditional_edges(
            "feedback",
            route_after_feedback,
            {"escalate": "escalate", "persist_turn": "persist_turn", END: END},
        )
        graph.add_conditional_edges(
            "escalate",
            route_after_escalate,
            {"persist_turn": "persist_turn", END: END},
        )
        graph.add_edge("persist_turn", END)

        return graph.compile()

    def run(self, db: Session, initial_state: HelpDeskState) -> HelpDeskState:
        """Execute the compiled LangGraph workflow and surface structured errors safely."""
        compiled = self.build_graph(db)
        try:
            final_state: HelpDeskState = compiled.invoke(initial_state)
        except Exception:
            db.rollback()
            raise

        err = final_state.get("error")
        if err:
            db.rollback()
            raise OrchestrationError(
                message=str(err.get("message") or "Orchestration failed."),
                status_code=int(err.get("code") or 500),
                stage=str(err.get("stage") or "orchestration"),
            )

        if not (final_state.get("final_answer") or "").strip():
            db.rollback()
            raise OrchestrationError(
                message="Assistant workflow failed to produce a valid response.",
                status_code=500,
                stage="orchestration",
            )
        return final_state
