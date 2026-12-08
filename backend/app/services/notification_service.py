"""Post-commit IT team email notifications for technical and critical escalation tickets."""

from datetime import datetime, timezone
import hashlib
import hmac
import html
import json
import logging
import os
import re
import secrets
from typing import Optional
from urllib.parse import quote

from fastapi import HTTPException
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.agents.utils import (
    SOFTWARE_INSTALL_INTENT_RE,
    SOFTWARE_MALFUNCTION_INTENT_RE,
    extract_requested_software_name,
    is_ambiguous_software_account_query,
    is_out_of_scope_non_it_query,
)
from app.database.models import (
    EscalationTicket,
    TicketApproval,
    TicketNotification,
    generate_approval_token,
)
from app.schemas.service_request import ServiceRequestResponse
from app.services.email_service import (
    EmailConfigurationError,
    EmailInputError,
    EmailService,
    EmailServiceError,
    get_email_service,
)

logger = logging.getLogger("intellidesk.services.notification")

IT_ESCALATION_NOTIFICATION_TYPE = "it_escalation"
MANAGER_APPROVED_IT_NOTIFICATION_TYPE = "it_fulfillment"

_CRITICAL_POLICY_PREFIXES = (
    "KB-ESCALATION-001",
    "KB-ESCALATION-002",
    "KB-ESCALATION-003",
    "KB-ESCALATION-008",
)
_TECHNICAL_POLICY_PREFIXES = ("KB-ESCALATION-004",)
_SERVICE_REQUEST_POLICY_PREFIX = "KB-ESCALATION-005"

_TECHNICAL_KEYWORD_RE = re.compile(
    r"\b(wi-?fi|vpn|network|dns|ethernet|printer|printing|laptop|windows|linux|"
    r"ubuntu|password|account locked|mfa|software|app|crash|freeze|slow|audio|"
    r"monitor|keyboard|usb|disk|update|email|sync|error|cannot connect|not working|"
    r"not charging|not printing|outage|security|phishing|malware|ransomware|"
    r"bitlocker|blue screen|won't boot|will not boot|smoke|fire|sparks?|"
    r"battery swelling)\b",
    re.IGNORECASE,
)

_NO_MANAGER_APPROVAL_RE = re.compile(
    r"\b(?:no\s+manager\s+approval(?:\s+(?:is\s+)?(?:needed|required))?|"
    r"without\s+manager\s+approval|does\s+not\s+require\s+manager\s+approval|"
    r"manager\s+approval\s+(?:is\s+)?not\s+required)\b",
    re.IGNORECASE,
)
_ALREADY_APPROVED_SOFTWARE_RE = re.compile(
    r"\b(?:already[- ]approved|pre[- ]approved|catalog[- ]approved|already\s+authorized|"
    r"already\s+has\s+(?:manager|license[- ]owner|catalog)\s+approval)\b",
    re.IGNORECASE,
)
_CATALOG_OR_OWNER_APPROVAL_RE = re.compile(
    r"\b(?:catalog(?:\s+or\s+license)?\s+approval|in\s+(?:the\s+)?approved\s+catalog|"
    r"approved\s+software\s+catalog|license[- ]owner\s+approval|"
    r"approval\s+(?:from|by)\s+(?:the\s+)?license\s+owner|license\s+owner|"
    r"local\s+team\s+approval|location\s+verification|folder\s+owner\s+approval)\b",
    re.IGNORECASE,
)
_SOFTWARE_CONTEXT_RE = re.compile(
    r"\b(?:software|application|app|program|tool|ide|license|install|installation)\b",
    re.IGNORECASE,
)
_SOFTWARE_MALFUNCTION_RE = SOFTWARE_MALFUNCTION_INTENT_RE
_MANAGER_APPROVAL_RE = re.compile(
    r"\b(?:line\s+)?manager(?:'s)?\s+approval\b|"
    r"\bapproval\s+(?:from|by)\s+(?:your\s+|the\s+)?manager\b|"
    r"\bmanager\b.*\bapprov|"
    r"\b(?:business|management|budget)\s+authorization\b",
    re.IGNORECASE,
)
_SOFTWARE_MANAGER_APPROVAL_RE = SOFTWARE_INSTALL_INTENT_RE
_MANAGER_APPROVAL_SR_ISSUE_RE = re.compile(
    r"\b(new laptop|laptop request|hardware request|vpn access request|"
    r"request vpn access|vpn access|"
    r"new software installation|install new software|new software request|"
    r"software purchase|license purchase|software procurement|"
    r"new software license|new license)\b",
    re.IGNORECASE,
)
_NON_MANAGER_SR_ISSUE_RE = re.compile(
    r"\b(printer access|printer mapping|equipment return|return equipment|"
    r"shared folder)\b",
    re.IGNORECASE,
)


def _is_already_approved_software_request(
    *,
    ticket: Optional[EscalationTicket] = None,
    service_request: Optional[ServiceRequestResponse] = None,
) -> bool:
    """Return True for explicitly already-approved/pre-approved software installation requests."""
    if ticket is not None and (not ticket.escalation_recommended or is_critical_incident_ticket(ticket)):
        return False

    parts: list[str] = []
    if service_request is not None:
        parts.extend([service_request.query or "", service_request.summary or ""])
        parts.extend(
            item for item in (service_request.approval_requirements or []) if isinstance(item, str)
        )
    if ticket is not None:
        parts.extend(
            [
                ticket.original_issue or "",
                ticket.structured_summary or "",
                ticket.escalation_reason or "",
            ]
        )

    combined = " ".join(part.strip() for part in parts if part and part.strip())
    if not combined:
        return False
    if not _SOFTWARE_CONTEXT_RE.search(combined):
        return False
    if _SOFTWARE_MALFUNCTION_RE.search(ticket.original_issue or "") if ticket is not None else False:
        return False
    return bool(_ALREADY_APPROVED_SOFTWARE_RE.search(combined))
