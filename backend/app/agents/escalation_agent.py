"""Escalation Agent for deterministic policy evaluation and support handoff."""

from dataclasses import dataclass
import json
import logging
import re
from typing import Optional
import uuid

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.agents.utils import (
    SOFTWARE_INSTALL_INTENT_RE,
    SOFTWARE_MALFUNCTION_INTENT_RE,
    dedupe_clean_strings,
    is_ambiguous_software_account_query,
    is_incomplete_software_install_query,
    is_out_of_scope_non_it_query,
)
from app.database.models import Conversation, Employee, EscalationTicket, Feedback
from app.schemas.escalation import (
    EscalationFeedbackInput,
    EscalationPriority,
    EscalationRequest,
    EscalationResponse,
    EscalationSupportPackage,
    EscalationTicketInfo,
)
from app.schemas.feedback import ResolutionStatus
from app.services.chroma_service import ChromaService, ChromaServiceError, get_chroma_service
from app.services.embedding_service import (
    EmbeddingService,
    EmbeddingServiceError,
    get_embedding_service,
)
from app.services.groq_service import GroqService, GroqServiceError, get_groq_service

logger = logging.getLogger("intellidesk.agents.escalation")

_THINK_BLOCK_RE = re.compile(r"<think>.*?</think>", flags=re.IGNORECASE | re.DOTALL)

