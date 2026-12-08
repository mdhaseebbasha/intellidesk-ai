"""Routes for manager email approval workflow and escalation ticket status."""

from datetime import datetime, timezone
import html
import json
import logging
from typing import Optional
from urllib.parse import parse_qs, quote

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import ValidationError
from sqlalchemy import update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.database import EscalationTicket, TicketApproval, get_db
from app.schemas.approval import (
    ApprovalDecisionPayload,
    ApprovalDecisionResponse,
    ApprovalRequestPayload,
    ApprovalRequestResponse,
    AvailableManagersResponse,
    TicketApprovalSummary,
    TicketStatusResponse,
)
from app.services.email_service import (
    EmailConfigurationError,
    EmailService,
    EmailServiceError,
    get_email_service,
)
from app.services.notification_service import (
    dispatch_manager_approval_for_ticket,
    notify_it_team_for_approved_service_request,
    resolve_manager_recipients,
    verify_manager_approval_identity,
)

logger = logging.getLogger("intellidesk.routes.approvals")

router = APIRouter(prefix="/api", tags=["Approvals"])


def _render_html_page(*, title: str, body_html: str) -> str:
    """Render a minimal, accessible HTML page with escaped title and body."""
    safe_title = html.escape(title, quote=True)
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{safe_title} — IntelliDesk AI</title>
  <style>
    body {{
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      background: #f5f9ff;
      color: #0f172a;
      margin: 0;
      padding: 2rem 1rem;
    }}
    .card {{
      max-width: 580px;
      margin: 0 auto;
      background: #ffffff;
      border: 1px solid #dbe7f5;
      border-radius: 14px;
      padding: 1.5rem;
      box-shadow: 0 8px 24px rgba(37, 99, 235, 0.08);
    }}
    .brand {{
      font-size: 0.85rem;
      font-weight: 700;
      color: #2563eb;
      margin-bottom: 0.35rem;
    }}
    h1 {{
      font-size: 1.25rem;
      margin: 0 0 1rem;
    }}
    .meta {{
      background: #f0f6ff;
      border: 1px solid #dbe7f5;
      border-radius: 10px;
      padding: 0.9rem 1rem;
      margin-bottom: 1rem;
      font-size: 0.92rem;
      line-height: 1.5;
    }}
    .meta p {{
      margin: 0.35rem 0;
    }}
    label {{
      display: block;
      font-size: 0.85rem;
      font-weight: 600;
      margin-bottom: 0.35rem;
    }}
    textarea {{
      width: 100%;
      box-sizing: border-box;
      padding: 0.55rem 0.7rem;
      border: 1px solid #cbd5e1;
      border-radius: 8px;
      font: inherit;
      font-size: 0.9rem;
      margin-bottom: 1rem;
    }}
    .actions {{
      display: flex;
      gap: 0.75rem;
      flex-wrap: wrap;
    }}
    button {{
      flex: 1 1 160px;
      padding: 0.65rem 1rem;
      border: none;
      border-radius: 9px;
      font: inherit;
      font-weight: 600;
      cursor: pointer;
    }}
    .btn-approve {{
      background: #16a34a;
      color: #ffffff;
    }}
    .btn-reject {{
      background: #dc2626;
      color: #ffffff;
    }}
    .btn-selected {{
      outline: 3px solid #93c5fd;
      outline-offset: 2px;
    }}
    .badge {{
      display: inline-block;
      padding: 0.2rem 0.6rem;
      border-radius: 9999px;
      font-size: 0.82rem;
      font-weight: 700;
    }}
    .badge-approved {{ background: #dcfce7; color: #166534; }}
    .badge-rejected {{ background: #fee2e2; color: #991b1b; }}
    .badge-pending {{ background: #fef3c7; color: #92400e; }}
    .note {{
      font-size: 0.85rem;
      color: #475569;
    }}
  </style>
</head>
<body>
  <main class="card">
    <div class="brand">IntelliDesk AI • Manager Approval</div>
    {body_html}
  </main>
</body>
</html>"""


@router.get("/approvals/managers", response_model=AvailableManagersResponse)
def get_available_managers(
    email_service: EmailService = Depends(get_email_service),
) -> AvailableManagersResponse:
    """Return the deduplicated list of managers configured via MANAGER_EMAILS."""
    resolved_email_service = (
        email_service if isinstance(email_service, EmailService) else get_email_service()
    )
    try:
        managers = resolved_email_service.get_manager_emails()
    except EmailConfigurationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    return AvailableManagersResponse(managers=managers)


@router.post(
    "/tickets/{ticket_reference}/request-approval",
    response_model=ApprovalRequestResponse,
)
def request_ticket_approval(
    ticket_reference: str,
    payload: Optional[ApprovalRequestPayload] = None,
    db: Session = Depends(get_db),
    email_service: EmailService = Depends(get_email_service),
) -> ApprovalRequestResponse:
    """Create (or safely retry) a manager approval request and send an email to one selected manager."""
    normalized_ref = ticket_reference.strip().upper()
    if not normalized_ref:
        raise HTTPException(status_code=400, detail="Ticket reference must not be empty.")

    try:
        target_recipients = resolve_manager_recipients(
            explicit_manager_email=payload.manager_email if payload else None,
            email_service=email_service,
            require_explicit_selection=True,
        )
    except EmailServiceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc

    if len(target_recipients) != 1:
        raise HTTPException(
            status_code=400,
            detail="Please select exactly one configured manager.",
        )

    ticket = (
        db.query(EscalationTicket)
        .filter(EscalationTicket.ticket_reference == normalized_ref)
        .first()
    )
    if ticket is None:
        raise HTTPException(
            status_code=404,
            detail=f"Escalation ticket '{normalized_ref}' was not found.",
        )

    approval_record = dispatch_manager_approval_for_ticket(
        db,
        ticket=ticket,
        target_recipients=target_recipients,
        email_service=email_service,
        raise_on_conflict=True,
        raise_on_email_error=True,
    )
    assert approval_record is not None

    logger.info("Approval request sent for ticket '%s'.", normalized_ref)
    return ApprovalRequestResponse(
        ticket_reference=ticket.ticket_reference,
        ticket_status=ticket.status,
        approval=TicketApprovalSummary.model_validate(approval_record),
        message=f"Approval request email sent for ticket {ticket.ticket_reference}.",
    )


@router.get("/approvals/{token}", response_class=HTMLResponse)
def get_approval_confirmation_page(
    token: str,
    choice: Optional[str] = None,
    m: Optional[str] = None,
    sig: Optional[str] = None,
    manager: Optional[str] = None,
    manager_email: Optional[str] = None,
    decided_by_email: Optional[str] = None,
    db: Session = Depends(get_db),
) -> HTMLResponse:
    """Render an explicit confirmation page for a valid approval token without mutating state."""
    cleaned_token = token.strip()
    if not cleaned_token or len(cleaned_token) > 128:
        return HTMLResponse(
            status_code=404,
            content=_render_html_page(
                title="Invalid Approval Link",
                body_html="<h1>Invalid Approval Link</h1><p class='note'>This approval link is invalid or could not be found.</p>",
            ),
        )

    approval = (
        db.query(TicketApproval)
        .filter(TicketApproval.approval_token == cleaned_token)
        .first()
    )
    if approval is None or approval.ticket is None:
        return HTMLResponse(
            status_code=404,
            content=_render_html_page(
                title="Approval Not Found",
                body_html="<h1>Approval Not Found</h1><p class='note'>This approval link is invalid or no longer exists.</p>",
            ),
        )

    has_unsigned_override = any(
        isinstance(val, str) and val.strip()
        for val in (manager, manager_email, decided_by_email)
    )
    if has_unsigned_override:
        return HTMLResponse(
            status_code=403,
            content=_render_html_page(
                title="Invalid Approval Link",
                body_html="<h1>Invalid Approval Signature</h1><p class='note'>This approval link contains an untrusted manager parameter.</p>",
            ),
        )

    verified_manager, sig_valid = verify_manager_approval_identity(
        approval_token=cleaned_token,
        manager_email=m,
        signature=sig,
        recorded_recipients=approval.manager_email,
    )
    if not sig_valid:
        return HTMLResponse(
            status_code=403,
            content=_render_html_page(
                title="Invalid Approval Link",
                body_html="<h1>Invalid Approval Signature</h1><p class='note'>This approval link signature could not be verified.</p>",
            ),
        )

    ticket = approval.ticket
    safe_ref = html.escape(ticket.ticket_reference, quote=True)
    safe_priority = html.escape(ticket.priority or "Unassigned", quote=True)
    safe_summary = html.escape(ticket.structured_summary, quote=True)
    safe_reason = html.escape(ticket.escalation_reason, quote=True)
    safe_token = html.escape(cleaned_token, quote=True)

    if approval.decision != "pending":
        safe_decision = html.escape(approval.decision.capitalize(), quote=True)
        badge_cls = "badge-approved" if approval.decision == "approved" else "badge-rejected"
        safe_decider_html = (
            f"<p><strong>Decided By:</strong> {html.escape(approval.decided_by_email, quote=True)}</p>"
            if approval.decided_by_email
            else "<p><strong>Status:</strong> Manager approval recorded</p>"
        )
        safe_comment = (
            f"<p><strong>Manager Comment:</strong> {html.escape(approval.manager_comment, quote=True)}</p>"
            if approval.manager_comment
            else ""
        )
        return HTMLResponse(
            status_code=200,
            content=_render_html_page(
                title=f"Decision Recorded — {ticket.ticket_reference}",
                body_html=(
                    f"<h1>Decision Already Recorded</h1>"
                    f"<div class='meta'>"
                    f"<p><strong>Ticket Reference:</strong> {safe_ref}</p>"
                    f"<p><strong>Priority:</strong> {safe_priority}</p>"
                    f"<p><strong>Decision:</strong> <span class='badge {badge_cls}'>{safe_decision}</span></p>"
                    f"{safe_decider_html}"
                    f"{safe_comment}"
                    f"</div>"
                    f"<p class='note'>No further action is required.</p>"
                ),
            ),
        )

    normalized_choice = choice.strip().lower() if isinstance(choice, str) else ""
    approve_cls = "btn-approve btn-selected" if normalized_choice == "approved" else "btn-approve"
    reject_cls = "btn-reject btn-selected" if normalized_choice == "rejected" else "btn-reject"

    signed_query = ""
    acting_as_html = ""
    if m and sig and verified_manager:
        encoded_m = quote(verified_manager, safe="")
        safe_sig = html.escape(sig.strip(), quote=True)
        signed_query = f"?m={html.escape(encoded_m, quote=True)}&sig={safe_sig}"
        acting_as_html = (
            f"<p><strong>Reviewing As:</strong> {html.escape(verified_manager, quote=True)}</p>"
        )

    body_html = f"""
    <h1>Review Escalation Ticket {safe_ref}</h1>
    <div class="meta">
      <p><strong>Ticket Reference:</strong> {safe_ref}</p>
      <p><strong>Priority:</strong> {safe_priority}</p>
      <p><strong>Escalation Reason:</strong> {safe_reason}</p>
      <p><strong>Summary:</strong> {safe_summary}</p>
      {acting_as_html}
    </div>
    <form method="post" action="/api/approvals/{safe_token}/decision{signed_query}">
      <label for="manager_comment">Manager Comment (optional)</label>
      <textarea id="manager_comment" name="manager_comment" rows="3" maxlength="1000" placeholder="Add optional notes for the IT support team..."></textarea>
      <div class="actions">
        <button type="submit" name="decision" value="approved" class="{approve_cls}">Approve Ticket</button>
        <button type="submit" name="decision" value="rejected" class="{reject_cls}">Reject Ticket</button>
      </div>
    </form>
    <p class="note" style="margin-top: 1rem;">Confirm your selection above to update the ticket status.</p>
    """
    return HTMLResponse(
        status_code=200,
        content=_render_html_page(
            title=f"Confirm Decision — {ticket.ticket_reference}",
            body_html=body_html,
        ),
    )


@router.post("/approvals/{token}/decision")
async def submit_approval_decision(
    token: str,
    request: Request,
    m: Optional[str] = None,
    sig: Optional[str] = None,
    db: Session = Depends(get_db),
    email_service: EmailService = Depends(get_email_service),
):
    """Validate single-use token, signed manager identity, and record decision atomically."""
    content_type = (request.headers.get("content-type") or "").lower()
    is_html_form = "application/x-www-form-urlencoded" in content_type

    untrusted_identity_fields = False
    for bad_q in ("manager", "manager_email", "decided_by_email"):
        if request.query_params.get(bad_q):
            untrusted_identity_fields = True

    if is_html_form:
        raw_bytes = await request.body()
        parsed_form = parse_qs(raw_bytes.decode("utf-8", errors="replace"), keep_blank_values=True)
        for bad_f in ("m", "sig", "manager", "manager_email", "decided_by_email"):
            if bad_f in parsed_form:
                untrusted_identity_fields = True
        raw_payload = {
            "decision": (parsed_form.get("decision") or [None])[0],
            "manager_comment": (parsed_form.get("manager_comment") or [None])[0],
        }
    else:
        try:
            body = await request.json()
        except (ValueError, json.JSONDecodeError) as exc:
            raise HTTPException(status_code=422, detail="Invalid JSON request body.") from exc
        if not isinstance(body, dict):
            raise HTTPException(status_code=422, detail="Request body must be a JSON object.")
        for bad_k in ("m", "sig", "manager", "manager_email", "decided_by_email"):
            if bad_k in body and body[bad_k] is not None:
                untrusted_identity_fields = True
        raw_payload = body

    if untrusted_identity_fields:
        if is_html_form:
            return HTMLResponse(
                status_code=403,
                content=_render_html_page(
                    title="Invalid Approval Submission",
                    body_html="<h1>Invalid Approval Signature</h1><p class='note'>Manager identity cannot be modified via form fields or unsigned parameters.</p>",
                ),
            )
        raise HTTPException(
            status_code=403,
            detail="Manager identity cannot be supplied or modified via body or unsigned parameters.",
        )

    try:
        validated = ApprovalDecisionPayload.model_validate(raw_payload)
    except ValidationError as exc:
        if is_html_form:
            return HTMLResponse(
                status_code=422,
                content=_render_html_page(
                    title="Invalid Decision",
                    body_html="<h1>Invalid Submission</h1><p class='note'>Decision must be 'approved' or 'rejected'.</p>",
                ),
            )
        raise HTTPException(
            status_code=422,
            detail="Decision must be 'approved' or 'rejected'.",
        ) from exc

    cleaned_token = token.strip()
    if not cleaned_token or len(cleaned_token) > 128:
        if is_html_form:
            return HTMLResponse(
                status_code=404,
                content=_render_html_page(
                    title="Approval Not Found",
                    body_html="<h1>Approval Not Found</h1><p class='note'>This approval link is invalid.</p>",
                ),
            )
        raise HTTPException(status_code=404, detail="Approval token was not found.")

    approval = (
        db.query(TicketApproval)
        .filter(TicketApproval.approval_token == cleaned_token)
        .first()
    )
    if approval is None or approval.ticket is None:
        if is_html_form:
            return HTMLResponse(
                status_code=404,
                content=_render_html_page(
                    title="Approval Not Found",
                    body_html="<h1>Approval Not Found</h1><p class='note'>This approval link is invalid or no longer exists.</p>",
                ),
            )
        raise HTTPException(status_code=404, detail="Approval token was not found.")

    query_m = m if m is not None else request.query_params.get("m")
    query_sig = sig if sig is not None else request.query_params.get("sig")
    verified_decider, sig_valid = verify_manager_approval_identity(
        approval_token=cleaned_token,
        manager_email=query_m,
        signature=query_sig,
        recorded_recipients=approval.manager_email,
    )
    if not sig_valid:
        if is_html_form:
            return HTMLResponse(
                status_code=403,
                content=_render_html_page(
                    title="Invalid Approval Link",
                    body_html="<h1>Invalid Approval Signature</h1><p class='note'>This approval link signature could not be verified.</p>",
                ),
            )
        raise HTTPException(
            status_code=403,
            detail="Invalid or tampered manager approval signature.",
        )

    ticket = approval.ticket
    if (
        approval.decision != "pending"
        or approval.decided_at is not None
        or ticket.status in ("approved", "rejected")
    ):
        if is_html_form:
            safe_ref = html.escape(ticket.ticket_reference, quote=True)
            safe_prev = html.escape(approval.decision.capitalize(), quote=True)
            return HTMLResponse(
                status_code=409,
                content=_render_html_page(
                    title=f"Already Decided — {ticket.ticket_reference}",
                    body_html=(
                        f"<h1>Decision Already Recorded</h1>"
                        f"<p class='note'>Ticket <strong>{safe_ref}</strong> was already marked as <strong>{safe_prev}</strong>. Duplicate submissions are not permitted.</p>"
                    ),
                ),
            )
        raise HTTPException(
            status_code=409,
            detail="This approval request has already been decided.",
        )

    now = datetime.now(timezone.utc)
    try:
        approval_update = db.execute(
            update(TicketApproval)
            .where(
                TicketApproval.id == approval.id,
                TicketApproval.decision == "pending",
            )
            .values(
                decision=validated.decision,
                manager_comment=validated.manager_comment,
                decided_by_email=verified_decider,
                decided_at=now,
            )
        )
        if approval_update.rowcount != 1:
            db.rollback()
            if is_html_form:
                return HTMLResponse(
                    status_code=409,
                    content=_render_html_page(
                        title="Decision Already Recorded",
                        body_html="<h1>Decision Already Recorded</h1><p class='note'>This approval request has already been processed.</p>",
                    ),
                )
            raise HTTPException(
                status_code=409,
                detail="This approval request has already been decided.",
            )

        db.execute(
            update(EscalationTicket)
            .where(EscalationTicket.id == ticket.id)
            .values(status=validated.decision)
        )
        db.commit()
        db.refresh(approval)
        db.refresh(ticket)
    except HTTPException:
        raise
    except SQLAlchemyError as exc:
        db.rollback()
        logger.exception("Database error while recording manager decision for '%s'.", ticket.ticket_reference)
        raise HTTPException(
            status_code=500,
            detail="Failed to record manager approval decision.",
        ) from exc

    logger.info(
        "Manager decision '%s' recorded for ticket '%s'.",
        validated.decision,
        ticket.ticket_reference,
    )

    if validated.decision == "approved":
        resolved_email_service = (
            email_service if isinstance(email_service, EmailService) else get_email_service()
        )
        try:
            notify_it_team_for_approved_service_request(
                db,
                ticket_id=ticket.id,
                approval_id=approval.id,
                email_service=resolved_email_service,
            )
        except Exception as exc:
            logger.error(
                "Post-approval IT notification failed unexpectedly for ticket '%s' (%s).",
                ticket.ticket_reference,
                type(exc).__name__,
            )

    if is_html_form:
        safe_ref = html.escape(ticket.ticket_reference, quote=True)
        safe_decision = html.escape(validated.decision.capitalize(), quote=True)
        badge_cls = "badge-approved" if validated.decision == "approved" else "badge-rejected"
        safe_decider_html = (
            f"<p><strong>Decided By:</strong> {html.escape(approval.decided_by_email, quote=True)}</p>"
            if approval.decided_by_email
            else "<p><strong>Status:</strong> Manager approval recorded</p>"
        )
        safe_comment_html = (
            f"<p><strong>Comment:</strong> {html.escape(validated.manager_comment, quote=True)}</p>"
            if validated.manager_comment
            else ""
        )
        return HTMLResponse(
            status_code=200,
            content=_render_html_page(
                title=f"Decision Recorded — {ticket.ticket_reference}",
                body_html=(
                    f"<h1>Decision Recorded</h1>"
                    f"<div class='meta'>"
                    f"<p><strong>Ticket Reference:</strong> {safe_ref}</p>"
                    f"<p><strong>Decision:</strong> <span class='badge {badge_cls}'>{safe_decision}</span></p>"
                    f"{safe_decider_html}"
                    f"{safe_comment_html}"
                    f"</div>"
                    f"<p class='note'>The ticket status in IntelliDesk AI has been updated to {safe_decision}.</p>"
                ),
            ),
        )

    return JSONResponse(
        status_code=status.HTTP_200_OK,
        content=ApprovalDecisionResponse(
            ticket_reference=ticket.ticket_reference,
            ticket_status=validated.decision,
            approval=TicketApprovalSummary.model_validate(approval),
            message=f"Ticket {ticket.ticket_reference} has been {validated.decision}.",
        ).model_dump(mode="json"),
    )


@router.get("/tickets/{ticket_reference}", response_model=TicketStatusResponse)
def get_ticket_status(
    ticket_reference: str,
    db: Session = Depends(get_db),
    email_service: EmailService = Depends(get_email_service),
) -> TicketStatusResponse:
    """Return current escalation ticket status and latest approval decision without tokens."""
    normalized_ref = ticket_reference.strip().upper()
    if not normalized_ref:
        raise HTTPException(status_code=400, detail="Ticket reference must not be empty.")

    ticket = (
        db.query(EscalationTicket)
        .filter(EscalationTicket.ticket_reference == normalized_ref)
        .first()
    )
    if ticket is None:
        raise HTTPException(
            status_code=404,
            detail=f"Escalation ticket '{normalized_ref}' was not found.",
        )

    latest_approval = (
        db.query(TicketApproval)
        .filter(TicketApproval.ticket_id == ticket.id)
        .order_by(TicketApproval.created_at.desc(), TicketApproval.id.desc())
        .first()
    )

    resolved_email_service = (
        email_service if isinstance(email_service, EmailService) else get_email_service()
    )
    try:
        available_managers = resolved_email_service.get_manager_emails()
    except EmailConfigurationError:
        available_managers = []

    return TicketStatusResponse(
        ticket_reference=ticket.ticket_reference,
        status=ticket.status,
        priority=ticket.priority,
        escalation_reason=ticket.escalation_reason,
        structured_summary=ticket.structured_summary,
        created_at=ticket.created_at,
        latest_approval=(
            TicketApprovalSummary.model_validate(latest_approval)
            if latest_approval is not None
            else None
        ),
        available_managers=available_managers,
    )