_DEFAULT_APP_BASE_URL = "http://127.0.0.1:8000"
_FALLBACK_HMAC_KEY: Optional[bytes] = None
_BASIC_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _get_approval_hmac_key() -> bytes:
    """Resolve the server-side HMAC key for signing per-manager approval links."""
    global _FALLBACK_HMAC_KEY
    raw_secret = (
        os.getenv("APPROVAL_SIGNING_SECRET", "").strip()
        or os.getenv("SMTP_PASSWORD", "").strip()
        or os.getenv("GROQ_API_KEY", "").strip()
    )
    if raw_secret:
        return hashlib.sha256(
            b"intellidesk-approval-hmac-v1:" + raw_secret.encode("utf-8")
        ).digest()
    if _FALLBACK_HMAC_KEY is None:
        _FALLBACK_HMAC_KEY = secrets.token_bytes(32)
    return _FALLBACK_HMAC_KEY


def sign_manager_approval_identity(*, approval_token: str, manager_email: str) -> str:
    """Create a hex HMAC-SHA256 binding an approval_token to a specific manager email."""
    cleaned_token = approval_token.strip()
    normalized_email = manager_email.strip().lower()
    payload = f"{cleaned_token}:{normalized_email}".encode("utf-8")
    return hmac.new(_get_approval_hmac_key(), payload, hashlib.sha256).hexdigest()


def verify_manager_approval_identity(
    *,
    approval_token: str,
    manager_email: Optional[str],
    signature: Optional[str],
    recorded_recipients: Optional[str],
) -> tuple[Optional[str], bool]:
    """Validate optional HMAC-signed manager identity in constant time.

    Returns (verified_decider_email, is_valid):
    - If signed parameters are present: verifies syntax, membership in recorded_recipients,
      and constant-time HMAC digest. Any tampering or missing sig returns (None, False).
    - If no identity parameters are present: returns the sole recipient when only one
      manager was emailed, or (None, True) for legacy multi-recipient links.
    """
    recipients = [
        item.strip()
        for item in (recorded_recipients or "").split(",")
        if isinstance(item, str) and item.strip()
    ]

    cleaned_mgr = manager_email.strip() if isinstance(manager_email, str) else ""
    cleaned_sig = signature.strip() if isinstance(signature, str) else ""

    if cleaned_mgr or cleaned_sig:
        if not cleaned_mgr or not cleaned_sig:
            return None, False
        if "\r" in cleaned_mgr or "\n" in cleaned_mgr or not _BASIC_EMAIL_RE.match(cleaned_mgr):
            return None, False
        if len(cleaned_sig) != 64:
            return None, False

        matched_recipient = next(
            (item for item in recipients if item.lower() == cleaned_mgr.lower()),
            None,
        )
        if matched_recipient is None:
            return None, False

        expected_sig = sign_manager_approval_identity(
            approval_token=approval_token,
            manager_email=matched_recipient,
        )
        if not hmac.compare_digest(cleaned_sig.lower(), expected_sig.lower()):
            return None, False

        return matched_recipient, True

    if len(recipients) == 1:
        return recipients[0], True

    return None, True


def build_personalized_approval_urls(
    *,
    base_url: str,
    approval_token: str,
    manager_email: Optional[str] = None,
) -> tuple[str, str, str]:
    """Build review, approve, and reject URLs (HMAC-signed when personalized for a manager)."""
    clean_base = base_url.rstrip("/")
    review_base = f"{clean_base}/api/approvals/{approval_token}"
    if not manager_email:
        return (
            review_base,
            f"{review_base}?choice=approved",
            f"{review_base}?choice=rejected",
        )

    sig = sign_manager_approval_identity(
        approval_token=approval_token,
        manager_email=manager_email,
    )
    encoded_mgr = quote(manager_email.strip(), safe="")
    return (
        f"{review_base}?m={encoded_mgr}&sig={sig}",
        f"{review_base}?choice=approved&m={encoded_mgr}&sig={sig}",
        f"{review_base}?choice=rejected&m={encoded_mgr}&sig={sig}",
    )


def _decode_json_list(raw_value: Optional[str]) -> list[str]:
    """Safely decode a JSON-serialized string list stored on EscalationTicket."""
    if not raw_value or not isinstance(raw_value, str):
        return []
    try:
        parsed = json.loads(raw_value)
    except (ValueError, TypeError):
        return []
    if not isinstance(parsed, list):
        return []
    return [str(item).strip() for item in parsed if isinstance(item, str) and item.strip()]


def _dedupe_preserve_order(items: list[str]) -> list[str]:
    """Deduplicate non-empty strings while preserving original order."""
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        cleaned = item.strip()
        if not cleaned:
            continue
        key = cleaned.lower()
        if key in seen:
            continue
        seen.add(key)
        result.append(cleaned)
    return result


def is_critical_incident_ticket(ticket: EscalationTicket) -> bool:
    """Return True when the persisted ticket represents a critical P1/P2 incident or hazard."""
    priority = (ticket.priority or "").strip().upper()
    policy_ref = (ticket.policy_reference or "").strip().upper()
    return priority in ("P1", "P2") or any(
        policy_ref.startswith(prefix) for prefix in _CRITICAL_POLICY_PREFIXES
    )