_SAFETY_HAZARD_RE = re.compile(
    r"\b(smoke|fire|sparks?|burning smell|electrical hazard|swollen|swelling|"
    r"bulging battery|battery swelling)\b",
    re.IGNORECASE,
)
_SECURITY_INCIDENT_RE = re.compile(
    r"\b(phishing|malware|ransomware|virus|compromise|compromised|breach|"
    r"data disclosure|accidental disclosure|leaked|lost laptop|lost company laptop|"
    r"stolen laptop|stolen device|unexpected mfa|unauthorized login|"
    r"unauthorized access|suspicious email)\b",
    re.IGNORECASE,
)
_WIDESPREAD_SCOPE_RE = re.compile(
    r"\b(multiple users|several users|many users|entire team|whole team|"
    r"whole office|everyone|all users|company-wide|department-wide|widespread)\b",
    re.IGNORECASE,
)
_CRITICAL_OUTAGE_RE = re.compile(
    r"\b(critical|outage|completely down|system down|production down|service down|"
    r"all services unavailable)\b",
    re.IGNORECASE,
)
_SINGLE_USER_BLOCKING_RE = re.compile(
    r"\b(essential work|completely blocked|cannot work|unable to work|no workaround|"
    r"bitlocker|locked out of laptop|blue screen|won't boot|will not boot)\b",
    re.IGNORECASE,
)
_STRICT_SERVICE_REQUEST_RE = re.compile(
    r"\b(software installation request|new software installation|new laptop request|"
    r"software license request|software purchase request|new software purchase|"
    r"license purchase request|new license purchase|purchase new software|"
    r"purchase software license|software procurement|software access request|"
    r"vpn access request|shared folder access|printer access request|"
    r"equipment return|onboarding|offboarding|request a new laptop|"
    r"install new software|request software|already[- ]approved software|"
    r"pre[- ]approved software)\b",
    re.IGNORECASE,
)
_SERVICE_REQUEST_RE = re.compile(
    r"\b("
    r"software installation request|new software installation|new laptop request|"
    r"software license request|software purchase request|new software purchase|"
    r"license purchase request|new license purchase|software procurement|"
    r"vpn access request|shared folder access|printer access request|"
    r"equipment return|onboarding|offboarding|request a new laptop|"
    r"install new software|request software|need a new laptop|want a new laptop|"
    r"order a new laptop|replacement laptop|new hardware request|"
    r"(?:software|application|app|program|tool)\s+(?:installation|install|request)|"
    r"(?:new|another)\s+(?:software|application|app|program|tool|license)|"
    r"(?:need|want|would\s+like|require|request(?:ing)?)\s+(?:to\s+)?(?:install|reinstall|re-?install)|"
    r"(?:need|want|would\s+like|require|request(?:ing)?|get|have)\s+(?!already[- ]approved\b|pre[- ]approved\b)"
    r"(?!my\s+(?:laptop|printer|monitor|hardware|device)\b)"
    r"[a-z0-9][a-z0-9.+-]*(?:\s+[a-z0-9.+-]+){0,4}\s+(?:installed|reinstalled|re-?installed)|"
    r"not\s+(?:currently\s+|yet\s+)?installed|"
    r"(?:install|reinstall|re-?install)\s+(?!already[- ]approved\b|pre[- ]approved\b)"
    r"(?!my\s+(?:laptop|printer|monitor|hardware|device)\b)[a-z0-9._+-]+|"
    r"purchase\s+(?:a\s+|an\s+|new\s+)?(?:software|application|app|program|tool|license)|"
    r"buy\s+(?:a\s+|an\s+|new\s+)?(?:software|application|app|program|tool|license)|"
    r"procure\s+(?:a\s+|an\s+|new\s+)?(?:software|application|app|program|tool|license)|"
    r"need software license|request software license|"
    r"software access|already[- ]approved software|pre[- ]approved software|"
    r"need vpn access|request vpn access|need printer access|request printer access|"
    r"need shared folder access|request shared folder access"
    r")\b",
    re.IGNORECASE,
)
_TECHNICAL_FAULT_RE = SOFTWARE_MALFUNCTION_INTENT_RE
_HARDWARE_TECHNICAL_FAULT_RE = re.compile(
    r"\b(broken|crack|cracked|damaged|not charging|not printing|not connecting|"
    r"cannot connect|can't connect|unable to connect|keeps disconnecting|dropping|"
    r"blue screen|won't boot|will not boot|hardware failure)\b",
    re.IGNORECASE,
)
_NO_MANAGER_APPROVAL_REQ_RE = re.compile(
    r"\b(?:no\s+manager\s+approval(?:\s+(?:is\s+)?(?:needed|required))?|"
    r"without\s+manager\s+approval|does\s+not\s+require\s+manager\s+approval|"
    r"manager\s+approval\s+(?:is\s+)?not\s+required)\b",
    re.IGNORECASE,
)
_ALREADY_APPROVED_SOFTWARE_REQ_RE = re.compile(
    r"\b(?:already[- ]approved|pre[- ]approved|catalog[- ]approved|already\s+authorized|"
    r"already\s+has\s+(?:manager|license[- ]owner|catalog)\s+approval)\b",
    re.IGNORECASE,
)
_CATALOG_OR_OWNER_APPROVAL_REQ_RE = re.compile(
    r"\b(?:catalog(?:\s+or\s+license)?\s+approval|in\s+(?:the\s+)?approved\s+catalog|"
    r"approved\s+software\s+catalog|license[- ]owner\s+approval|"
    r"approval\s+(?:from|by)\s+(?:the\s+)?license\s+owner|license\s+owner|"
    r"local\s+team\s+approval|location\s+verification|folder\s+owner\s+approval)\b",
    re.IGNORECASE,
)
_MANAGER_APPROVAL_REQ_RE = re.compile(
    r"\b(?:line\s+)?manager(?:'s)?\s+approval\b|\bapproval\s+(?:from|by)\s+(?:your\s+|the\s+)?manager\b|"
    r"\bmanager\b.*\bapprov|\b(?:business|management|budget)\s+authorization\b",
    re.IGNORECASE,
)
_SOFTWARE_MANAGER_APPROVAL_REQ_RE = SOFTWARE_INSTALL_INTENT_RE
_ROUTINE_TECHNICAL_RE = re.compile(
    r"\b(wi-?fi|vpn|network|dns|ethernet|printer|printing|laptop|windows|linux|"
    r"ubuntu|password|account locked|mfa|software|app|crash|crashing|freeze|freezing|"
    r"slow|audio|monitor|keyboard|usb|disk|update|email|sync|not syncing|error|errors?|"
    r"cannot connect|not working|not charging|not printing|malfunction|activation|"
    r"failing|failed)\b",
    re.IGNORECASE,
)

ESCALATION_SUMMARY_SYSTEM_PROMPT = """You are preparing a concise handoff summary for a human IT Support technician in IntelliDesk AI.

Strict rules:
1. Summarize ONLY the facts explicitly provided below (original issue, unresolved symptoms, attempted steps, feedback, policy reference, and priority).
2. NEVER invent missing facts, device details, error codes, response times, SLAs, approval rules, or team names not present in the provided context.
3. Keep the summary concise (2-4 plain sentences), clear, and professional.
4. Do not claim a ticket was created unless told so; focus solely on summarizing the issue and escalation context."""


