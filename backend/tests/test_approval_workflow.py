"""Focused tests for manager email approval routes and workflow behavior."""

import json
import logging
import smtplib
import sys
import tempfile
from pathlib import Path
import unittest
from unittest.mock import MagicMock, patch

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from urllib.parse import parse_qs, urlparse

from fastapi import HTTPException  # noqa: E402
from sqlalchemy import create_engine, event, inspect, text  # noqa: E402
from sqlalchemy.exc import SQLAlchemyError  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402
from starlette.requests import Request  # noqa: E402

from app.database import (  # noqa: E402
    Base,
    Conversation,
    Employee,
    EscalationTicket,
    TicketApproval,
    TicketNotification,
    apply_additive_migrations,
)
from app.main import app  # noqa: E402
from app.routes.approvals import (  # noqa: E402
    get_approval_confirmation_page,
    get_ticket_status,
    request_ticket_approval,
    submit_approval_decision,
)
from app.schemas.approval import ApprovalRequestPayload  # noqa: E402
from app.services.email_service import EmailService  # noqa: E402
from app.services.notification_service import (  # noqa: E402
    MANAGER_APPROVED_IT_NOTIFICATION_TYPE,
    notify_it_team_for_approved_service_request,
    sign_manager_approval_identity,
)


def run_coro(coro):
    """Drive a socket-free async route coroutine to completion synchronously."""
    try:
        while True:
            coro.send(None)
    except StopIteration as exc:
        return exc.value


def make_starlette_request(
    *,
    method: str = "POST",
    content_type: str = "application/json",
    body: bytes = b"",
    query_string: bytes = b"",
) -> Request:
    """Build a minimal Starlette Request without opening any OS sockets."""
    scope = {
        "type": "http",
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": "/api/approvals/test/decision",
        "raw_path": b"/api/approvals/test/decision",
        "query_string": query_string,
        "headers": [(b"content-type", content_type.encode("latin-1"))],
        "client": ("127.0.0.1", 12345),
        "server": ("127.0.0.1", 8000),
    }

    sent = False

    async def receive():
        nonlocal sent
        if not sent:
            sent = True
            return {"type": "http.request", "body": body, "more_body": False}
        return {"type": "http.disconnect"}

    return Request(scope, receive)