def should_notify_it_team(
    ticket: EscalationTicket,
    *,
    classification_intent: Optional[str] = None,
    had_troubleshooting: bool = False,
    had_service_request: bool = False,
    service_request: Optional[ServiceRequestResponse] = None,
) -> bool:
    """Determine whether an EscalationTicket requires an IT/security team email notification.

    Service requests requiring manager approval remain separate (TicketApproval),
    already-approved software installations route directly to IT_TEAM_EMAILS, and
    unresolved technical issues and critical incidents notify IT_TEAM_EMAILS.
    """
    if not ticket.escalation_recommended:
        return False

    # Critical security incidents, safety hazards, critical/widespread outages, and blocking issues
    # always trigger immediate IT/security notifications regardless of upstream category.
    if is_critical_incident_ticket(ticket):
        return True

    priority = (ticket.priority or "").strip().upper()
    policy_ref = (ticket.policy_reference or "").strip().upper()
    source_agent = (ticket.source_agent or "").strip().lower()
    normalized_intent = (classification_intent or "").strip().lower() or None

    # Already-approved software installation goes directly to the IT team (no manager approval).
    if _is_already_approved_software_request(
        ticket=ticket,
        service_request=service_request,
    ) and not service_request_requires_manager_approval(
        service_request=service_request,
        ticket=ticket,
    ):
        return True

    # Keep other service requests separate from IT technical escalation emails.
    if (
        priority == "P4"
        or policy_ref.startswith(_SERVICE_REQUEST_POLICY_PREFIX)
        or source_agent == "service_request_agent"
        or normalized_intent == "service_request"
        or had_service_request
    ):
        return False

    # Technical troubleshooting escalations (P3, troubleshooting_agent, or technical_issue intent).
    if (
        priority == "P3"
        or any(policy_ref.startswith(prefix) for prefix in _TECHNICAL_POLICY_PREFIXES)
        or source_agent == "troubleshooting_agent"
        or normalized_intent == "technical_issue"
        or had_troubleshooting
    ):
        return True

    # Follow-up / insufficient-knowledge IT escalations.
    if ticket.resolution_status in ("unresolved", "partially_resolved"):
        return normalized_intent != "other" or not is_out_of_scope_non_it_query(
            ticket.original_issue or "",
            classification_intent=normalized_intent,
        )

    if policy_ref.startswith("KB-ESCALATION-006") or policy_ref.startswith("KB-ESCALATION-007"):
        if _TECHNICAL_KEYWORD_RE.search(ticket.original_issue or "") or not is_out_of_scope_non_it_query(
            ticket.original_issue or "",
            classification_intent=normalized_intent,
        ):
            return True

    return False


def build_it_escalation_email(
    *,
    ticket: EscalationTicket,
    troubleshooting_summary: Optional[str] = None,
    extra_attempted_steps: Optional[list[str]] = None,
) -> tuple[str, str, str]:
    """Construct subject, plain-text body, and escaped HTML body for IT/security alerts.

    Intentionally excludes employee PII and never includes approval tokens or approval links.
    """
    priority_label = ticket.priority or "Unassigned"
    is_urgent = (ticket.priority or "").strip().upper() == "P1" or any(
        (ticket.policy_reference or "").strip().upper().startswith(prefix)
        for prefix in ("KB-ESCALATION-001", "KB-ESCALATION-008")
    )

    if is_urgent:
        subject = (
            f"[URGENT {priority_label}] IntelliDesk AI Incident Alert: "
            f"{ticket.ticket_reference}"
        )
        heading_label = "Critical IT / Security Escalation Alert"
    else:
        subject = (
            f"IntelliDesk AI Technical Escalation ({priority_label}): "
            f"{ticket.ticket_reference}"
        )
        heading_label = "Technical Support Escalation Notice"

    stored_steps = _decode_json_list(ticket.attempted_steps)
    attempted_steps = _dedupe_preserve_order(
        [*stored_steps, *(extra_attempted_steps or [])]
    )
    missing_info = _decode_json_list(ticket.missing_information)
    policy_label = ticket.policy_reference or "Not specified"
    resolution_label = ticket.resolution_status or "Not specified"
    clean_ts_summary = (troubleshooting_summary or "").strip()

    steps_text = (
        "\n".join(f"- {step}" for step in attempted_steps)
        if attempted_steps
        else "- None recorded"
    )
    missing_text = (
        "\n".join(f"- {item}" for item in missing_info)
        if missing_info
        else "- None"
    )

    context_lines = [
        f"Resolution Status: {resolution_label}",
    ]
    if clean_ts_summary:
        context_lines.append(f"Troubleshooting Guidance Summary: {clean_ts_summary}")
    context_lines.append(f"Attempted Troubleshooting Steps:\n{steps_text}")
    context_lines.append(f"Helpful Follow-up Details Needed:\n{missing_text}")
    context_block = "\n".join(context_lines)

    text_body = (
        f"{heading_label}\n\n"
        f"Ticket Reference: {ticket.ticket_reference}\n"
        f"Priority: {priority_label}\n"
        f"Policy Guideline: {policy_label}\n"
        f"Escalation Reason: {ticket.escalation_reason}\n\n"
        f"Issue Summary:\n{ticket.structured_summary}\n\n"
        f"Reported Issue:\n{ticket.original_issue}\n\n"
        f"Troubleshooting Context:\n{context_block}\n"
    )

    safe_heading = html.escape(heading_label, quote=True)
    safe_ref = html.escape(ticket.ticket_reference, quote=True)
    safe_priority = html.escape(priority_label, quote=True)
    safe_policy = html.escape(policy_label, quote=True)
    safe_reason = html.escape(ticket.escalation_reason, quote=True)
    safe_summary = html.escape(ticket.structured_summary, quote=True)
    safe_issue = html.escape(ticket.original_issue, quote=True)
    safe_resolution = html.escape(resolution_label, quote=True)

    steps_html = "".join(
        f"<li>{html.escape(step, quote=True)}</li>" for step in attempted_steps
    ) or "<li>None recorded</li>"
    missing_html = "".join(
        f"<li>{html.escape(item, quote=True)}</li>" for item in missing_info
    )
    ts_summary_html = (
        f"<p style='margin:4px 0;'><strong>Troubleshooting Guidance:</strong> "
        f"{html.escape(clean_ts_summary, quote=True)}</p>"
        if clean_ts_summary
        else ""
    )
    missing_section_html = (
        f"<p style='margin:8px 0 4px;'><strong>Helpful Follow-up Details Needed:</strong></p>"
        f"<ul style='margin:4px 0 0 18px;padding:0;'>{missing_html}</ul>"
        if missing_html
        else ""
    )

    accent_color = "#dc2626" if is_urgent else "#2563eb"
    banner_bg = "#fef2f2" if is_urgent else "#f0f6ff"
    banner_border = "#fecaca" if is_urgent else "#dbe7f5"

    html_body = f"""<!DOCTYPE html>
<html lang="en">
<body style="font-family:Segoe UI,Arial,sans-serif;color:#0f172a;background:#f8fafc;padding:24px;">
  <div style="max-width:620px;margin:0 auto;background:#ffffff;border:1px solid #dbe7f5;border-radius:12px;padding:24px;">
    <p style="margin:0 0 8px;font-size:13px;font-weight:700;color:{accent_color};">IntelliDesk AI • {safe_heading}</p>
    <h2 style="margin:0 0 16px;font-size:20px;">Ticket {safe_ref} (Priority: {safe_priority})</h2>
    <div style="background:{banner_bg};border:1px solid {banner_border};border-radius:8px;padding:14px 16px;margin-bottom:16px;font-size:14px;line-height:1.5;">
      <p style="margin:4px 0;"><strong>Ticket Reference:</strong> {safe_ref}</p>
      <p style="margin:4px 0;"><strong>Priority:</strong> {safe_priority}</p>
      <p style="margin:4px 0;"><strong>Policy Guideline:</strong> {safe_policy}</p>
      <p style="margin:4px 0;"><strong>Escalation Reason:</strong> {safe_reason}</p>
    </div>
    <div style="font-size:14px;line-height:1.5;margin-bottom:16px;">
      <p style="margin:4px 0;"><strong>Issue Summary:</strong> {safe_summary}</p>
      <p style="margin:4px 0;"><strong>Reported Issue:</strong> {safe_issue}</p>
    </div>
    <div style="background:#f8fafc;border:1px solid #e2e8f0;border-radius:8px;padding:14px 16px;font-size:14px;line-height:1.5;">
      <p style="margin:0 0 6px;font-weight:700;">Troubleshooting Context</p>
      <p style="margin:4px 0;"><strong>Resolution Status:</strong> {safe_resolution}</p>
      {ts_summary_html}
      <p style="margin:8px 0 4px;"><strong>Attempted Troubleshooting Steps:</strong></p>
      <ul style="margin:4px 0 0 18px;padding:0;">{steps_html}</ul>
      {missing_section_html}
    </div>
  </div>
</body>
</html>"""

    return subject, text_body, html_body