class EscalationError(Exception):
    """Base error raised during escalation processing."""

    def __init__(self, message: str, status_code: int = 500) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


class EscalationNotFoundError(EscalationError):
    """Raised when a referenced feedback, conversation, or employee does not exist."""

    def __init__(self, message: str) -> None:
        super().__init__(message=message, status_code=404)


class EscalationValidationError(EscalationError):
    """Raised when supplied associations conflict."""

    def __init__(self, message: str, status_code: int = 422) -> None:
        super().__init__(message=message, status_code=status_code)


class EscalationDatabaseError(EscalationError):
    """Raised when persisting an escalation ticket to SQLite fails."""

    def __init__(self, message: str = "Failed to store escalation ticket in the database.") -> None:
        super().__init__(message=message, status_code=500)


@dataclass(frozen=True)
class PolicyDecision:
    """Deterministic escalation decision grounded in 11_escalation_policies.pdf."""

    escalation_recommended: bool
    escalation_reason: str
    priority: Optional[EscalationPriority]
    policy_reference: Optional[str]


def is_critical_p1_incident(text: str) -> bool:
    """Return True if text matches documented P1 safety hazard, security, or critical outage rules."""
    if not text or not text.strip():
        return False
    return bool(
        _SAFETY_HAZARD_RE.search(text)
        or _SECURITY_INCIDENT_RE.search(text)
        or (_WIDESPREAD_SCOPE_RE.search(text) and _CRITICAL_OUTAGE_RE.search(text))
    )