class ApprovalWorkflowTests(unittest.TestCase):
    """End-to-end tests for approval request, email retry, GET safety, decision, and ticket status."""

    def setUp(self) -> None:
        tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.tmp_path = Path(tmp.name)
        tmp.close()

        self.engine = create_engine(
            f"sqlite:///{self.tmp_path}",
            connect_args={"check_same_thread": False},
        )

        @event.listens_for(self.engine, "connect")
        def _fk_on(dbapi_conn, _):
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA foreign_keys=ON")
            cur.close()

        Base.metadata.create_all(bind=self.engine)
        self.SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=self.engine)

    def tearDown(self) -> None:
        self.engine.dispose()
        self.tmp_path.unlink(missing_ok=True)

    @staticmethod
    def _seed_ticket(
        db,
        *,
        ref: str = "ESC-000101",
        priority: str = "P2",
        summary: str = "Single-user work blocked without workaround.",
        reason: str = "Single-user essential work blocked.",
    ) -> EscalationTicket:
        emp = Employee(
            employee_code="EMP-SECRET-777",
            full_name="Confidential Employee Name",
            email="secret.employee@company.internal",
        )
        db.add(emp)
        db.flush()
        conv = Conversation(employee_id=emp.id, title="Private session", status="active")
        db.add(conv)
        db.flush()
        ticket = EscalationTicket(
            ticket_reference=ref,
            conversation_id=conv.id,
            employee_id=emp.id,
            source_agent="escalation_agent",
            original_issue="Laptop BitLocker lockout prevents work.",
            resolution_status="unresolved",
            escalation_recommended=True,
            escalation_reason=reason,
            priority=priority,
            policy_reference="KB-ESCALATION-003",
            structured_summary=summary,
            status="open",
        )
        db.add(ticket)
        db.commit()
        db.refresh(ticket)
        return ticket

    @staticmethod
    def _make_email_service() -> EmailService:
        return EmailService(
            host="smtp.gmail.com",
            port=587,
            username="helpdesk@example.com",
            password="hidden-app-password",
            from_email="helpdesk@example.com",
            use_tls=True,
            manager_emails="manager@example.com, mgr@example.com, mgr2@example.com",
            it_team_emails="it@example.com",
        )

    def test_routes_registered_and_existing_routes_intact(self) -> None:
        route_paths = set(app.openapi()["paths"].keys())
        self.assertIn("/api/tickets/{ticket_reference}/request-approval", route_paths)
        self.assertIn("/api/tickets/{ticket_reference}", route_paths)
        self.assertIn("/api/approvals/{token}", route_paths)
        self.assertIn("/api/approvals/{token}/decision", route_paths)
        # Existing routes preserved
        self.assertIn("/api/escalate", route_paths)
        self.assertIn("/api/assistant", route_paths)

    def test_full_approval_flow_json_get_without_side_effects_and_status(self) -> None:
        email_svc = self._make_email_service()
        mock_smtp_client = MagicMock()
        mock_cm = MagicMock()
        mock_cm.__enter__.return_value = mock_smtp_client
        mock_cm.__exit__.return_value = False

        with self.SessionLocal() as db:
            ticket = self._seed_ticket(db, ref="ESC-000101", priority="P2")

            with (
                patch("app.services.email_service.smtplib.SMTP", return_value=mock_cm),
                self.assertLogs("intellidesk.routes.approvals", level=logging.INFO) as log_cm,
            ):
                req_res = request_ticket_approval(
                    "ESC-000101",
                    ApprovalRequestPayload(manager_email="manager@example.com"),
                    db=db,
                    email_service=email_svc,
                )

            self.assertEqual(req_res.ticket_status, "pending_approval")
            self.assertEqual(req_res.approval.email_status, "sent")
            self.assertEqual(req_res.approval.decision, "pending")
            self.assertIsNotNone(req_res.approval.sent_at)

            # Verify token and sensitive employee IDs/passwords are NOT logged or exposed in email
            approval_row = db.query(TicketApproval).filter(TicketApproval.ticket_id == ticket.id).one()
            token = approval_row.approval_token
            self.assertGreaterEqual(len(token), 32)
            logs_joined = "\n".join(log_cm.output)
            self.assertNotIn(token, logs_joined)
            self.assertNotIn("hidden-app-password", logs_joined)

            sent_msg = mock_smtp_client.send_message.call_args.args[0]
            text_part = sent_msg.get_payload()[0].get_content()
            self.assertIn("ESC-000101", text_part)
            self.assertIn("P2", text_part)
            self.assertIn(f"/api/approvals/{token}?choice=approved", text_part)
            self.assertIn(f"/api/approvals/{token}?choice=rejected", text_part)
            self.assertNotIn("employee_id", text_part)
            self.assertNotIn("EMP-SECRET-777", text_part)
            self.assertNotIn("Confidential Employee Name", text_part)
            self.assertNotIn("secret.employee@company.internal", text_part)

            # GET confirmation page MUST NOT mutate state even with ?choice=approved
            get_page = get_approval_confirmation_page(token, choice="approved", db=db)
            self.assertEqual(get_page.status_code, 200)
            page_html = get_page.body.decode("utf-8")
            self.assertIn("ESC-000101", page_html)
            self.assertNotIn("EMP-SECRET-777", page_html)
            self.assertNotIn("Confidential Employee Name", page_html)
            self.assertNotIn("secret.employee@company.internal", page_html)
            self.assertIn("Approve Ticket", page_html)
            self.assertIn("Reject Ticket", page_html)
            db.refresh(approval_row)
            db.refresh(ticket)
            self.assertEqual(approval_row.decision, "pending")
            self.assertIsNone(approval_row.decided_at)
            self.assertEqual(ticket.status, "pending_approval")

            # POST JSON approval decision (mocked SMTP for post-approval IT notification)
            req = make_starlette_request(
                body=json.dumps({"decision": "approved", "manager_comment": "Approved for replacement."}).encode("utf-8")
            )
            with patch("app.services.email_service.smtplib.SMTP", return_value=mock_cm):
                resp = run_coro(
                    submit_approval_decision(
                        token,
                        req,
                        db=db,
                        email_service=email_svc,
                    )
                )
            self.assertEqual(resp.status_code, 200)
            resp_json = json.loads(resp.body.decode("utf-8"))
            self.assertEqual(resp_json["ticket_status"], "approved")
            self.assertEqual(resp_json["approval"]["decision"], "approved")
            self.assertEqual(resp_json["approval"]["manager_comment"], "Approved for replacement.")
            self.assertNotIn("approval_token", json.dumps(resp_json))

            # Duplicate decision MUST return 409 Conflict without duplicating IT email
            dup_req = make_starlette_request(
                body=json.dumps({"decision": "rejected"}).encode("utf-8")
            )
            with self.assertRaises(HTTPException) as dup_ctx:
                run_coro(submit_approval_decision(token, dup_req, db=db, email_service=email_svc))
            self.assertEqual(dup_ctx.exception.status_code, 409)

            # Ticket status remains approved and GET ticket hides token
            status_res = get_ticket_status("ESC-000101", db=db)
            self.assertEqual(status_res.status, "approved")
            self.assertEqual(status_res.priority, "P2")
            self.assertEqual(status_res.latest_approval.decision, "approved")
            self.assertIsNotNone(status_res.latest_approval.decided_at)
            status_serialized = status_res.model_dump_json()
            self.assertNotIn(token, status_serialized)
            self.assertNotIn("approval_token", status_serialized)

    def test_rejection_via_html_form_and_xss_escaping(self) -> None:
        email_svc = self._make_email_service()
        mock_smtp_client = MagicMock()
        mock_cm = MagicMock()
        mock_cm.__enter__.return_value = mock_smtp_client
        mock_cm.__exit__.return_value = False

        with self.SessionLocal() as db:
            ticket = self._seed_ticket(
                db,
                ref="ESC-000102",
                priority="P4",
                summary="<script>alert('xss')</script> Hardware request",
            )
            with patch("app.services.email_service.smtplib.SMTP", return_value=mock_cm):
                request_ticket_approval(
                    "ESC-000102",
                    ApprovalRequestPayload(manager_email="mgr@example.com"),
                    db=db,
                    email_service=email_svc,
                )

            approval_row = db.query(TicketApproval).filter(TicketApproval.ticket_id == ticket.id).one()
            token = approval_row.approval_token

            # GET escapes HTML payload
            get_page = get_approval_confirmation_page(token, db=db)
            page_html = get_page.body.decode("utf-8")
            self.assertNotIn("<script>alert('xss')</script>", page_html)
            self.assertIn("&lt;script&gt;", page_html)

            # POST HTML form submission (rejected + XSS comment)
            form_body = b"decision=rejected&manager_comment=%3Cb%3ENo+budget%3C%2Fb%3E"
            req = make_starlette_request(
                content_type="application/x-www-form-urlencoded",
                body=form_body,
            )
            resp = run_coro(submit_approval_decision(token, req, db=db))
            self.assertEqual(resp.status_code, 200)
            html_out = resp.body.decode("utf-8")
            self.assertIn("Rejected", html_out)
            self.assertNotIn("<b>No budget</b>", html_out)
            self.assertIn("&lt;b&gt;No budget&lt;/b&gt;", html_out)

            db.refresh(ticket)
            self.assertEqual(ticket.status, "rejected")

            # Duplicate form POST returns 409 HTML
            dup_resp = run_coro(submit_approval_decision(token, req, db=db))
            self.assertEqual(dup_resp.status_code, 409)

    def test_invalid_token_and_missing_ticket(self) -> None:
        with self.SessionLocal() as db:
            self._seed_ticket(db, ref="ESC-000103")

            get_bad = get_approval_confirmation_page("invalid-token-xyz", db=db)
            self.assertEqual(get_bad.status_code, 404)

            bad_req = make_starlette_request(body=json.dumps({"decision": "approved"}).encode("utf-8"))
            with self.assertRaises(HTTPException) as ctx:
                run_coro(submit_approval_decision("invalid-token-xyz", bad_req, db=db))
            self.assertEqual(ctx.exception.status_code, 404)

            with self.assertRaises(HTTPException) as t_ctx:
                get_ticket_status("ESC-999999", db=db)
            self.assertEqual(t_ctx.exception.status_code, 404)

            # Seeded ticket remains open
            self.assertEqual(get_ticket_status("ESC-000103", db=db).status, "open")

    def test_email_failure_marks_failed_and_safe_retry_avoids_duplicates(self) -> None:
        email_svc = self._make_email_service()
        with self.SessionLocal() as db:
            ticket = self._seed_ticket(db, ref="ESC-000104")

            # First attempt fails at SMTP
            with patch(
                "app.services.email_service.smtplib.SMTP",
                side_effect=smtplib.SMTPConnectError(421, b"Temporary SMTP error"),
            ):
                with self.assertRaises(HTTPException) as err_ctx:
                    request_ticket_approval(
                        "ESC-000104",
                        ApprovalRequestPayload(manager_email="mgr@example.com"),
                        db=db,
                        email_service=email_svc,
                    )
                self.assertEqual(err_ctx.exception.status_code, 502)

            # Ticket stays open, failed approval record preserved
            db.refresh(ticket)
            self.assertEqual(ticket.status, "open")
            approvals = db.query(TicketApproval).filter(TicketApproval.ticket_id == ticket.id).all()
            self.assertEqual(len(approvals), 1)
            self.assertEqual(approvals[0].email_status, "failed")
            self.assertEqual(approvals[0].decision, "pending")
            self.assertNotIn("hidden-app-password", approvals[0].email_error or "")

            # Retry succeeds and reuses the SAME pending TicketApproval row (no duplicates!)
            mock_smtp_client = MagicMock()
            mock_cm = MagicMock()
            mock_cm.__enter__.return_value = mock_smtp_client
            mock_cm.__exit__.return_value = False

            with patch("app.services.email_service.smtplib.SMTP", return_value=mock_cm):
                retry_res = request_ticket_approval(
                    "ESC-000104",
                    ApprovalRequestPayload(manager_email="mgr2@example.com"),
                    db=db,
                    email_service=email_svc,
                )

            self.assertEqual(retry_res.ticket_status, "pending_approval")
            self.assertEqual(retry_res.approval.email_status, "sent")
            self.assertEqual(retry_res.approval.manager_email, "mgr2@example.com")
            approvals_after = db.query(TicketApproval).filter(TicketApproval.ticket_id == ticket.id).all()
            self.assertEqual(len(approvals_after), 1)

            # Re-sending once already sent is blocked with 409 Conflict
            with self.assertRaises(HTTPException) as dup_send_ctx:
                request_ticket_approval(
                    "ESC-000104",
                    ApprovalRequestPayload(manager_email="mgr2@example.com"),
                    db=db,
                    email_service=email_svc,
                )
            self.assertEqual(dup_send_ctx.exception.status_code, 409)

    def test_decision_transaction_rollback_on_db_error(self) -> None:
        email_svc = self._make_email_service()
        mock_smtp_client = MagicMock()
        mock_cm = MagicMock()
        mock_cm.__enter__.return_value = mock_smtp_client
        mock_cm.__exit__.return_value = False

        with self.SessionLocal() as db:
            ticket = self._seed_ticket(db, ref="ESC-000105")
            with patch("app.services.email_service.smtplib.SMTP", return_value=mock_cm):
                request_ticket_approval(
                    "ESC-000105",
                    ApprovalRequestPayload(manager_email="mgr@example.com"),
                    db=db,
                    email_service=email_svc,
                )
            approval = db.query(TicketApproval).filter(TicketApproval.ticket_id == ticket.id).one()
            token = approval.approval_token

            req = make_starlette_request(body=json.dumps({"decision": "approved"}).encode("utf-8"))
            with patch.object(db, "commit", side_effect=SQLAlchemyError("simulated commit failure")):
                with self.assertRaises(HTTPException) as err:
                    run_coro(submit_approval_decision(token, req, db=db))
                self.assertEqual(err.exception.status_code, 500)

            db.refresh(approval)
            db.refresh(ticket)
            self.assertEqual(approval.decision, "pending")
            self.assertEqual(ticket.status, "pending_approval")

    def test_multi_manager_personalized_links_hmac_validation_tampering_and_replay(self) -> None:
        email_svc = EmailService(
            host="smtp.gmail.com",
            port=587,
            username="helpdesk@example.com",
            password="hidden-app-password",
            from_email="helpdesk@example.com",
            use_tls=True,
            manager_emails="mgr1@example.com, mgr2@example.com",
            it_team_emails="it@example.com",
        )
        mock_smtp_client = MagicMock()
        mock_cm = MagicMock()
        mock_cm.__enter__.return_value = mock_smtp_client
        mock_cm.__exit__.return_value = False

        with self.SessionLocal() as db:
            ticket = self._seed_ticket(db, ref="ESC-000201", priority="P4")

            # Missing or unconfigured manager email must be rejected cleanly without sending emails.
            with self.assertRaises(HTTPException) as missing_ctx:
                request_ticket_approval("ESC-000201", None, db=db, email_service=email_svc)
            self.assertEqual(missing_ctx.exception.status_code, 400)

            with self.assertRaises(HTTPException) as arbitrary_ctx:
                request_ticket_approval(
                    "ESC-000201",
                    ApprovalRequestPayload(manager_email="arbitrary@evil.test"),
                    db=db,
                    email_service=email_svc,
                )
            self.assertEqual(arbitrary_ctx.exception.status_code, 400)
            self.assertEqual(mock_smtp_client.send_message.call_count, 0)

            # Select exactly one allowlisted manager -> only that manager is emailed with HMAC-signed links.
            with patch("app.services.email_service.smtplib.SMTP", return_value=mock_cm):
                req_res = request_ticket_approval(
                    "ESC-000201",
                    ApprovalRequestPayload(manager_email="mgr2@example.com"),
                    db=db,
                    email_service=email_svc,
                )

            self.assertEqual(req_res.ticket_status, "pending_approval")
            self.assertEqual(mock_smtp_client.send_message.call_count, 1)

            approval = db.query(TicketApproval).filter(TicketApproval.ticket_id == ticket.id).one()
            self.assertEqual(approval.manager_email, "mgr2@example.com")
            token = approval.approval_token

            sent_msg = mock_smtp_client.send_message.call_args_list[0].args[0]
            self.assertEqual(sent_msg["To"], "mgr2@example.com")
            text_body = sent_msg.get_payload()[0].get_content()
            review_line = next(line for line in text_body.splitlines() if line.startswith("- Review:"))
            review_url = review_line.split("- Review:", 1)[1].strip()
            parsed_q = parse_qs(urlparse(review_url).query)
            mgr2 = {"m": parsed_q["m"][0], "sig": parsed_q["sig"][0]}
            mgr1_forged_sig = sign_manager_approval_identity(
                approval_token=token,
                manager_email="mgr1@example.com",
            )
            mgr1 = {"m": "mgr1@example.com", "sig": mgr1_forged_sig}

            # Tampered signature on GET -> 403
            bad_sig_get = get_approval_confirmation_page(
                token,
                choice="approved",
                m=mgr1["m"],
                sig="0" * 64,
                db=db,
            )
            self.assertEqual(bad_sig_get.status_code, 403)

            # Tampered manager identity (mgr2 email paired with mgr1 sig) -> 403
            swapped_get = get_approval_confirmation_page(
                token,
                choice="approved",
                m=mgr2["m"],
                sig=mgr1["sig"],
                db=db,
            )
            self.assertEqual(swapped_get.status_code, 403)

            # Unsigned manager parameter -> 403
            unsigned_get = get_approval_confirmation_page(
                token,
                choice="approved",
                m=mgr1["m"],
                sig=None,
                db=db,
            )
            self.assertEqual(unsigned_get.status_code, 403)

            # Invalid signature on POST -> 403
            tampered_post = make_starlette_request(
                body=json.dumps({"decision": "approved"}).encode("utf-8"),
                query_string=f"m={mgr2['m']}&sig={mgr1['sig']}".encode("utf-8"),
            )
            with self.assertRaises(HTTPException) as ctx_tamper:
                run_coro(submit_approval_decision(token, tampered_post, m=mgr2["m"], sig=mgr1["sig"], db=db))
            self.assertEqual(ctx_tamper.exception.status_code, 403)

            # Form/body override attempt without signed identity -> 403
            override_post = make_starlette_request(
                body=json.dumps({"decision": "approved", "decided_by_email": "fake@example.com"}).encode("utf-8"),
            )
            with self.assertRaises(HTTPException) as ctx_override:
                run_coro(submit_approval_decision(token, override_post, db=db))
            self.assertEqual(ctx_override.exception.status_code, 403)

            # Valid GET for mgr2 renders form preserving signed params
            valid_get = get_approval_confirmation_page(
                token,
                choice="approved",
                m=mgr2["m"],
                sig=mgr2["sig"],
                db=db,
            )
            self.assertEqual(valid_get.status_code, 200)
            valid_html = valid_get.body.decode("utf-8")
            self.assertIn("Reviewing As:</strong> mgr2@example.com", valid_html)

            # Valid POST by mgr2 via HTML form approves ticket and records ONLY mgr2
            form_req = make_starlette_request(
                content_type="application/x-www-form-urlencoded",
                body=b"decision=approved&manager_comment=Approved+by+Manager+2",
                query_string=f"m={mgr2['m']}&sig={mgr2['sig']}".encode("utf-8"),
            )
            with patch("app.services.email_service.smtplib.SMTP", return_value=mock_cm):
                approve_resp = run_coro(
                    submit_approval_decision(
                        token,
                        form_req,
                        m=mgr2["m"],
                        sig=mgr2["sig"],
                        db=db,
                        email_service=email_svc,
                    )
                )
            self.assertEqual(approve_resp.status_code, 200)
            self.assertIn("Decided By:</strong> mgr2@example.com", approve_resp.body.decode("utf-8"))

            db.refresh(approval)
            db.refresh(ticket)
            self.assertEqual(approval.decision, "approved")
            self.assertEqual(approval.decided_by_email, "mgr2@example.com")
            self.assertEqual(ticket.status, "approved")

            # GET /api/tickets/{ref} surfaces decided_by_email without approval_token
            status_res = get_ticket_status("ESC-000201", db=db)
            self.assertEqual(status_res.latest_approval.decided_by_email, "mgr2@example.com")
            self.assertNotIn(token, status_res.model_dump_json())

            # Replay / duplicate decision returns 409 Conflict and GET shows already decided
            replay_get = get_approval_confirmation_page(
                token,
                choice="rejected",
                m=mgr2["m"],
                sig=mgr2["sig"],
                db=db,
            )
            self.assertEqual(replay_get.status_code, 200)
            self.assertIn("Decision Already Recorded", replay_get.body.decode("utf-8"))
            self.assertIn("mgr2@example.com", replay_get.body.decode("utf-8"))

            replay_post = make_starlette_request(
                body=json.dumps({"decision": "rejected"}).encode("utf-8"),
                query_string=f"m={mgr2['m']}&sig={mgr2['sig']}".encode("utf-8"),
            )
            with self.assertRaises(HTTPException) as ctx_dup:
                run_coro(submit_approval_decision(token, replay_post, m=mgr2["m"], sig=mgr2["sig"], db=db))
            self.assertEqual(ctx_dup.exception.status_code, 409)

    def test_multi_manager_valid_rejection_and_legacy_compatibility(self) -> None:
        with self.SessionLocal() as db:
            # 1. Personalized multi-manager rejection records deciding manager
            ticket = self._seed_ticket(db, ref="ESC-000202", priority="P4")
            approval = TicketApproval(
                ticket_id=ticket.id,
                manager_email="mgr1@example.com, mgr2@example.com",
                decision="pending",
                email_status="sent",
            )
            db.add(approval)
            db.commit()
            db.refresh(approval)

            sig1 = sign_manager_approval_identity(
                approval_token=approval.approval_token,
                manager_email="mgr1@example.com",
            )
            reject_req = make_starlette_request(
                body=json.dumps({"decision": "rejected", "manager_comment": "Budget frozen"}).encode("utf-8"),
                query_string=f"m=mgr1@example.com&sig={sig1}".encode("utf-8"),
            )
            resp = run_coro(
                submit_approval_decision(approval.approval_token, reject_req, m="mgr1@example.com", sig=sig1, db=db)
            )
            self.assertEqual(resp.status_code, 200)
            resp_json = json.loads(resp.body.decode("utf-8"))
            self.assertEqual(resp_json["ticket_status"], "rejected")
            self.assertEqual(resp_json["approval"]["decided_by_email"], "mgr1@example.com")

            # 2. Pre-HMAC multi-recipient pending approval without m/sig still decides safely with decided_by_email=None
            legacy_multi_ticket = EscalationTicket(
                ticket_reference="ESC-000203",
                conversation_id=ticket.conversation_id,
                employee_id=ticket.employee_id,
                source_agent="service_request_agent",
                original_issue="Pre-upgrade laptop request",
                escalation_recommended=True,
                escalation_reason="Routine service request.",
                priority="P4",
                policy_reference="KB-ESCALATION-005",
                structured_summary="Pre-upgrade laptop request summary.",
                status="open",
            )
            db.add(legacy_multi_ticket)
            db.flush()
            legacy_multi_approval = TicketApproval(
                ticket_id=legacy_multi_ticket.id,
                manager_email="mgr1@example.com, mgr2@example.com",
                decision="pending",
                email_status="sent",
            )
            db.add(legacy_multi_approval)
            db.commit()
            db.refresh(legacy_multi_approval)

            email_svc = self._make_email_service()
            mock_smtp_client = MagicMock()
            mock_cm = MagicMock()
            mock_cm.__enter__.return_value = mock_smtp_client
            mock_cm.__exit__.return_value = False
            legacy_req = make_starlette_request(
                body=json.dumps({"decision": "approved"}).encode("utf-8"),
            )
            with patch("app.services.email_service.smtplib.SMTP", return_value=mock_cm):
                legacy_resp = run_coro(
                    submit_approval_decision(
                        legacy_multi_approval.approval_token,
                        legacy_req,
                        db=db,
                        email_service=email_svc,
                    )
                )
            self.assertEqual(legacy_resp.status_code, 200)
            legacy_json = json.loads(legacy_resp.body.decode("utf-8"))
            self.assertIsNone(legacy_json["approval"]["decided_by_email"])

    def test_additive_migration_adds_decided_by_email_and_preserves_existing_rows(self) -> None:
        tmp_mig = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        mig_path = Path(tmp_mig.name)
        tmp_mig.close()

        mig_engine = create_engine(f"sqlite:///{mig_path}", connect_args={"check_same_thread": False})
        try:
            with mig_engine.begin() as conn:
                conn.execute(
                    text(
                        """
                        CREATE TABLE escalation_tickets (
                            id INTEGER PRIMARY KEY AUTOINCREMENT,
                            ticket_reference VARCHAR(32) NOT NULL UNIQUE,
                            source_agent VARCHAR(64) NOT NULL,
                            original_issue TEXT NOT NULL,
                            escalation_recommended BOOLEAN NOT NULL,
                            escalation_reason TEXT NOT NULL,
                            structured_summary TEXT NOT NULL,
                            status VARCHAR(32) NOT NULL,
                            created_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL
                        )
                        """
                    )
                )
                conn.execute(
                    text(
                        """
                        CREATE TABLE ticket_approvals (
                            id INTEGER PRIMARY KEY AUTOINCREMENT,
                            ticket_id INTEGER NOT NULL REFERENCES escalation_tickets(id) ON DELETE CASCADE,
                            manager_email VARCHAR(255) NOT NULL,
                            approval_token VARCHAR(128) NOT NULL UNIQUE,
                            decision VARCHAR(32) NOT NULL DEFAULT 'pending',
                            manager_comment TEXT,
                            email_status VARCHAR(32) NOT NULL DEFAULT 'pending',
                            email_error VARCHAR(255),
                            sent_at DATETIME,
                            decided_at DATETIME,
                            created_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL
                        )
                        """
                    )
                )
                conn.execute(
                    text(
                        "INSERT INTO escalation_tickets (id, ticket_reference, source_agent, original_issue, escalation_recommended, escalation_reason, structured_summary, status) "
                        "VALUES (1, 'ESC-000010', 'service_request_agent', 'Laptop request', 1, 'Reason', 'Summary', 'approved')"
                    )
                )
                conn.execute(
                    text(
                        "INSERT INTO ticket_approvals (id, ticket_id, manager_email, approval_token, decision, manager_comment, email_status) "
                        "VALUES (1, 1, 'old.mgr@example.com', 'legacy-existing-token-001', 'approved', 'Existing comment', 'sent')"
                    )
                )

            cols_before = {c["name"] for c in inspect(mig_engine).get_columns("ticket_approvals")}
            self.assertNotIn("decided_by_email", cols_before)

            migrated = apply_additive_migrations(mig_engine)
            self.assertTrue(migrated)

            # Second run is a clean idempotent no-op
            self.assertFalse(apply_additive_migrations(mig_engine))

            cols_after = {c["name"] for c in inspect(mig_engine).get_columns("ticket_approvals")}
            self.assertIn("decided_by_email", cols_after)

            with mig_engine.connect() as conn:
                row = conn.execute(
                    text("SELECT id, manager_email, decided_by_email, approval_token, decision, manager_comment, email_status FROM ticket_approvals WHERE id = 1")
                ).fetchone()
                self.assertIsNotNone(row)
                assert row is not None
                self.assertEqual(row[1], "old.mgr@example.com")
                self.assertIsNone(row[2])
                self.assertEqual(row[3], "legacy-existing-token-001")
                self.assertEqual(row[4], "approved")
                self.assertEqual(row[5], "Existing comment")
                self.assertEqual(row[6], "sent")
        finally:
            mig_engine.dispose()
            mig_path.unlink(missing_ok=True)

    def test_approved_decision_notifies_it_team_idempotently_and_preserves_approval_on_smtp_failure(
        self,
    ) -> None:
        email_svc = EmailService(
            host="smtp.gmail.com",
            port=587,
            username="helpdesk@example.com",
            password="hidden-app-password",
            from_email="helpdesk@example.com",
            use_tls=True,
            manager_emails="mgr1@example.com, mgr2@example.com",
            it_team_emails="it-team-1@example.com, it-team-2@example.com",
        )
        mock_smtp_client = MagicMock()
        mock_cm = MagicMock()
        mock_cm.__enter__.return_value = mock_smtp_client
        mock_cm.__exit__.return_value = False

        with self.SessionLocal() as db:
            # 1. Valid approval -> notifies IT_TEAM_EMAILS once with full fulfillment context
            ticket = EscalationTicket(
                ticket_reference="ESC-000301",
                source_agent="service_request_agent",
                original_issue="I need Adobe Photoshop installed on my laptop for project work.",
                escalation_recommended=True,
                escalation_reason="Software installation request requiring manager approval before IT fulfillment.",
                priority="P4",
                policy_reference="KB-ESCALATION-005",
                structured_summary="Software installation request for Adobe Photoshop on employee laptop.",
                status="open",
            )
            db.add(ticket)
            db.commit()
            db.refresh(ticket)

            with patch("app.services.email_service.smtplib.SMTP", return_value=mock_cm):
                request_ticket_approval(
                    "ESC-000301",
                    ApprovalRequestPayload(manager_email="mgr1@example.com"),
                    db=db,
                    email_service=email_svc,
                )
            self.assertEqual(mock_smtp_client.send_message.call_count, 1)

            approval = db.query(TicketApproval).filter(TicketApproval.ticket_id == ticket.id).one()
            sig_mgr1 = sign_manager_approval_identity(
                approval_token=approval.approval_token,
                manager_email="mgr1@example.com",
            )
            approve_req = make_starlette_request(
                body=json.dumps({"decision": "approved", "manager_comment": "Approved for Q4 deliverables"}).encode("utf-8"),
                query_string=f"m=mgr1@example.com&sig={sig_mgr1}".encode("utf-8"),
            )
            with patch("app.services.email_service.smtplib.SMTP", return_value=mock_cm):
                approve_resp = run_coro(
                    submit_approval_decision(
                        approval.approval_token,
                        approve_req,
                        m="mgr1@example.com",
                        sig=sig_mgr1,
                        db=db,
                        email_service=email_svc,
                    )
                )
            self.assertEqual(approve_resp.status_code, 200)
            self.assertEqual(mock_smtp_client.send_message.call_count, 2)

            it_notif = (
                db.query(TicketNotification)
                .filter_by(
                    ticket_id=ticket.id,
                    notification_type=MANAGER_APPROVED_IT_NOTIFICATION_TYPE,
                )
                .one()
            )
            self.assertEqual(it_notif.email_status, "sent")
            self.assertEqual(it_notif.recipients, "it-team-1@example.com, it-team-2@example.com")
            self.assertIsNotNone(it_notif.sent_at)

            it_msg = mock_smtp_client.send_message.call_args_list[1].args[0]
            self.assertEqual(it_msg["To"], "it-team-1@example.com, it-team-2@example.com")
            self.assertIn("ESC-000301", it_msg["Subject"])
            it_text = it_msg.get_payload()[0].get_content()
            self.assertIn("ESC-000301", it_text)
            self.assertIn("Adobe Photoshop", it_text)
            self.assertIn("I need Adobe Photoshop installed on my laptop for project work.", it_text)
            self.assertIn("Approved – Awaiting IT Action", it_text)
            self.assertIn("mgr1@example.com", it_text)
            self.assertIn("proceed with fulfillment", it_text)
            self.assertNotIn(approval.approval_token, it_text)

            # Duplicate/replayed POST and repeated helper invocation must NOT send another email
            replay_req = make_starlette_request(
                body=json.dumps({"decision": "approved"}).encode("utf-8"),
                query_string=f"m=mgr1@example.com&sig={sig_mgr1}".encode("utf-8"),
            )
            with self.assertRaises(HTTPException) as replay_ctx:
                run_coro(
                    submit_approval_decision(
                        approval.approval_token,
                        replay_req,
                        m="mgr1@example.com",
                        sig=sig_mgr1,
                        db=db,
                        email_service=email_svc,
                    )
                )
            self.assertEqual(replay_ctx.exception.status_code, 409)
            with patch("app.services.email_service.smtplib.SMTP", return_value=mock_cm):
                notify_it_team_for_approved_service_request(
                    db,
                    ticket_id=ticket.id,
                    approval_id=approval.id,
                    email_service=email_svc,
                )
            self.assertEqual(mock_smtp_client.send_message.call_count, 2)
            self.assertEqual(db.query(TicketNotification).filter_by(ticket_id=ticket.id).count(), 1)

            # 2. Rejected decision -> NO IT fulfillment notification sent
            rej_ticket = self._seed_ticket(db, ref="ESC-000302", priority="P4")
            with patch("app.services.email_service.smtplib.SMTP", return_value=mock_cm):
                request_ticket_approval(
                    "ESC-000302",
                    ApprovalRequestPayload(manager_email="mgr2@example.com"),
                    db=db,
                    email_service=email_svc,
                )
            rej_approval = db.query(TicketApproval).filter(TicketApproval.ticket_id == rej_ticket.id).one()
            sig_mgr2 = sign_manager_approval_identity(
                approval_token=rej_approval.approval_token,
                manager_email="mgr2@example.com",
            )
            rej_req = make_starlette_request(
                body=json.dumps({"decision": "rejected", "manager_comment": "Not needed"}).encode("utf-8"),
                query_string=f"m=mgr2@example.com&sig={sig_mgr2}".encode("utf-8"),
            )
            with patch("app.services.email_service.smtplib.SMTP", return_value=mock_cm):
                rej_resp = run_coro(
                    submit_approval_decision(
                        rej_approval.approval_token,
                        rej_req,
                        m="mgr2@example.com",
                        sig=sig_mgr2,
                        db=db,
                        email_service=email_svc,
                    )
                )
            self.assertEqual(rej_resp.status_code, 200)
            self.assertEqual(db.query(TicketNotification).filter_by(ticket_id=rej_ticket.id).count(), 0)
            # Only 1 new email sent (the manager approval request for ESC-000302, zero IT email)
            self.assertEqual(mock_smtp_client.send_message.call_count, 3)

            # 3. SMTP failure when sending IT fulfillment notification must NOT undo manager approval
            fail_ticket = EscalationTicket(
                ticket_reference="ESC-000303",
                source_agent="service_request_agent",
                original_issue="I need Figma installed on my laptop.",
                escalation_recommended=True,
                escalation_reason="Software installation request requiring manager approval before IT fulfillment.",
                priority="P4",
                policy_reference="KB-ESCALATION-005",
                structured_summary="Software installation request for Figma on employee laptop.",
                status="open",
            )
            db.add(fail_ticket)
            db.commit()
            db.refresh(fail_ticket)
            with patch("app.services.email_service.smtplib.SMTP", return_value=mock_cm):
                request_ticket_approval(
                    "ESC-000303",
                    ApprovalRequestPayload(manager_email="mgr1@example.com"),
                    db=db,
                    email_service=email_svc,
                )
            fail_approval = db.query(TicketApproval).filter(TicketApproval.ticket_id == fail_ticket.id).one()
            sig_fail = sign_manager_approval_identity(
                approval_token=fail_approval.approval_token,
                manager_email="mgr1@example.com",
            )
            fail_req = make_starlette_request(
                body=json.dumps({"decision": "approved"}).encode("utf-8"),
                query_string=f"m=mgr1@example.com&sig={sig_fail}".encode("utf-8"),
            )
            with patch(
                "app.services.email_service.smtplib.SMTP",
                side_effect=smtplib.SMTPConnectError(421, b"IT SMTP unavailable"),
            ):
                fail_resp = run_coro(
                    submit_approval_decision(
                        fail_approval.approval_token,
                        fail_req,
                        m="mgr1@example.com",
                        sig=sig_fail,
                        db=db,
                        email_service=email_svc,
                    )
                )
            self.assertEqual(fail_resp.status_code, 200)
            db.refresh(fail_approval)
            db.refresh(fail_ticket)
            self.assertEqual(fail_approval.decision, "approved")
            self.assertEqual(fail_approval.decided_by_email, "mgr1@example.com")
            self.assertEqual(fail_ticket.status, "approved")

            fail_notif = db.query(TicketNotification).filter_by(ticket_id=fail_ticket.id).one()
            self.assertEqual(fail_notif.notification_type, MANAGER_APPROVED_IT_NOTIFICATION_TYPE)
            self.assertEqual(fail_notif.email_status, "failed")
            self.assertIsNotNone(fail_notif.email_error)
            self.assertNotIn("hidden-app-password", fail_notif.email_error or "")


if __name__ == "__main__":
    unittest.main()