def _claim_notification_record(
    db: Session,
    *,
    ticket_id: int,
    notification_type: str = IT_ESCALATION_NOTIFICATION_TYPE,
) -> tuple[Optional[TicketNotification], bool]:
    """Ensure idempotency by claiming a pending TicketNotification row for sending.

    Returns (record, should_send). Already-sent or currently in-flight rows return
    should_send=False to prevent duplicate emails for the same ticket and type.
    """
    existing = (
        db.query(TicketNotification)
        .filter(
            TicketNotification.ticket_id == ticket_id,
            TicketNotification.notification_type == notification_type,
        )
        .first()
    )

    if existing is None:
        record = TicketNotification(
            ticket_id=ticket_id,
            notification_type=notification_type,
            email_status="pending",
        )
        db.add(record)
        try:
            db.commit()
            db.refresh(record)
            return record, True
        except IntegrityError:
            db.rollback()
            existing = (
                db.query(TicketNotification)
                .filter(
                    TicketNotification.ticket_id == ticket_id,
                    TicketNotification.notification_type == notification_type,
                )
                .first()
            )
            if existing is None:
                return None, False

    if existing.email_status == "sent":
        return existing, False

    if existing.email_status == "pending":
        return existing, False

    # Safe retry when prior attempt failed or was skipped due to empty IT_TEAM_EMAILS.
    claim_stmt = (
        update(TicketNotification)
        .where(
            TicketNotification.id == existing.id,
            TicketNotification.email_status.in_(("failed", "skipped")),
        )
        .values(
            email_status="pending",
            email_error=None,
        )
    )
    result = db.execute(claim_stmt)
    if result.rowcount != 1:
        db.rollback()
        db.refresh(existing)
        return existing, False

    db.commit()
    db.refresh(existing)
    return existing, True


def _deliver_it_notification(
    db: Session,
    *,
    record: TicketNotification,
    ticket: EscalationTicket,
    service: EmailService,
    subject: str,
    text_body: str,
    html_body: str,
    context_label: str,
) -> TicketNotification:
    """Deliver an IT notification email and persist sent/failed/skipped status safely."""
    try:
        recipients = service.get_it_team_emails()
    except EmailConfigurationError as exc:
        try:
            record.email_status = "failed"
            record.email_error = exc.message[:255]
            db.commit()
            db.refresh(record)
        except SQLAlchemyError:
            db.rollback()
        logger.warning(
            "Invalid IT_TEAM_EMAILS configuration for %s ticket '%s' (%s).",
            context_label,
            ticket.ticket_reference,
            exc.status_code,
        )
        return record

    if not recipients:
        try:
            record.email_status = "skipped"
            record.recipients = None
            record.email_error = "IT_TEAM_EMAILS is not configured."
            db.commit()
            db.refresh(record)
        except SQLAlchemyError:
            db.rollback()
        logger.warning(
            "%s notification skipped for ticket '%s': IT_TEAM_EMAILS is empty.",
            context_label,
            ticket.ticket_reference,
        )
        return record

    try:
        service.send_email_to_recipients(
            recipients=recipients,
            subject=subject,
            text_body=text_body,
            html_body=html_body,
        )
    except EmailServiceError as exc:
        try:
            record.email_status = "failed"
            record.recipients = ", ".join(recipients)
            record.email_error = exc.message[:255]
            db.commit()
            db.refresh(record)
        except SQLAlchemyError:
            db.rollback()
        logger.warning(
            "%s notification failed for ticket '%s' (%s).",
            context_label,
            ticket.ticket_reference,
            exc.status_code,
        )
        return record
    except Exception as exc:
        try:
            record.email_status = "failed"
            record.recipients = ", ".join(recipients)
            record.email_error = f"Unexpected email error ({type(exc).__name__})."[:255]
            db.commit()
            db.refresh(record)
        except SQLAlchemyError:
            db.rollback()
        logger.error(
            "Unexpected error while sending %s notification for ticket '%s' (%s).",
            context_label,
            ticket.ticket_reference,
            type(exc).__name__,
        )
        return record

    try:
        record.email_status = "sent"
        record.recipients = ", ".join(recipients)
        record.email_error = None
        record.sent_at = datetime.now(timezone.utc)
        db.commit()
        db.refresh(record)
    except SQLAlchemyError as exc:
        db.rollback()
        logger.error(
            "%s email sent for ticket '%s', but failed to update notification record (%s).",
            context_label,
            ticket.ticket_reference,
            type(exc).__name__,
        )
        return record

    logger.info(
        "%s notification sent for ticket '%s' to %d recipient(s).",
        context_label,
        ticket.ticket_reference,
        len(recipients),
    )
    return record