def _evaluate_escalation_policy(
    *,
    issue: str,
    source_agent: str,
    resolution_status: Optional[ResolutionStatus],
    unresolved_symptoms: Optional[str],
    attempted_steps: list[str],
    failed_attempts: int,
    user_requested_human: bool,
    feedback: Optional[EscalationFeedbackInput],
    classification_intent: Optional[str] = None,
    classification_reason: Optional[str] = None,
    service_request_category: Optional[str] = None,
    approval_requirements: Optional[list[str]] = None,
) -> PolicyDecision:
    """Deterministically evaluate escalation need and priority from documented policies."""
    feedback_comment = feedback.comment if feedback and feedback.comment else ""
    combined = f"{issue} {unresolved_symptoms or ''} {feedback_comment}".strip()
    feedback_flagged = bool(feedback and feedback.escalation_needed)
    is_unresolved = resolution_status in ("unresolved", "partially_resolved")

    # 1. P1 triggers: physical safety hazard, critical security incident, critical widespread outage.
    if _SAFETY_HAZARD_RE.search(combined):
        return PolicyDecision(
            escalation_recommended=True,
            escalation_reason=(
                "Physical safety hazard indicators detected; immediate escalation to IT "
                "and emergency safety procedures apply."
            ),
            priority="P1",
            policy_reference="KB-ESCALATION-008 (11_escalation_policies.pdf, Page 2)",
        )

    if _SECURITY_INCIDENT_RE.search(combined):
        return PolicyDecision(
            escalation_recommended=True,
            escalation_reason=(
                "Potential critical security incident, compromise, disclosure, or lost "
                "device detected; immediate Security escalation applies without retry loops."
            ),
            priority="P1",
            policy_reference="KB-ESCALATION-001 (11_escalation_policies.pdf, Page 1)",
        )

    if _WIDESPREAD_SCOPE_RE.search(combined) and _CRITICAL_OUTAGE_RE.search(combined):
        return PolicyDecision(
            escalation_recommended=True,
            escalation_reason=(
                "Critical outage affecting multiple users or critical services detected."
            ),
            priority="P1",
            policy_reference="KB-ESCALATION-002 (11_escalation_policies.pdf, Page 1)",
        )

    # 2. P2 triggers: non-critical widespread outage or single-user blocking issue without workaround.
    if _WIDESPREAD_SCOPE_RE.search(combined):
        return PolicyDecision(
            escalation_recommended=True,
            escalation_reason=(
                "Widespread issue affecting multiple users detected; escalation to the "
                "responsible IT team applies."
            ),
            priority="P2",
            policy_reference="KB-ESCALATION-002 (11_escalation_policies.pdf, Page 1)",
        )

    if _SINGLE_USER_BLOCKING_RE.search(combined):
        return PolicyDecision(
            escalation_recommended=True,
            escalation_reason=(
                "Single-user issue blocking essential work without a workaround detected."
            ),
            priority="P2",
            policy_reference="KB-ESCALATION-003 (11_escalation_policies.pdf, Page 1)",
        )

    # 3. Resolved with no human request and no feedback escalation flag -> no escalation needed.
    if resolution_status == "resolved" and not user_requested_human and not feedback_flagged:
        return PolicyDecision(
            escalation_recommended=False,
            escalation_reason="Issue is marked as resolved and no escalation criteria apply.",
            priority=None,
            policy_reference=None,
        )

    # 3b. Ambiguous or incomplete software/account requests ask for details before creating tickets.
    if not user_requested_human and not feedback_flagged and is_ambiguous_software_account_query(issue):
        return PolicyDecision(
            escalation_recommended=False,
            escalation_reason=(
                "Request is ambiguous between account setup/access and software installation; "
                "clarification requested before creating a ticket."
            ),
            priority=None,
            policy_reference=None,
        )

    if not user_requested_human and not feedback_flagged and is_incomplete_software_install_query(issue):
        return PolicyDecision(
            escalation_recommended=False,
            escalation_reason=(
                "Software installation request is missing the required software name; "
                "details are being collected before creating a manager-approval ticket."
            ),
            priority=None,
            policy_reference=None,
        )

    # 4. P4 routine service request.
    cleaned_approval_reqs = [
        item.strip()
        for item in (approval_requirements or [])
        if isinstance(item, str) and item.strip()
    ]
    is_explicit_service_request = (
        source_agent == "service_request_agent"
        or (classification_intent or "").strip().lower() == "service_request"
        or bool((service_request_category or "").strip())
        or len(cleaned_approval_reqs) > 0
    )
    has_technical_fault = bool(
        _TECHNICAL_FAULT_RE.search(issue) or _HARDWARE_TECHNICAL_FAULT_RE.search(issue)
    )
    matches_service_request_phrase = bool(
        _STRICT_SERVICE_REQUEST_RE.search(combined)
        or (_SERVICE_REQUEST_RE.search(combined) and not has_technical_fault)
    )
    if (is_explicit_service_request or matches_service_request_phrase) and not (
        not is_explicit_service_request and has_technical_fault
    ):
        reqs_joined = " ".join(cleaned_approval_reqs)
        combined_sr = f"{reqs_joined} {combined}".strip()
        sr_cat_norm = (service_request_category or "").strip().lower()
        is_software_sr = sr_cat_norm in ("software_installation", "software_license") or bool(
            _SOFTWARE_MANAGER_APPROVAL_REQ_RE.search(combined_sr)
        )
        if _ALREADY_APPROVED_SOFTWARE_REQ_RE.search(combined_sr):
            requires_mgr = False
            reason = (
                "Already-approved software installation request routed directly to IT for fulfillment."
            )
        elif _NO_MANAGER_APPROVAL_REQ_RE.search(combined_sr):
            requires_mgr = False
            reason = "Routine IT service request requiring details collection and fulfillment."
        elif any(_MANAGER_APPROVAL_REQ_RE.search(req) for req in cleaned_approval_reqs):
            requires_mgr = True
            reason = "Routine IT service request requiring details collection and manager approval."
        elif is_software_sr:
            # Universal rule: EVERY genuine new/reinstall software installation or license request requires manager approval.
            requires_mgr = True
            reason = (
                "Software installation or license request requiring business authorization and manager approval "
                "before IT fulfillment."
            )
        elif _CATALOG_OR_OWNER_APPROVAL_REQ_RE.search(reqs_joined):
            requires_mgr = False
            reason = "Routine IT service request requiring catalog or owner approval."
        else:
            requires_mgr = False
            reason = "Routine IT service request requiring details collection and approval."
        return PolicyDecision(
            escalation_recommended=True,
            escalation_reason=reason,
            priority="P4",
            policy_reference="KB-ESCALATION-005 (11_escalation_policies.pdf, Pages 1-2)",
        )

    # 5. P3 routine technical issue meeting documented escalation criteria.
    is_technical = source_agent == "troubleshooting_agent" or bool(
        _ROUTINE_TECHNICAL_RE.search(combined) or _TECHNICAL_FAULT_RE.search(combined)
    )
    meets_routine_threshold = (
        failed_attempts >= 3
        or (len(attempted_steps) >= 3 and (is_unresolved or feedback_flagged))
        or (
            source_agent == "troubleshooting_agent"
            and (is_unresolved or feedback_flagged or len(attempted_steps) > 0)
        )
    )
    if is_technical and meets_routine_threshold:
        return PolicyDecision(
            escalation_recommended=True,
            escalation_reason=(
                "Routine technical issue remains unresolved after documented troubleshooting "
                "attempts or meets routine escalation criteria."
            ),
            priority="P3",
            policy_reference="KB-ESCALATION-004 (11_escalation_policies.pdf, Page 1)",
        )

    # 6. Explicit user request for human technician (KB-ESCALATION-007) — priority None unless matched above.
    if user_requested_human:
        return PolicyDecision(
            escalation_recommended=True,
            escalation_reason=(
                "Employee explicitly requested human IT technician support; do not force "
                "further automated retries."
            ),
            priority=None,
            policy_reference="KB-ESCALATION-007 (11_escalation_policies.pdf, Page 2)",
        )

    # 7. Insufficient knowledge from retrieval (KB-ESCALATION-006), guarded against non-IT queries.
    if source_agent == "retrieval_agent":
        if is_out_of_scope_non_it_query(
            issue,
            classification_intent=classification_intent,
            classification_reason=classification_reason,
            user_requested_human=user_requested_human,
        ):
            return PolicyDecision(
                escalation_recommended=False,
                escalation_reason=(
                    "Query appears outside enterprise IT support scope; no escalation ticket is required."
                ),
                priority=None,
                policy_reference=None,
            )
        return PolicyDecision(
            escalation_recommended=True,
            escalation_reason=(
                "Insufficient relevant knowledge-base documentation was available to resolve "
                "the issue safely."
            ),
            priority=None,
            policy_reference="KB-ESCALATION-006 (11_escalation_policies.pdf, Page 2)",
        )

    # 8. Unresolved or feedback-flagged issue without enough technical/policy context to assign P1-P4.
    if is_unresolved or feedback_flagged:
        reason = (
            feedback.escalation_reason
            if feedback and feedback.escalation_reason
            else "Issue remains unresolved or flagged for escalation follow-up, but available context does not establish a specific P1-P4 priority."
        )
        return PolicyDecision(
            escalation_recommended=True,
            escalation_reason=reason,
            priority=None,
            policy_reference=None,
        )

    return PolicyDecision(
        escalation_recommended=False,
        escalation_reason=(
            "Issue does not currently meet documented escalation criteria (no hazard, "
            "blocking outage, unresolved flag, human request, or 3 failed attempts)."
        ),
        priority=None,
        policy_reference="KB-ESCALATION-004 (11_escalation_policies.pdf, Page 1)",
    )