def build_approved_service_request_it_email(
    *,
    ticket: EscalationTicket,
    approval: TicketApproval,
) -> tuple[str, str, str]:
    """Build subject, plain-text, and HTML notification notifying IT to begin fulfillment."""
    priority_label = ticket.priority or "P4"
    requested_item = extract_requested_software_name(ticket.original_issue or "")
    requested_label = requested_item or "Service Request"
    approver_label = (approval.decided_by_email or "").strip() or "Configured Manager"
    decided_at_label = (
        approval.decided_at.strftime("%Y-%m-%d %H:%M UTC")
        if approval.decided_at
        else "Recorded"
    )
    comment_label = (approval.manager_comment or "").strip()

    subject = (
        f"IntelliDesk AI Manager Approved — Ready for IT Fulfillment: "
        f"{ticket.ticket_reference} ({requested_label})"
    )

    comment_line = f"Manager Comment: {comment_label}\n" if comment_label else ""
    text_body = (
        f"Manager approval has been recorded for an IntelliDesk AI service request.\n"
        f"IT support can now proceed with fulfillment for this request.\n\n"
        f"Ticket Reference: {ticket.ticket_reference}\n"
        f"Priority: {priority_label}\n"
        f"Requested Software / Service: {requested_label}\n"
        f"Approval Status: Approved – Awaiting IT Action\n"
        f"Approved By: {approver_label}\n"
        f"Approved At: {decided_at_label}\n"
        f"{comment_line}\n"
        f"Employee Request:\n{ticket.original_issue}\n\n"
        f"Summary:\n{ticket.structured_summary}\n"
    )

    safe_ref = html.escape(ticket.ticket_reference, quote=True)
    safe_priority = html.escape(priority_label, quote=True)
    safe_requested = html.escape(requested_label, quote=True)
    safe_approver = html.escape(approver_label, quote=True)
    safe_decided_at = html.escape(decided_at_label, quote=True)
    safe_issue = html.escape(ticket.original_issue, quote=True)
    safe_summary = html.escape(ticket.structured_summary, quote=True)
    safe_comment_html = (
        f"<p style='margin:4px 0;'><strong>Manager Comment:</strong> {html.escape(comment_label, quote=True)}</p>"
        if comment_label
        else ""
    )

    html_body = f"""<!DOCTYPE html>
<html lang="en">
<body style="font-family:Segoe UI,Arial,sans-serif;color:#0f172a;background:#f8fafc;padding:24px;">
  <div style="max-width:620px;margin:0 auto;background:#ffffff;border:1px solid #bbf7d0;border-radius:12px;padding:24px;">
    <p style="margin:0 0 8px;font-size:13px;font-weight:700;color:#15803d;">IntelliDesk AI • Approved for IT Fulfillment</p>
    <h2 style="margin:0 0 12px;font-size:20px;">Ticket {safe_ref} — Approved – Awaiting IT Action</h2>
    <p style="margin:0 0 16px;font-size:14px;color:#334155;">Manager approval has been recorded. The IT team can now proceed with fulfillment for this service request.</p>
    <div style="background:#f0fdf4;border:1px solid #bbf7d0;border-radius:8px;padding:14px 16px;margin-bottom:16px;font-size:14px;line-height:1.5;">
      <p style="margin:4px 0;"><strong>Ticket Reference:</strong> {safe_ref}</p>
      <p style="margin:4px 0;"><strong>Priority:</strong> {safe_priority}</p>
      <p style="margin:4px 0;"><strong>Requested Software / Service:</strong> {safe_requested}</p>
      <p style="margin:4px 0;"><strong>Approval Status:</strong> Approved – Awaiting IT Action</p>
      <p style="margin:4px 0;"><strong>Approved By:</strong> {safe_approver}</p>
      <p style="margin:4px 0;"><strong>Approved At:</strong> {safe_decided_at}</p>
      {safe_comment_html}
    </div>
    <div style="font-size:14px;line-height:1.5;">
      <p style="margin:4px 0;"><strong>Employee Request:</strong> {safe_issue}</p>
      <p style="margin:4px 0;"><strong>Summary:</strong> {safe_summary}</p>
    </div>
  </div>
</body>
</html>"""

    return subject, text_body, html_body


def notify_it_team_for_approved_service_request(
    db: Session,
    *,
    ticket_id: int,
    approval_id: Optional[int] = None,
    email_service: Optional[EmailService] = None,
) -> Optional[TicketNotification]:
    """Idempotently notify IT_TEAM_EMAILS once a manager records an 'approved' decision.

    Never fails or reverts the recorded approval if notification delivery fails.
    """
    ticket = db.get(EscalationTicket, ticket_id)
    if ticket is None or ticket.status != "approved":
        return None

    approval: Optional[TicketApproval] = None
    if approval_id is not None:
        approval = db.get(TicketApproval, approval_id)
    if approval is None:
        approval = (
            db.query(TicketApproval)
            .filter(
                TicketApproval.ticket_id == ticket.id,
                TicketApproval.decision == "approved",
            )
            .order_by(TicketApproval.decided_at.desc(), TicketApproval.id.desc())
            .first()
        )
    if approval is None or approval.decision != "approved":
        return None

    try:
        record, should_send = _claim_notification_record(
            db,
            ticket_id=ticket.id,
            notification_type=MANAGER_APPROVED_IT_NOTIFICATION_TYPE,
        )
    except SQLAlchemyError as exc:
        db.rollback()
        logger.error(
            "Failed to stage IT fulfillment notification for ticket '%s' (%s).",
            ticket.ticket_reference,
            type(exc).__name__,
        )
        return None

    if record is None or not should_send:
        return record

    service = email_service or get_email_service()
    subject, text_body, html_body = build_approved_service_request_it_email(
        ticket=ticket,
        approval=approval,
    )
    return _deliver_it_notification(
        db,
        record=record,
        ticket=ticket,
        service=service,
        subject=subject,
        text_body=text_body,
        html_body=html_body,
        context_label="IT fulfillment",
    )


def notify_it_team_for_ticket(
    db: Session,
    *,
    ticket_id: int,
    email_service: Optional[EmailService] = None,
    classification_intent: Optional[str] = None,
    had_troubleshooting: bool = False,
    had_service_request: bool = False,
    service_request: Optional[ServiceRequestResponse] = None,
    troubleshooting_summary: Optional[str] = None,
    extra_attempted_steps: Optional[list[str]] = None,
) -> Optional[TicketNotification]:
    """Send post-commit IT/security escalation notification without ever failing ticket creation.

    Safe to call repeatedly for the same ticket: skips if already sent, allows retry if
    a prior attempt failed or was skipped, and logs sanitized diagnostics only.
    """
    ticket = db.get(EscalationTicket, ticket_id)
    if ticket is None:
        logger.warning("IT escalation notification skipped: ticket id %s not found.", ticket_id)
        return None

    if not should_notify_it_team(
        ticket,
        classification_intent=classification_intent,
        had_troubleshooting=had_troubleshooting,
        had_service_request=had_service_request,
        service_request=service_request,
    ):
        return None

    try:
        record, should_send = _claim_notification_record(db, ticket_id=ticket.id)
    except SQLAlchemyError as exc:
        db.rollback()
        logger.error(
            "Failed to stage IT notification record for ticket '%s' (%s).",
            ticket.ticket_reference,
            type(exc).__name__,
        )
        return None

    if record is None or not should_send:
        return record

    service = email_service or get_email_service()
    subject, text_body, html_body = build_it_escalation_email(
        ticket=ticket,
        troubleshooting_summary=troubleshooting_summary,
        extra_attempted_steps=extra_attempted_steps,
    )
    return _deliver_it_notification(
        db,
        record=record,
        ticket=ticket,
        service=service,
        subject=subject,
        text_body=text_body,
        html_body=html_body,
        context_label="IT escalation",
    )


def get_app_base_url() -> str:
    """Resolve the public backend base URL used in manager approval links."""
    configured = os.getenv("APP_BASE_URL", "").strip()
    return (configured or _DEFAULT_APP_BASE_URL).rstrip("/")


def format_manager_recipients_label(recipients: list[str]) -> str:
    """Format one or more manager recipients into a bounded column string."""
    joined = ", ".join(recipients)
    if len(joined) <= 255:
        return joined
    if recipients and len(recipients[0]) <= 255:
        return recipients[0]
    return joined[:255]


def resolve_manager_recipients(
    *,
    explicit_manager_email: Optional[str],
    email_service: EmailService,
    require_explicit_selection: bool = False,
) -> list[str]:
    """Resolve and validate the selected manager email against configured MANAGER_EMAILS allowlist."""
    configured_managers = email_service.get_manager_emails()
    if explicit_manager_email is None or not str(explicit_manager_email).strip():
        if require_explicit_selection:
            raise EmailInputError(
                "Please select one manager from the configured managers list."
            )
        return configured_managers

    candidate = str(explicit_manager_email).strip()
    if "," in candidate or ";" in candidate:
        raise EmailInputError(
            "Please select exactly one manager email address."
        )
    if not configured_managers:
        raise EmailInputError(
            "No configured managers are available in MANAGER_EMAILS."
        )

    matched = next(
        (item for item in configured_managers if item.lower() == candidate.lower()),
        None,
    )
    if matched is None:
        raise EmailInputError(
            "Selected manager email is not in the configured managers allowlist."
        )
    return [matched]


def service_request_requires_manager_approval(
    *,
    service_request: Optional[ServiceRequestResponse] = None,
    ticket: Optional[EscalationTicket] = None,
) -> bool:
    """Return True only when a service request genuinely requires manager approval.

    Technical and critical escalation tickets always return False so they stay
    routed exclusively to IT_TEAM_EMAILS via Phase 4.
    """
    if ticket is not None:
        if not ticket.escalation_recommended or is_critical_incident_ticket(ticket):
            return False
        priority = (ticket.priority or "").strip().upper()
        policy_ref = (ticket.policy_reference or "").strip().upper()
        source_agent = (ticket.source_agent or "").strip().lower()
        if (
            priority == "P3"
            or source_agent == "troubleshooting_agent"
            or any(
                policy_ref.startswith(prefix)
                for prefix in (*_CRITICAL_POLICY_PREFIXES, *_TECHNICAL_POLICY_PREFIXES)
            )
        ):
            return False

    combined_ticket_text = (
        f"{ticket.original_issue or ''} {ticket.structured_summary or ''}".strip()
        if ticket is not None
        else ""
    )

    if service_request is not None:
        reqs = [
            req.strip()
            for req in (service_request.approval_requirements or [])
            if isinstance(req, str) and req.strip()
        ]
        reqs_joined = " ".join(reqs)
        primary_query_text = (
            (ticket.original_issue if ticket is not None else "")
            or service_request.query
            or ""
        ).strip()
        sr_context = (
            f"{reqs_joined} {service_request.query or ''} "
            f"{service_request.summary or ''} {combined_ticket_text}"
        ).strip()

        if (
            _SOFTWARE_MALFUNCTION_RE.search(primary_query_text)
            or is_ambiguous_software_account_query(primary_query_text)
        ):
            return False

        if _NO_MANAGER_APPROVAL_RE.search(sr_context) or _ALREADY_APPROVED_SOFTWARE_RE.search(
            sr_context
        ):
            return False

        if any(_MANAGER_APPROVAL_RE.search(req) for req in reqs):
            return True

        # Universal rule: EVERY genuine software/application installation, reinstall, or
        # purchase/license request requires manager approval regardless of software name,
        # free/paid status, KB sufficiency, or catalog/license-owner wording.
        sr_cat_norm = (service_request.request_category or "").strip().lower()
        is_software_sr = sr_cat_norm in ("software_installation", "software_license") or bool(
            _SOFTWARE_MANAGER_APPROVAL_RE.search(sr_context)
        )
        if is_software_sr:
            return True

        if _CATALOG_OR_OWNER_APPROVAL_RE.search(reqs_joined):
            return False

        if not service_request.sufficient_knowledge_found:
            return bool(
                _MANAGER_APPROVAL_RE.search(sr_context)
                or _MANAGER_APPROVAL_SR_ISSUE_RE.search(sr_context)
            )

        return False

    if ticket is None:
        return False

    priority = (ticket.priority or "").strip().upper()
    policy_ref = (ticket.policy_reference or "").strip().upper()
    source_agent = (ticket.source_agent or "").strip().lower()
    is_service_request_ticket = (
        priority == "P4"
        or policy_ref.startswith(_SERVICE_REQUEST_POLICY_PREFIX)
        or source_agent == "service_request_agent"
    )
    if not is_service_request_ticket:
        return False

    if (
        _SOFTWARE_MALFUNCTION_RE.search(ticket.original_issue or "")
        or is_ambiguous_software_account_query(ticket.original_issue or "")
    ):
        return False
    if _NO_MANAGER_APPROVAL_RE.search(combined_ticket_text) or _ALREADY_APPROVED_SOFTWARE_RE.search(
        combined_ticket_text
    ):
        return False
    if _MANAGER_APPROVAL_RE.search(combined_ticket_text):
        return True
    if _SOFTWARE_MANAGER_APPROVAL_RE.search(combined_ticket_text):
        return True
    if _NON_MANAGER_SR_ISSUE_RE.search(combined_ticket_text):
        return False
    return bool(_MANAGER_APPROVAL_SR_ISSUE_RE.search(combined_ticket_text))