def _identify_missing_information(
    *,
    payload: EscalationRequest,
    effective_resolution: Optional[ResolutionStatus],
    priority: Optional[EscalationPriority],
    policy_reference: Optional[str],
) -> list[str]:
    """Identify helpful handoff details missing from the request without inventing facts."""
    missing: list[str] = []
    combined = f"{payload.issue} {payload.unresolved_symptoms or ''}".lower()

    if effective_resolution is None:
        missing.append("Current resolution status (resolved, partially_resolved, or unresolved)")
    if not payload.unresolved_symptoms:
        missing.append("Specific unresolved symptoms or exact error messages")
    if not payload.attempted_steps and payload.failed_attempts == 0 and priority != "P1":
        missing.append("Troubleshooting steps already attempted (if any)")
    if policy_reference and "KB-ESCALATION-002" in policy_reference:
        missing.append("Outage start time and exact scope of affected users or services")
    if (
        policy_reference
        and ("KB-ESCALATION-001" in policy_reference or "KB-ESCALATION-005" in policy_reference)
        and "device" not in combined
        and "asset" not in combined
    ):
        missing.append("Device or asset ID (if applicable)")

    return missing


class EscalationAgent:
    """Modular Escalation Agent grounded in 11_escalation_policies.pdf and SQLite."""

    def __init__(
        self,
        embedding_service: Optional[EmbeddingService] = None,
        chroma_service: Optional[ChromaService] = None,
        groq_service: Optional[GroqService] = None,
    ) -> None:
        self._embedding_service = embedding_service or get_embedding_service()
        self._chroma_service = chroma_service or get_chroma_service()
        self._groq_service = groq_service or get_groq_service()

    def _retrieve_policy_citations(self, query_text: str) -> list[str]:
        """Retrieve relevant policy citations from 11_escalation_policies.pdf in ChromaDB."""
        vec = self._embedding_service.embed_text(query_text)
        hits = self._chroma_service.similarity_search(
            vec,
            top_k=3,
            where={"source_filename": "11_escalation_policies.pdf"},
        )

        citations: list[str] = []
        for hit in hits:
            if float(hit.get("similarity_score", 0.0)) < 0.35:
                continue
            meta = hit.get("metadata") or {}
            fname = meta.get("source_filename")
            page = meta.get("page_number")
            if fname and page is not None:
                citations.append(f"{fname} (Page {page})")
        return citations

    @staticmethod
    def _resolve_context_records(
        db: Session,
        payload: EscalationRequest,
    ) -> tuple[
        Optional[int],
        Optional[int],
        Optional[int],
        Optional[EscalationFeedbackInput],
        Optional[ResolutionStatus],
    ]:
        """Verify feedback, conversation, and employee associations in SQLite."""
        inline_fb_id = payload.feedback.feedback_id if payload.feedback else None
        if (
            payload.feedback_id is not None
            and inline_fb_id is not None
            and payload.feedback_id != inline_fb_id
        ):
            raise EscalationValidationError(
                "Conflicting feedback_id values provided in request and feedback payload."
            )

        target_feedback_id = payload.feedback_id or inline_fb_id
        resolved_conversation_id = payload.conversation_id
        resolved_employee_id = payload.employee_id
        merged_feedback = payload.feedback
        effective_resolution = payload.resolution_status

        if target_feedback_id is not None:
            fb_row = db.get(Feedback, target_feedback_id)
            if fb_row is None:
                raise EscalationNotFoundError(
                    f"Feedback with id {target_feedback_id} was not found."
                )

            if (
                resolved_conversation_id is not None
                and fb_row.conversation_id is not None
                and resolved_conversation_id != fb_row.conversation_id
            ):
                raise EscalationValidationError(
                    "Provided conversation_id does not match the referenced feedback record."
                )
            if (
                resolved_employee_id is not None
                and fb_row.employee_id is not None
                and resolved_employee_id != fb_row.employee_id
            ):
                raise EscalationValidationError(
                    "Provided employee_id does not match the referenced feedback record."
                )

            if resolved_conversation_id is None:
                resolved_conversation_id = fb_row.conversation_id
            if resolved_employee_id is None:
                resolved_employee_id = fb_row.employee_id

            merged_feedback = EscalationFeedbackInput(
                feedback_id=fb_row.id,
                resolution_status=fb_row.resolution_status,  # type: ignore[arg-type]
                rating=fb_row.rating,
                comment=fb_row.comment,
                escalation_needed=fb_row.escalation_needed,
                escalation_reason=fb_row.escalation_reason,
            )
            if effective_resolution is None:
                effective_resolution = fb_row.resolution_status  # type: ignore[assignment]

        if effective_resolution is None and merged_feedback and merged_feedback.resolution_status:
            effective_resolution = merged_feedback.resolution_status

        if resolved_conversation_id is not None:
            conversation = db.get(Conversation, resolved_conversation_id)
            if conversation is None:
                raise EscalationNotFoundError(
                    f"Conversation with id {resolved_conversation_id} was not found."
                )

            if resolved_employee_id is not None:
                employee = db.get(Employee, resolved_employee_id)
                if employee is None:
                    raise EscalationNotFoundError(
                        f"Employee with id {resolved_employee_id} was not found."
                    )
                if conversation.employee_id != resolved_employee_id:
                    raise EscalationValidationError(
                        "Provided employee_id does not match the employee associated with this conversation."
                    )
            else:
                resolved_employee_id = conversation.employee_id

        elif resolved_employee_id is not None:
            employee = db.get(Employee, resolved_employee_id)
            if employee is None:
                raise EscalationNotFoundError(
                    f"Employee with id {resolved_employee_id} was not found."
                )

        return (
            resolved_conversation_id,
            resolved_employee_id,
            target_feedback_id,
            merged_feedback,
            effective_resolution,
        )

    @staticmethod
    def _fallback_summary(
        *,
        payload: EscalationRequest,
        decision: PolicyDecision,
        effective_resolution: Optional[ResolutionStatus],
        merged_feedback: Optional[EscalationFeedbackInput],
    ) -> str:
        """Build a concise deterministic summary without LLM assistance."""
        parts = [f"Employee issue: {payload.issue.strip()}"]
        if effective_resolution:
            parts.append(f"Resolution status: {effective_resolution}.")
        if payload.unresolved_symptoms:
            parts.append(f"Unresolved symptoms: {payload.unresolved_symptoms.strip()}")
        if payload.attempted_steps:
            parts.append(f"Attempted steps ({len(payload.attempted_steps)}): {'; '.join(payload.attempted_steps)}")
        if merged_feedback and merged_feedback.comment:
            parts.append(f"Employee feedback comment: {merged_feedback.comment}")
        if decision.escalation_recommended:
            priority_text = f"Priority {decision.priority}" if decision.priority else "Priority unassigned"
            parts.append(f"Escalation recommended ({priority_text}): {decision.escalation_reason}")
        else:
            parts.append(f"Escalation not required: {decision.escalation_reason}")
        return " ".join(parts)

    def _generate_summary(
        self,
        *,
        payload: EscalationRequest,
        decision: PolicyDecision,
        effective_resolution: Optional[ResolutionStatus],
        merged_feedback: Optional[EscalationFeedbackInput],
        all_citations: list[str],
    ) -> str:
        """Generate a concise handoff summary via Groq without overriding policy decisions."""
        fact_lines = [
            f"- Original issue: {payload.issue}",
            f"- Source agent: {payload.source_agent}",
            f"- Resolution status: {effective_resolution or 'not specified'}",
            f"- Escalation recommended: {decision.escalation_recommended}",
            f"- Policy-based priority: {decision.priority or 'None (insufficient policy evidence)'}",
            f"- Policy reference: {decision.policy_reference or 'None'}",
            f"- Escalation reason: {decision.escalation_reason}",
            f"- Unresolved symptoms: {payload.unresolved_symptoms or 'not specified'}",
            f"- Attempted steps: {payload.attempted_steps or 'none reported'}",
            f"- Citations: {all_citations or 'none'}",
        ]
        if merged_feedback is not None:
            fact_lines.append(
                f"- Feedback: status={merged_feedback.resolution_status}, "
                f"rating={merged_feedback.rating}, comment={merged_feedback.comment!r}"
            )

        prompt = (
            "Summarize the following verified IT support facts for a human IT support technician.\n"
            + "\n".join(fact_lines)
        )

        try:
            result = self._groq_service.generate_response(
                prompt,
                system_prompt=ESCALATION_SUMMARY_SYSTEM_PROMPT,
                temperature=0.0,
                max_tokens=280,
            )
            cleaned = _THINK_BLOCK_RE.sub("", result.content).strip()
            if cleaned:
                return " ".join(cleaned.split()).strip()
        except GroqServiceError as exc:
            logger.warning("Groq summary generation failed (%s); using deterministic summary.", exc.message)

        return self._fallback_summary(
            payload=payload,
            decision=decision,
            effective_resolution=effective_resolution,
            merged_feedback=merged_feedback,
        )

    def evaluate_and_escalate(
        self,
        db: Session,
        payload: EscalationRequest,
        *,
        commit: bool = True,
    ) -> EscalationResponse:
        """Evaluate escalation criteria, preserve facts, and persist ticket when applicable."""
        try:
            (
                resolved_conversation_id,
                resolved_employee_id,
                resolved_feedback_id,
                merged_feedback,
                effective_resolution,
            ) = self._resolve_context_records(db, payload)
        except EscalationError:
            db.rollback()
            raise
        except SQLAlchemyError as exc:
            db.rollback()
            logger.exception("Database error while resolving escalation associations.")
            raise EscalationDatabaseError() from exc

        cleaned_steps = dedupe_clean_strings(payload.attempted_steps)
        decision = _evaluate_escalation_policy(
            issue=payload.issue,
            source_agent=payload.source_agent,
            resolution_status=effective_resolution,
            unresolved_symptoms=payload.unresolved_symptoms,
            attempted_steps=cleaned_steps,
            failed_attempts=payload.failed_attempts,
            user_requested_human=payload.user_requested_human,
            feedback=merged_feedback,
            classification_intent=payload.classification_intent,
            classification_reason=payload.classification_reason,
            service_request_category=payload.service_request_category,
            approval_requirements=payload.approval_requirements,
        )

        policy_citations = self._retrieve_policy_citations(
            f"{payload.issue} {payload.unresolved_symptoms or ''}".strip()
        )
        all_citations = dedupe_clean_strings([*payload.citations, *policy_citations])
        if decision.policy_reference:
            all_citations = dedupe_clean_strings([*all_citations, decision.policy_reference])

        missing_info = _identify_missing_information(
            payload=payload,
            effective_resolution=effective_resolution,
            priority=decision.priority,
            policy_reference=decision.policy_reference,
        )

        summary = self._generate_summary(
            payload=payload,
            decision=decision,
            effective_resolution=effective_resolution,
            merged_feedback=merged_feedback,
            all_citations=all_citations,
        )

        support_package = EscalationSupportPackage(
            original_issue=payload.issue,
            source_agent=payload.source_agent,
            resolution_status=effective_resolution,
            unresolved_symptoms=payload.unresolved_symptoms,
            attempted_steps=cleaned_steps,
            feedback_details=merged_feedback,
            citations=all_citations,
            conversation_id=resolved_conversation_id,
            employee_id=resolved_employee_id,
        )

        # Ticket creation strictly requires BOTH escalation_recommended and create_ticket.
        if decision.escalation_recommended and payload.create_ticket:
            try:
                placeholder_ref = f"ESC-{uuid.uuid4().hex[:8].upper()}"
                ticket_record = EscalationTicket(
                    ticket_reference=placeholder_ref,
                    conversation_id=resolved_conversation_id,
                    employee_id=resolved_employee_id,
                    feedback_id=resolved_feedback_id,
                    source_agent=payload.source_agent,
                    original_issue=payload.issue,
                    resolution_status=effective_resolution,
                    escalation_recommended=True,
                    escalation_reason=decision.escalation_reason,
                    priority=decision.priority,
                    policy_reference=decision.policy_reference,
                    structured_summary=summary,
                    attempted_steps=json.dumps(cleaned_steps),
                    citations=json.dumps(all_citations),
                    missing_information=json.dumps(missing_info),
                    status="open",
                )
                db.add(ticket_record)
                db.flush()
                if ticket_record.id is not None:
                    ticket_record.ticket_reference = f"ESC-{ticket_record.id:06d}"
                if commit:
                    db.commit()
                else:
                    db.flush()
                db.refresh(ticket_record)
            except SQLAlchemyError as exc:
                db.rollback()
                logger.exception("Database error while persisting escalation ticket.")
                raise EscalationDatabaseError() from exc

            ticket_info = EscalationTicketInfo(
                ticket_status="created",
                ticket_id=ticket_record.ticket_reference,
                database_id=ticket_record.id,
                status=ticket_record.status,
                created_at=ticket_record.created_at,
            )
        elif decision.escalation_recommended:
            ticket_info = EscalationTicketInfo(ticket_status="recommended_only")
        else:
            ticket_info = EscalationTicketInfo(ticket_status="not_required")

        return EscalationResponse(
            escalation_recommended=decision.escalation_recommended,
            escalation_reason=decision.escalation_reason,
            priority=decision.priority,
            policy_reference=decision.policy_reference,
            structured_summary=summary,
            support_package=support_package,
            missing_information=missing_info,
            ticket=ticket_info,
        )


def get_escalation_agent() -> EscalationAgent:
    """FastAPI dependency returning an EscalationAgent backed by shared services."""
    return EscalationAgent(
        embedding_service=get_embedding_service(),
        chroma_service=get_chroma_service(),
        groq_service=get_groq_service(),
    )