def build_manager_approval_email(
    *,
    ticket: EscalationTicket,
    review_url: str,
    approve_url: str,
    reject_url: str,
) -> tuple[str, str, str]:
    """Construct subject, plain-text body, and escaped HTML body without employee PII."""
    priority_label = ticket.priority or "Unassigned"
    subject = f"IntelliDesk AI Approval Needed: {ticket.ticket_reference} (Priority: {priority_label})"

    text_body = (
        f"Manager approval has been requested for an IntelliDesk AI IT escalation ticket.\n\n"
        f"Ticket Reference: {ticket.ticket_reference}\n"
        f"Priority: {priority_label}\n"
        f"Escalation Reason: {ticket.escalation_reason}\n"
        f"Issue Summary: {ticket.structured_summary}\n\n"
        f"Review & Confirm Decision:\n"
        f"- Approve: {approve_url}\n"
        f"- Reject:  {reject_url}\n"
        f"- Review:  {review_url}\n\n"
        f"For security, clicking a link opens a confirmation page before recording your decision."
    )

    safe_ref = html.escape(ticket.ticket_reference, quote=True)
    safe_priority = html.escape(priority_label, quote=True)
    safe_reason = html.escape(ticket.escalation_reason, quote=True)
    safe_summary = html.escape(ticket.structured_summary, quote=True)
    safe_approve = html.escape(approve_url, quote=True)
    safe_reject = html.escape(reject_url, quote=True)
    safe_review = html.escape(review_url, quote=True)

    html_body = f"""<!DOCTYPE html>
<html lang="en">
<body style="font-family:Segoe UI,Arial,sans-serif;color:#0f172a;background:#f5f9ff;padding:24px;">
  <div style="max-width:600px;margin:0 auto;background:#ffffff;border:1px solid #dbe7f5;border-radius:12px;padding:24px;">
    <p style="margin:0 0 8px;font-size:13px;font-weight:700;color:#2563eb;">IntelliDesk AI • IT Escalation Approval</p>
    <h2 style="margin:0 0 16px;font-size:20px;">Approval Requested for {safe_ref}</h2>
    <div style="background:#f0f6ff;border:1px solid #dbe7f5;border-radius:8px;padding:14px 16px;margin-bottom:18px;font-size:14px;line-height:1.5;">
      <p style="margin:4px 0;"><strong>Ticket Reference:</strong> {safe_ref}</p>
      <p style="margin:4px 0;"><strong>Priority:</strong> {safe_priority}</p>
      <p style="margin:4px 0;"><strong>Escalation Reason:</strong> {safe_reason}</p>
      <p style="margin:4px 0;"><strong>Summary:</strong> {safe_summary}</p>
    </div>
    <p style="margin:0 0 14px;font-size:14px;">Select an option below to open the confirmation page and record your decision:</p>
    <div style="margin-bottom:18px;">
      <a href="{safe_approve}" style="display:inline-block;padding:10px 18px;margin-right:10px;background:#16a34a;color:#ffffff;text-decoration:none;border-radius:8px;font-weight:600;font-size:14px;">Approve Ticket</a>
      <a href="{safe_reject}" style="display:inline-block;padding:10px 18px;background:#dc2626;color:#ffffff;text-decoration:none;border-radius:8px;font-weight:600;font-size:14px;">Reject Ticket</a>
    </div>
    <p style="margin:0;font-size:12px;color:#64748b;">Or review directly at: <a href="{safe_review}">{safe_review}</a></p>
  </div>
</body>
</html>"""

    return subject, text_body, html_body


def dispatch_manager_approval_for_ticket(
    db: Session,
    *,
    ticket: EscalationTicket,
    target_recipients: list[str],
    email_service: EmailService,
    base_url: Optional[str] = None,
    raise_on_conflict: bool = True,
    raise_on_email_error: bool = True,
) -> Optional[TicketApproval]:
    """Create or safely retry a single-token TicketApproval and email configured managers."""
    if not target_recipients:
        if raise_on_email_error:
            raise HTTPException(
                status_code=400,
                detail="manager_email is required because MANAGER_EMAILS and MANAGER_EMAIL are not configured.",
            )
        return None

    decided_record = (
        db.query(TicketApproval)
        .filter(
            TicketApproval.ticket_id == ticket.id,
            TicketApproval.decision.in_(("approved", "rejected")),
        )
        .first()
    )
    if ticket.status in ("approved", "rejected") or decided_record is not None:
        if raise_on_conflict:
            raise HTTPException(
                status_code=409,
                detail=f"Ticket '{ticket.ticket_reference}' already has a recorded manager decision.",
            )
        return decided_record

    existing_pending = (
        db.query(TicketApproval)
        .filter(
            TicketApproval.ticket_id == ticket.id,
            TicketApproval.decision == "pending",
        )
        .order_by(TicketApproval.created_at.desc(), TicketApproval.id.desc())
        .first()
    )
    if existing_pending is not None and existing_pending.email_status == "sent":
        if raise_on_conflict:
            raise HTTPException(
                status_code=409,
                detail=f"An approval request has already been sent for ticket '{ticket.ticket_reference}'.",
            )
        return existing_pending

    formatted_managers = format_manager_recipients_label(target_recipients)

    try:
        if existing_pending is not None:
            approval_record = existing_pending
            approval_record.manager_email = formatted_managers
            approval_record.email_status = "pending"
            approval_record.email_error = None
            if not approval_record.approval_token:
                approval_record.approval_token = generate_approval_token()
        else:
            approval_record = TicketApproval(
                ticket_id=ticket.id,
                manager_email=formatted_managers,
                approval_token=generate_approval_token(),
                decision="pending",
                email_status="pending",
            )
            db.add(approval_record)
        db.flush()
    except SQLAlchemyError as exc:
        db.rollback()
        logger.exception(
            "Database error while staging approval request for '%s'.",
            ticket.ticket_reference,
        )
        if raise_on_email_error:
            raise HTTPException(
                status_code=500,
                detail="Failed to create approval request record.",
            ) from exc
        return None

    resolved_base_url = (base_url or get_app_base_url()).rstrip("/")

    try:
        if len(target_recipients) == 1:
            selected_manager = target_recipients[0]
            review_url, approve_url, reject_url = build_personalized_approval_urls(
                base_url=resolved_base_url,
                approval_token=approval_record.approval_token,
                manager_email=selected_manager,
            )
            subject, text_body, html_body = build_manager_approval_email(
                ticket=ticket,
                review_url=review_url,
                approve_url=approve_url,
                reject_url=reject_url,
            )
            email_service.send_email(
                recipient=selected_manager,
                subject=subject,
                text_body=text_body,
                html_body=html_body,
            )
        else:
            sent_count = 0
            last_error: Optional[EmailServiceError] = None
            for recipient_email in target_recipients:
                review_url, approve_url, reject_url = build_personalized_approval_urls(
                    base_url=resolved_base_url,
                    approval_token=approval_record.approval_token,
                    manager_email=recipient_email,
                )
                subject, text_body, html_body = build_manager_approval_email(
                    ticket=ticket,
                    review_url=review_url,
                    approve_url=approve_url,
                    reject_url=reject_url,
                )
                try:
                    email_service.send_email(
                        recipient=recipient_email,
                        subject=subject,
                        text_body=text_body,
                        html_body=html_body,
                    )
                    sent_count += 1
                except EmailServiceError as exc:
                    last_error = exc
                    logger.warning(
                        "Personalized approval email delivery failed for ticket '%s' (%s).",
                        ticket.ticket_reference,
                        exc.status_code,
                    )
            if sent_count == 0 and last_error is not None:
                raise last_error
    except EmailServiceError as exc:
        try:
            approval_record.email_status = "failed"
            approval_record.email_error = exc.message[:255]
            db.commit()
            db.refresh(approval_record)
        except SQLAlchemyError:
            db.rollback()
            logger.exception(
                "Database error while recording failed email status for '%s'.",
                ticket.ticket_reference,
            )
        logger.warning(
            "Approval email delivery failed for ticket '%s' (%s).",
            ticket.ticket_reference,
            exc.status_code,
        )
        if raise_on_email_error:
            raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
        return approval_record
    except Exception as exc:
        try:
            approval_record.email_status = "failed"
            approval_record.email_error = f"Unexpected email error ({type(exc).__name__})."[:255]
            db.commit()
            db.refresh(approval_record)
        except SQLAlchemyError:
            db.rollback()
        logger.error(
            "Unexpected error while sending manager approval for ticket '%s' (%s).",
            ticket.ticket_reference,
            type(exc).__name__,
        )
        if raise_on_email_error:
            raise HTTPException(status_code=502, detail="Failed to send approval email.") from exc
        return approval_record

    try:
        approval_record.email_status = "sent"
        approval_record.email_error = None
        approval_record.sent_at = datetime.now(timezone.utc)
        ticket.status = "pending_approval"
        db.commit()
        db.refresh(approval_record)
        db.refresh(ticket)
    except SQLAlchemyError as exc:
        db.rollback()
        logger.exception(
            "Database error while finalizing sent approval for '%s'.",
            ticket.ticket_reference,
        )
        if raise_on_email_error:
            raise HTTPException(
                status_code=500,
                detail="Approval email sent, but failed to update database status.",
            ) from exc
        return approval_record

    logger.info(
        "Manager approval request sent for ticket '%s' to %d recipient(s).",
        ticket.ticket_reference,
        len(target_recipients),
    )
    return approval_record


def notify_managers_for_service_request_ticket(
    db: Session,
    *,
    ticket_id: int,
    service_request: Optional[ServiceRequestResponse] = None,
    email_service: Optional[EmailService] = None,
    base_url: Optional[str] = None,
) -> Optional[TicketApproval]:
    """Post-commit auto-trigger for service request tickets that require manager approval."""
    ticket = db.get(EscalationTicket, ticket_id)
    if ticket is None:
        logger.warning("Manager approval check skipped: ticket id %s not found.", ticket_id)
        return None

    if not service_request_requires_manager_approval(
        service_request=service_request,
        ticket=ticket,
    ):
        return None

    service = email_service or get_email_service()
    try:
        target_recipients = resolve_manager_recipients(
            explicit_manager_email=None,
            email_service=service,
        )
    except EmailConfigurationError as exc:
        logger.warning(
            "Invalid MANAGER_EMAILS configuration for ticket '%s' (%s).",
            ticket.ticket_reference,
            exc.status_code,
        )
        return None

    if not target_recipients:
        logger.warning(
            "Manager approval email skipped for ticket '%s': MANAGER_EMAILS and MANAGER_EMAIL are empty.",
            ticket.ticket_reference,
        )
        return None

    return dispatch_manager_approval_for_ticket(
        db,
        ticket=ticket,
        target_recipients=target_recipients,
        email_service=service,
        base_url=base_url,
        raise_on_conflict=False,
        raise_on_email_error=False,
    )
