"""Focused tests for Phase 5 manager email approval on service requests."""

import json
import os
import smtplib
import sys
import tempfile
from pathlib import Path
import unittest
from unittest.mock import MagicMock, patch

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from fastapi import HTTPException  # noqa: E402
from sqlalchemy import create_engine, event  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402
from starlette.requests import Request  # noqa: E402

from app.agents.escalation_agent import EscalationAgent  # noqa: E402
from app.database import (  # noqa: E402
    Base,
    EscalationTicket,
    TicketApproval,
    TicketNotification,
)
from app.orchestration.helpdesk_graph import HelpDeskOrchestrator  # noqa: E402
from app.routes.approvals import request_ticket_approval, submit_approval_decision  # noqa: E402
from app.routes.assistant import run_assistant  # noqa: E402
from app.schemas.assistant import AssistantFeedbackInput, AssistantRequest  # noqa: E402
from app.schemas.classification import ClassificationResponse  # noqa: E402
from app.schemas.retrieval import (  # noqa: E402
    RelevanceSummary,
    RetrievalResponse,
    RetrievedSource,
)
from app.schemas.service_request import ServiceRequestResponse  # noqa: E402
from app.schemas.troubleshooting import TroubleshootResponse  # noqa: E402
from app.services.email_service import EmailService  # noqa: E402
from app.services.groq_service import GroqCompletionResult  # noqa: E402
from app.services.notification_service import service_request_requires_manager_approval  # noqa: E402


def _run_coro(coro):
    try:
        while True:
            coro.send(None)
    except StopIteration as exc:
        return exc.value


def _make_json_request(payload: dict) -> Request:
    body = json.dumps(payload).encode("utf-8")
    scope = {
        "type": "http",
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/api/approvals/test/decision",
        "raw_path": b"/api/approvals/test/decision",
        "query_string": b"",
        "headers": [(b"content-type", b"application/json")],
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


def _make_smtp_mocks():
    mock_client = MagicMock()
    mock_cm = MagicMock()
    mock_cm.__enter__.return_value = mock_client
    mock_cm.__exit__.return_value = False
    return mock_client, mock_cm


class FakeEmbeddingService:
    def embed_text(self, _text: str) -> list[float]:
        return [0.1, 0.2, 0.3]


class FakeChromaService:
    def similarity_search(self, _vec: list[float], top_k: int = 3, where=None):
        return [
            {
                "similarity_score": 0.9,
                "metadata": {
                    "source_filename": "11_escalation_policies.pdf",
                    "page_number": 2,
                },
            }
        ]


class FakeGroqService:
    def generate_response(self, _prompt: str, **_kwargs) -> GroqCompletionResult:
        return GroqCompletionResult(content="Concise support handoff summary.", model="stub")


class ServiceRequestManagerApprovalTests(unittest.TestCase):
    """Verify Phase 5 manager approval selection, multi-manager dispatch, fallback, and safety."""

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
    def _build_orchestrator(
        *,
        intent: str = "service_request",
        request_category: str = "hardware_request",
        approval_requirements: list[str] | None = None,
        sr_escalation_recommended: bool = True,
        sr_sufficient_knowledge_found: bool = True,
        ts_escalation_recommended: bool = False,
    ) -> HelpDeskOrchestrator:
        src = RetrievedSource(
            chunk_id="kb-src-1",
            text="Service request procedure excerpt.",
            source_filename="10_service_request_procedures.pdf",
            page_number=1,
            category="service_request_procedures",
            chunk_index=0,
            similarity_score=0.91,
        )

        cls_agent = MagicMock()
        cls_agent.classify.return_value = ClassificationResponse(
            intent=intent,
            category="hardware" if intent == "service_request" else "network",
            priority="medium",
            next_agent="service_request_agent" if intent == "service_request" else "troubleshooting_agent",
            reason="Test classification",
        )

        ret_agent = MagicMock()
        ret_agent.retrieve.side_effect = lambda q, **_kwargs: RetrievalResponse(
            query=q,
            answer="Retrieved excerpt.",
            sufficient_knowledge_found=True,
            escalation_recommended=False,
            relevance=RelevanceSummary(
                threshold=0.45,
                top_similarity_score=0.91,
                candidates_checked=2,
                relevant_count=1,
            ),
            sources=[src],
        )

        ts_agent = MagicMock()
        ts_agent.generate_troubleshooting_guide.side_effect = lambda q, _ret: TroubleshootResponse(
            query=q,
            summary="Technical troubleshooting steps.",
            steps=["1. Restart adapter."],
            safety_warnings=[],
            verification="Check connection.",
            sufficient_knowledge_found=True,
            escalation_recommended=ts_escalation_recommended,
            escalation_guidance="Escalate to IT if unresolved.",
            citations=["02_network_troubleshooting.pdf (Page 1)"],
            sources=[src],
        )

        sr_agent = MagicMock()
        sr_agent.process_service_request.side_effect = lambda q, _ret: ServiceRequestResponse(
            query=q,
            request_category=request_category,
            summary="Service request guidance (10_service_request_procedures.pdf, Page 1).",
            required_information=["Business purpose"],
            approval_requirements=list(approval_requirements or []),
            next_steps=["1. Follow documented service request process."]
            if sr_sufficient_knowledge_found
            else [],
            sufficient_knowledge_found=sr_sufficient_knowledge_found,
            escalation_recommended=sr_escalation_recommended,
            escalation_guidance="Submit request per policy.",
            citations=["10_service_request_procedures.pdf (Page 1)"],
            sources=[src],
        )

        esc_agent = EscalationAgent(
            embedding_service=FakeEmbeddingService(),  # type: ignore[arg-type]
            chroma_service=FakeChromaService(),  # type: ignore[arg-type]
            groq_service=FakeGroqService(),  # type: ignore[arg-type]
        )

        return HelpDeskOrchestrator(
            classification_agent=cls_agent,
            retrieval_agent=ret_agent,
            troubleshooting_agent=ts_agent,
            service_request_agent=sr_agent,
            escalation_agent=esc_agent,
        )

    @staticmethod
    def _build_email_service(
        *,
        manager_emails: str = "mgr1@example.test, mgr2@example.test",
        it_team_emails: str = "it@example.test",
        password: str = "phase5-secret-pw",
    ) -> EmailService:
        return EmailService(
            host="smtp.example.test",
            port=587,
            username="noreply@example.test",
            password=password,
            from_email="noreply@example.test",
            use_tls=True,
            manager_emails=manager_emails,
            it_team_emails=it_team_emails,
        )

    def test_service_request_requiring_manager_approval_notifies_managers_and_not_it(self) -> None:
        orchestrator = self._build_orchestrator(
            intent="service_request",
            request_category="hardware_request",
            approval_requirements=["Manager approval required"],
            sr_escalation_recommended=True,
        )
        email_service = self._build_email_service(
            manager_emails="mgr1@example.test, mgr2@example.test, MGR1@example.test"
        )
        mock_client, mock_cm = _make_smtp_mocks()

        with (
            self.SessionLocal() as db,
            patch("app.services.email_service.smtplib.SMTP", return_value=mock_cm),
        ):
            res = run_assistant(
                AssistantRequest(query="New laptop request for engineering role"),
                db=db,
                orchestrator=orchestrator,
                email_service=email_service,
            )

            self.assertIsNotNone(res.escalation)
            assert res.escalation is not None
            self.assertEqual(res.escalation.ticket.ticket_status, "created")
            self.assertEqual(res.escalation.priority, "P4")

            ticket = db.query(EscalationTicket).one()
            # No automatic broadcast to all managers on creation.
            self.assertEqual(ticket.status, "open")
            self.assertEqual(db.query(TicketNotification).count(), 0)
            self.assertEqual(db.query(TicketApproval).count(), 0)
            self.assertEqual(mock_client.send_message.call_count, 0)

            from app.routes.approvals import get_available_managers, get_ticket_status
            from app.schemas.approval import ApprovalRequestPayload

            managers_res = get_available_managers(email_service=email_service)
            self.assertEqual(managers_res.managers, ["mgr1@example.test", "mgr2@example.test"])
            status_res = get_ticket_status(ticket.ticket_reference, db=db, email_service=email_service)
            self.assertEqual(status_res.available_managers, ["mgr1@example.test", "mgr2@example.test"])

            # Missing or arbitrary unconfigured manager must be rejected cleanly.
            with self.assertRaises(HTTPException) as missing_ctx:
                request_ticket_approval(ticket.ticket_reference, None, db=db, email_service=email_service)
            self.assertEqual(missing_ctx.exception.status_code, 400)
            with self.assertRaises(HTTPException) as invalid_ctx:
                request_ticket_approval(
                    ticket.ticket_reference,
                    ApprovalRequestPayload(manager_email="outsider@evil.test"),
                    db=db,
                    email_service=email_service,
                )
            self.assertEqual(invalid_ctx.exception.status_code, 400)
            self.assertEqual(db.query(TicketApproval).count(), 0)
            self.assertEqual(mock_client.send_message.call_count, 0)

            # Employee selects one allowlisted manager -> email sent ONLY to that selected manager.
            req_res = request_ticket_approval(
                ticket.ticket_reference,
                ApprovalRequestPayload(manager_email="mgr2@example.test"),
                db=db,
                email_service=email_service,
            )
            self.assertEqual(req_res.ticket_status, "pending_approval")

            approval = db.query(TicketApproval).one()
            self.assertEqual(approval.email_status, "sent")
            self.assertEqual(approval.decision, "pending")
            self.assertEqual(approval.manager_email, "mgr2@example.test")
            self.assertGreaterEqual(len(approval.approval_token), 32)

            # Only 1 email sent, and it carries personalized HMAC-signed links for mgr2.
            self.assertEqual(mock_client.send_message.call_count, 1)
            sent_msg = mock_client.send_message.call_args_list[0].args[0]
            self.assertIn(ticket.ticket_reference, sent_msg["Subject"])
            self.assertEqual(sent_msg["To"], "mgr2@example.test")
            plain_body = sent_msg.get_payload()[0].get_content()
            self.assertIn(f"/api/approvals/{approval.approval_token}", plain_body)
            self.assertIn("sig=", plain_body)

            # First manager decision with signed link/sole recipient records decided_by_email; duplicate returns 409 Conflict.
            approve_req = _make_json_request({"decision": "approved", "manager_comment": "Approved"})
            approve_resp = _run_coro(
                submit_approval_decision(
                    approval.approval_token,
                    approve_req,
                    db=db,
                    email_service=email_service,
                )
            )
            self.assertEqual(approve_resp.status_code, 200)
            db.refresh(ticket)
            db.refresh(approval)
            self.assertEqual(ticket.status, "approved")
            self.assertEqual(approval.decided_by_email, "mgr2@example.test")

            # Post-approval IT fulfillment notification was sent cleanly
            it_notif = (
                db.query(TicketNotification)
                .filter_by(ticket_id=ticket.id, notification_type="it_fulfillment")
                .one()
            )
            self.assertEqual(it_notif.email_status, "sent")
            self.assertEqual(it_notif.recipients, "it@example.test")

            dup_req = _make_json_request({"decision": "rejected"})
            with self.assertRaises(HTTPException) as dup_ctx:
                _run_coro(
                    submit_approval_decision(
                        approval.approval_token,
                        dup_req,
                        db=db,
                        email_service=email_service,
                    )
                )
            self.assertEqual(dup_ctx.exception.status_code, 409)

    def test_service_request_without_manager_approval_sends_no_manager_or_it_emails(self) -> None:
        email_service = self._build_email_service()
        mock_client, mock_cm = _make_smtp_mocks()

        for category, reqs, query_text in (
            ("printer_access", [], "Printer access request for third floor printer"),
            ("equipment_return", [], "Equipment return request for old monitor"),
            ("shared_folder", ["Folder owner approval required"], "Shared folder access for team docs"),
        ):
            orchestrator = self._build_orchestrator(
                intent="service_request",
                request_category=category,
                approval_requirements=reqs,
                sr_escalation_recommended=True,
            )
            with (
                self.SessionLocal() as db,
                patch("app.services.email_service.smtplib.SMTP", return_value=mock_cm) as mock_smtp,
            ):
                res = run_assistant(
                    AssistantRequest(query=query_text),
                    db=db,
                    orchestrator=orchestrator,
                    email_service=email_service,
                )
                self.assertIsNotNone(res.escalation)
                mock_smtp.assert_not_called()
                mock_client.send_message.assert_not_called()
                self.assertEqual(db.query(TicketApproval).count(), 0)
                self.assertEqual(db.query(TicketNotification).count(), 0)
                for row in db.query(EscalationTicket).all():
                    self.assertEqual(row.status, "open")

    def test_legacy_manager_email_fallback_and_multi_manager_route_behavior(self) -> None:
        mock_client, mock_cm = _make_smtp_mocks()

        with self.SessionLocal() as db:
            ticket = EscalationTicket(
                ticket_reference="ESC-000501",
                source_agent="service_request_agent",
                original_issue="VPN access request requiring manager approval",
                escalation_recommended=True,
                escalation_reason="Routine IT service request requiring details collection and approval.",
                priority="P4",
                policy_reference="KB-ESCALATION-005 (11_escalation_policies.pdf, Pages 1-2)",
                structured_summary="VPN access request awaiting manager approval.",
                status="open",
            )
            db.add(ticket)
            db.commit()

            # Legacy fallback when only MANAGER_EMAIL is configured in environment.
            with patch.object(EmailService, "_load_env"), patch.dict(
                os.environ,
                {
                    "SMTP_HOST": "smtp.example.test",
                    "SMTP_PORT": "587",
                    "SMTP_USERNAME": "noreply@example.test",
                    "SMTP_PASSWORD": "legacy-secret-password",
                    "SMTP_FROM_EMAIL": "noreply@example.test",
                    "MANAGER_EMAIL": "legacy-manager@example.test",
                },
                clear=True,
            ):
                legacy_email_service = EmailService()
                from app.schemas.approval import ApprovalRequestPayload

                with patch("app.services.email_service.smtplib.SMTP", return_value=mock_cm):
                    res = request_ticket_approval(
                        "ESC-000501",
                        ApprovalRequestPayload(manager_email="legacy-manager@example.test"),
                        db=db,
                        email_service=legacy_email_service,
                    )

                self.assertEqual(res.ticket_status, "pending_approval")
                self.assertEqual(res.approval.manager_email, "legacy-manager@example.test")
                sent_msg = mock_client.send_message.call_args.args[0]
                self.assertEqual(sent_msg["To"], "legacy-manager@example.test")

    def test_email_failure_preserves_ticket_and_allows_safe_retry(self) -> None:
        secret = "manager-smtp-secret-42"
        orchestrator = self._build_orchestrator(
            intent="service_request",
            request_category="vpn_access",
            approval_requirements=["Record business justification and manager approval"],
            sr_escalation_recommended=True,
        )
        email_service = self._build_email_service(password=secret)
        mock_client, mock_cm = _make_smtp_mocks()

        from app.schemas.approval import ApprovalRequestPayload

        with self.SessionLocal() as db:
            res = run_assistant(
                AssistantRequest(query="VPN access request for remote engineering"),
                db=db,
                orchestrator=orchestrator,
                email_service=email_service,
            )
            self.assertIsNotNone(res.escalation)
            assert res.escalation is not None
            ticket = db.query(EscalationTicket).one()
            self.assertEqual(ticket.status, "open")

            with patch(
                "app.services.email_service.smtplib.SMTP",
                side_effect=smtplib.SMTPConnectError(421, b"Temporary outage"),
            ):
                with self.assertRaises(HTTPException) as err_ctx:
                    request_ticket_approval(
                        ticket.ticket_reference,
                        ApprovalRequestPayload(manager_email="mgr1@example.test"),
                        db=db,
                        email_service=email_service,
                    )
                self.assertEqual(err_ctx.exception.status_code, 502)

            approval = db.query(TicketApproval).one()
            self.assertEqual(approval.email_status, "failed")
            self.assertEqual(approval.decision, "pending")
            self.assertNotIn(secret, approval.email_error or "")

            # Retry via approval route succeeds without creating a duplicate pending row.
            with patch("app.services.email_service.smtplib.SMTP", return_value=mock_cm):
                retry_res = request_ticket_approval(
                    ticket.ticket_reference,
                    ApprovalRequestPayload(manager_email="mgr1@example.test"),
                    db=db,
                    email_service=email_service,
                )

            self.assertEqual(retry_res.ticket_status, "pending_approval")
            self.assertEqual(db.query(TicketApproval).count(), 1)
            self.assertEqual(retry_res.approval.email_status, "sent")
            self.assertEqual(retry_res.approval.manager_email, "mgr1@example.test")

    def test_technical_escalation_stays_on_it_team_never_manager_approval(self) -> None:
        orchestrator = self._build_orchestrator(
            intent="technical_issue",
            ts_escalation_recommended=True,
        )
        email_service = self._build_email_service(
            manager_emails="mgr1@example.test",
            it_team_emails="it@example.test",
        )
        mock_client, mock_cm = _make_smtp_mocks()

        with (
            self.SessionLocal() as db,
            patch("app.services.email_service.smtplib.SMTP", return_value=mock_cm),
        ):
            res = run_assistant(
                AssistantRequest(query="Corporate Wi-Fi broken even after adapter reset"),
                db=db,
                orchestrator=orchestrator,
                email_service=email_service,
            )

            self.assertIsNotNone(res.escalation)
            self.assertEqual(db.query(TicketNotification).count(), 1)
            self.assertEqual(db.query(TicketApproval).count(), 0)
            mock_client.send_message.assert_called_once()
            self.assertEqual(
                mock_client.send_message.call_args.kwargs.get("to_addrs"),
                ["it@example.test"],
            )

            tech_ticket = db.query(EscalationTicket).one()
            self.assertFalse(service_request_requires_manager_approval(ticket=tech_ticket))

    def test_natural_language_laptop_feedback_and_human_escalation_route_to_managers_not_it(self) -> None:
        orchestrator = self._build_orchestrator(intent="service_request")
        email_service = self._build_email_service(
            manager_emails="mgr1@example.test, mgr2@example.test",
            it_team_emails="it@example.test",
        )
        mock_client, mock_cm = _make_smtp_mocks()

        with (
            self.SessionLocal() as db,
            patch("app.services.email_service.smtplib.SMTP", return_value=mock_cm),
        ):
            # 1. Exact ESC-000015 phrasing submitted via unresolved feedback follow-up (no manual context hints)
            fb_res = run_assistant(
                AssistantRequest(
                    query="I need a new laptop for my project because my current laptop is not sufficient for my work.",
                    feedback=AssistantFeedbackInput(resolution_status="unresolved", rating=1),
                    classification_intent="service_request",
                    service_request_category="hardware_request",
                    approval_requirements=["Manager approval required"],
                ),
                db=db,
                orchestrator=orchestrator,
                email_service=email_service,
            )
            self.assertIsNotNone(fb_res.escalation)
            assert fb_res.escalation is not None
            self.assertEqual(fb_res.escalation.priority, "P4")
            self.assertIn("KB-ESCALATION-005", fb_res.escalation.policy_reference or "")

            # 2. Human escalation on natural-language laptop request even without optional context hints
            human_res = run_assistant(
                AssistantRequest(
                    query="I need a new laptop for my project because my current laptop is not sufficient for my work.",
                    user_requested_human=True,
                ),
                db=db,
                orchestrator=orchestrator,
                email_service=email_service,
            )
            self.assertIsNotNone(human_res.escalation)
            assert human_res.escalation is not None
            self.assertEqual(human_res.escalation.priority, "P4")
            self.assertIn("KB-ESCALATION-005", human_res.escalation.policy_reference or "")

            self.assertEqual(db.query(TicketNotification).count(), 0)
            self.assertEqual(db.query(TicketApproval).count(), 0)
            self.assertEqual(mock_client.send_message.call_count, 0)

            from app.schemas.approval import ApprovalRequestPayload

            request_ticket_approval(
                fb_res.escalation.ticket.ticket_id,
                ApprovalRequestPayload(manager_email="mgr1@example.test"),
                db=db,
                email_service=email_service,
            )
            request_ticket_approval(
                human_res.escalation.ticket.ticket_id,
                ApprovalRequestPayload(manager_email="mgr2@example.test"),
                db=db,
                email_service=email_service,
            )

            self.assertEqual(db.query(TicketNotification).count(), 0)
            self.assertEqual(db.query(TicketApproval).count(), 2)
            self.assertEqual(mock_client.send_message.call_count, 2)
            sent_recipients = [
                call_args.args[0]["To"]
                for call_args in mock_client.send_message.call_args_list
            ]
            self.assertEqual(
                sent_recipients,
                [
                    "mgr1@example.test",
                    "mgr2@example.test",
                ],
            )

    def test_software_installation_follows_kb_approval_requirements_and_technical_laptop_fault_stays_it(self) -> None:
        orchestrator = self._build_orchestrator(intent="service_request")
        email_service = self._build_email_service(
            manager_emails="mgr1@example.test",
            it_team_emails="it@example.test",
        )
        mock_client, mock_cm = _make_smtp_mocks()

        with (
            self.SessionLocal() as db,
            patch("app.services.email_service.smtplib.SMTP", return_value=mock_cm),
        ):
            # 1. Software installation WITH manager approval requirement -> MANAGER_EMAILS
            sw_mgr = run_assistant(
                AssistantRequest(
                    query="I need software installation for Autodesk Revit",
                    user_requested_human=True,
                    classification_intent="service_request",
                    service_request_category="software_installation",
                    approval_requirements=["Manager approval required before IT installs"],
                ),
                db=db,
                orchestrator=orchestrator,
                email_service=email_service,
            )
            self.assertEqual(sw_mgr.escalation.priority, "P4")
            self.assertEqual(db.query(TicketApproval).count(), 0)
            self.assertEqual(db.query(TicketNotification).count(), 0)

            # 2. Software installation with catalog/license wording STILL awaits selected manager approval
            sw_cat = run_assistant(
                AssistantRequest(
                    query="I need software installation for VS Code",
                    feedback=AssistantFeedbackInput(resolution_status="unresolved", rating=2),
                    classification_intent="service_request",
                    service_request_category="software_installation",
                    approval_requirements=["Catalog or license approval before IT installs"],
                ),
                db=db,
                orchestrator=orchestrator,
                email_service=email_service,
            )
            self.assertEqual(sw_cat.escalation.priority, "P4")
            self.assertEqual(db.query(TicketApproval).count(), 0)
            self.assertEqual(db.query(TicketNotification).count(), 0)

            from app.schemas.approval import ApprovalRequestPayload

            request_ticket_approval(
                sw_mgr.escalation.ticket.ticket_id,
                ApprovalRequestPayload(manager_email="mgr1@example.test"),
                db=db,
                email_service=email_service,
            )
            request_ticket_approval(
                sw_cat.escalation.ticket.ticket_id,
                ApprovalRequestPayload(manager_email="mgr1@example.test"),
                db=db,
                email_service=email_service,
            )

            # 3. Genuine technical laptop fault -> P3 technical escalation -> IT_TEAM_EMAILS
            tech_fault = run_assistant(
                AssistantRequest(
                    query="My laptop is broken and not charging at all",
                    feedback=AssistantFeedbackInput(resolution_status="unresolved", rating=1),
                    attempted_steps=["Tried another outlet", "Checked power cable", "Held power button"],
                    failed_attempts=3,
                ),
                db=db,
                orchestrator=orchestrator,
                email_service=email_service,
            )
            self.assertEqual(tech_fault.escalation.priority, "P3")
            self.assertIn("KB-ESCALATION-004", tech_fault.escalation.policy_reference or "")

            # 4. Critical phishing incident even mentioning laptop -> P1 immediate IT/Security alert
            sec_inc = run_assistant(
                AssistantRequest(
                    query="I clicked a phishing link and suspect malware on my new laptop",
                ),
                db=db,
                orchestrator=orchestrator,
                email_service=email_service,
            )
            self.assertEqual(sec_inc.escalation.priority, "P1")
            self.assertIn("KB-ESCALATION-001", sec_inc.escalation.policy_reference or "")

            # Only the 2 software manager approvals + 2 technical/security IT alerts sent (4 total SMTP sends)
            self.assertEqual(db.query(TicketApproval).count(), 2)
            self.assertEqual(db.query(TicketNotification).filter_by(email_status="sent").count(), 2)
            self.assertEqual(mock_client.send_message.call_count, 4)

    def test_new_software_install_purchase_already_approved_and_software_malfunction_routing(
        self,
    ) -> None:
        orchestrator = self._build_orchestrator(intent="service_request")
        email_service = self._build_email_service(
            manager_emails="mgr1@example.test,mgr2@example.test",
            it_team_emails="it@example.test",
        )
        mock_client, mock_cm = _make_smtp_mocks()

        with (
            self.SessionLocal() as db,
            patch("app.services.email_service.smtplib.SMTP", return_value=mock_cm),
        ):
            # 1. New software installation requiring business authorization -> MANAGER_EMAILS (HMAC + decided_by_email)
            new_sw = run_assistant(
                AssistantRequest(
                    query="I need a new software installation for Tableau Desktop",
                    user_requested_human=True,
                    classification_intent="service_request",
                    service_request_category="software_installation",
                    approval_requirements=["Catalog or license approval before IT installs"],
                ),
                db=db,
                orchestrator=orchestrator,
                email_service=email_service,
            )
            self.assertEqual(new_sw.escalation.priority, "P4")
            self.assertIn("KB-ESCALATION-005", new_sw.escalation.policy_reference or "")
            new_sw_ticket = (
                db.query(EscalationTicket)
                .filter_by(id=new_sw.escalation.ticket.database_id)
                .one()
            )
            self.assertEqual(new_sw_ticket.status, "open")
            self.assertEqual(
                db.query(TicketApproval).filter_by(ticket_id=new_sw_ticket.id).count(),
                0,
            )

            from app.routes.approvals import get_ticket_status
            from app.schemas.approval import ApprovalRequestPayload
            from app.services.notification_service import sign_manager_approval_identity

            request_ticket_approval(
                new_sw_ticket.ticket_reference,
                ApprovalRequestPayload(manager_email="mgr2@example.test"),
                db=db,
                email_service=email_service,
            )
            db.refresh(new_sw_ticket)
            self.assertEqual(new_sw_ticket.status, "pending_approval")
            new_sw_approval = (
                db.query(TicketApproval).filter_by(ticket_id=new_sw_ticket.id).one()
            )
            self.assertEqual(new_sw_approval.email_status, "sent")
            self.assertEqual(new_sw_approval.manager_email, "mgr2@example.test")
            self.assertEqual(
                db.query(TicketNotification).filter_by(ticket_id=new_sw_ticket.id).count(),
                0,
            )

            # Complete manager approval with HMAC-signed link and verify decided_by_email + first-decision-wins
            status_res = get_ticket_status(new_sw_ticket.ticket_reference, db=db, email_service=email_service)
            self.assertEqual(status_res.status, "pending_approval")

            sig_mgr2 = sign_manager_approval_identity(
                approval_token=new_sw_approval.approval_token,
                manager_email="mgr2@example.test",
            )
            approve_req = _make_json_request(
                {"decision": "approved", "manager_comment": "Approved for BI reporting"}
            )
            approve_res = _run_coro(
                submit_approval_decision(
                    new_sw_approval.approval_token,
                    approve_req,
                    m="mgr2@example.test",
                    sig=sig_mgr2,
                    db=db,
                    email_service=email_service,
                )
            )
            self.assertEqual(approve_res.status_code, 200)
            db.refresh(new_sw_approval)
            db.refresh(new_sw_ticket)
            self.assertEqual(new_sw_approval.decision, "approved")
            self.assertEqual(new_sw_approval.decided_by_email, "mgr2@example.test")
            self.assertEqual(new_sw_ticket.status, "approved")
            self.assertEqual(
                db.query(TicketNotification)
                .filter_by(ticket_id=new_sw_ticket.id, notification_type="it_fulfillment", email_status="sent")
                .count(),
                1,
            )

            replay_req = _make_json_request({"decision": "rejected"})
            with self.assertRaises(HTTPException) as replay_ctx:
                _run_coro(
                    submit_approval_decision(
                        new_sw_approval.approval_token,
                        replay_req,
                        m="mgr2@example.test",
                        sig=sig_mgr2,
                        db=db,
                        email_service=email_service,
                    )
                )
            self.assertEqual(replay_ctx.exception.status_code, 409)

            # 2. New software/license purchase request -> open until selected manager, then 1 email only
            license_purchase = run_assistant(
                AssistantRequest(
                    query="I need to purchase a new software license for Figma Pro",
                    user_requested_human=True,
                    classification_intent="service_request",
                    service_request_category="software_license",
                    approval_requirements=[
                        "Record license request and approval; no license available: procurement review"
                    ],
                ),
                db=db,
                orchestrator=orchestrator,
                email_service=email_service,
            )
            self.assertEqual(license_purchase.escalation.priority, "P4")
            purchase_ticket = (
                db.query(EscalationTicket)
                .filter_by(id=license_purchase.escalation.ticket.database_id)
                .one()
            )
            self.assertEqual(purchase_ticket.status, "open")
            request_ticket_approval(
                purchase_ticket.ticket_reference,
                ApprovalRequestPayload(manager_email="mgr1@example.test"),
                db=db,
                email_service=email_service,
            )
            db.refresh(purchase_ticket)
            self.assertEqual(purchase_ticket.status, "pending_approval")
            self.assertEqual(
                db.query(TicketApproval).filter_by(ticket_id=purchase_ticket.id).count(),
                1,
            )
            self.assertEqual(
                db.query(TicketNotification).filter_by(ticket_id=purchase_ticket.id).count(),
                0,
            )

            # 3. Already-approved software installation -> IT team directly (NO manager approval)
            already_approved = run_assistant(
                AssistantRequest(
                    query="Please install already-approved software Zoom Workplace on my laptop",
                    user_requested_human=True,
                    classification_intent="service_request",
                    service_request_category="software_installation",
                    approval_requirements=[
                        "Already approved in catalog; route directly to IT installation team"
                    ],
                ),
                db=db,
                orchestrator=orchestrator,
                email_service=email_service,
            )
            self.assertEqual(already_approved.escalation.priority, "P4")
            already_ticket = (
                db.query(EscalationTicket)
                .filter_by(id=already_approved.escalation.ticket.database_id)
                .one()
            )
            self.assertEqual(already_ticket.status, "open")
            self.assertEqual(
                db.query(TicketApproval).filter_by(ticket_id=already_ticket.id).count(),
                0,
            )
            already_notif = (
                db.query(TicketNotification).filter_by(ticket_id=already_ticket.id).one()
            )
            self.assertEqual(already_notif.email_status, "sent")
            self.assertEqual(already_notif.recipients, "it@example.test")

            # 4. Universal rule: software installation triggers manager approval even when license-owner wording appears
            owner_only = run_assistant(
                AssistantRequest(
                    query="Need standard software installation for Git",
                    user_requested_human=True,
                    classification_intent="service_request",
                    service_request_category="software_installation",
                    approval_requirements=["License-owner approval required before IT installs"],
                ),
                db=db,
                orchestrator=orchestrator,
                email_service=email_service,
            )
            self.assertEqual(owner_only.escalation.priority, "P4")
            from app.schemas.approval import ApprovalRequestPayload

            request_ticket_approval(
                owner_only.escalation.ticket.ticket_id,
                ApprovalRequestPayload(manager_email="mgr1@example.test"),
                db=db,
                email_service=email_service,
            )
            self.assertEqual(
                db.query(TicketApproval)
                .filter_by(ticket_id=owner_only.escalation.ticket.database_id)
                .count(),
                1,
            )

            # 5. Software access request following KB requirements (folder-owner-only vs manager)
            access_owner = run_assistant(
                AssistantRequest(
                    query="I need shared folder access to finance archive",
                    user_requested_human=True,
                    classification_intent="service_request",
                    service_request_category="shared_folder",
                    approval_requirements=["Folder owner approval required"],
                ),
                db=db,
                orchestrator=orchestrator,
                email_service=email_service,
            )
            self.assertEqual(
                db.query(TicketApproval)
                .filter_by(ticket_id=access_owner.escalation.ticket.database_id)
                .count(),
                0,
            )

            # 6. Existing software malfunction / crashing / error -> P3 technical escalation -> IT_TEAM_EMAILS
            malfunction_orch = self._build_orchestrator(intent="technical_issue")
            sw_bug = run_assistant(
                AssistantRequest(
                    query="Slack desktop software keeps crashing with an error on launch",
                    feedback=AssistantFeedbackInput(resolution_status="unresolved", rating=1),
                    attempted_steps=[
                        "Restarted application",
                        "Cleared cache",
                        "Reinstalled client",
                    ],
                    failed_attempts=3,
                ),
                db=db,
                orchestrator=malfunction_orch,
                email_service=email_service,
            )
            self.assertEqual(sw_bug.escalation.priority, "P3")
            self.assertIn("KB-ESCALATION-004", sw_bug.escalation.policy_reference or "")
            self.assertEqual(
                db.query(TicketApproval)
                .filter_by(ticket_id=sw_bug.escalation.ticket.database_id)
                .count(),
                0,
            )
            bug_notif = (
                db.query(TicketNotification)
                .filter_by(ticket_id=sw_bug.escalation.ticket.database_id)
                .one()
            )
            self.assertEqual(bug_notif.email_status, "sent")
            self.assertEqual(bug_notif.recipients, "it@example.test")

    def test_adobe_photoshop_installation_with_insufficient_kb_and_natural_phrasings_triggers_manager_approval(
        self,
    ) -> None:
        # Exact ESC-000024 scenario: ServiceRequestAgent returned unsupported_request + sufficient_knowledge_found=False + []
        insufficient_orch = self._build_orchestrator(
            intent="service_request",
            request_category="unsupported_request",
            approval_requirements=[],
            sr_escalation_recommended=True,
            sr_sufficient_knowledge_found=False,
        )
        # Alternate run where KB-SERVICE-001 was retrieved with catalog/license phrasing
        kb_catalog_orch = self._build_orchestrator(
            intent="service_request",
            request_category="software_installation",
            approval_requirements=["Catalog or license approval before IT installs"],
            sr_escalation_recommended=True,
            sr_sufficient_knowledge_found=True,
        )
        email_service = self._build_email_service(
            manager_emails="mgr1@example.test,mgr2@example.test",
            it_team_emails="it@example.test",
        )
        mock_client, mock_cm = _make_smtp_mocks()

        photoshop_query = (
            "I need Adobe Photoshop installed on my laptop for my project work. "
            "It is not currently installed."
        )

        with (
            self.SessionLocal() as db,
            patch("app.services.email_service.smtplib.SMTP", return_value=mock_cm),
        ):
            # 1. Insufficient-KB Adobe Photoshop request -> P4, MANAGER_EMAILS TicketApproval, 0 IT_TEAM_EMAILS
            res_insufficient = run_assistant(
                AssistantRequest(query=photoshop_query),
                db=db,
                orchestrator=insufficient_orch,
                email_service=email_service,
            )
            self.assertIsNotNone(res_insufficient.escalation)
            self.assertEqual(res_insufficient.escalation.priority, "P4")
            t1 = (
                db.query(EscalationTicket)
                .filter_by(id=res_insufficient.escalation.ticket.database_id)
                .one()
            )
            self.assertEqual(t1.status, "open")
            self.assertEqual(db.query(TicketApproval).filter_by(ticket_id=t1.id).count(), 0)
            self.assertEqual(
                db.query(TicketNotification).filter_by(ticket_id=t1.id).count(),
                0,
            )

            from app.schemas.approval import ApprovalRequestPayload
            from app.services.notification_service import sign_manager_approval_identity

            request_ticket_approval(
                t1.ticket_reference,
                ApprovalRequestPayload(manager_email="mgr1@example.test"),
                db=db,
                email_service=email_service,
            )
            db.refresh(t1)
            self.assertEqual(t1.status, "pending_approval")
            app1 = db.query(TicketApproval).filter_by(ticket_id=t1.id).one()
            self.assertEqual(app1.email_status, "sent")
            self.assertEqual(app1.manager_email, "mgr1@example.test")

            # Personalized HMAC-signed link approval records decided_by_email and enforces first-decision-wins
            sig_mgr1 = sign_manager_approval_identity(
                approval_token=app1.approval_token,
                manager_email="mgr1@example.test",
            )
            approve_res = _run_coro(
                submit_approval_decision(
                    app1.approval_token,
                    _make_json_request({"decision": "approved", "manager_comment": "Approved for project"}),
                    m="mgr1@example.test",
                    sig=sig_mgr1,
                    db=db,
                    email_service=email_service,
                )
            )
            self.assertEqual(approve_res.status_code, 200)
            db.refresh(app1)
            db.refresh(t1)
            self.assertEqual(app1.decided_by_email, "mgr1@example.test")
            self.assertEqual(t1.status, "approved")

            with self.assertRaises(HTTPException) as replay_ctx:
                _run_coro(
                    submit_approval_decision(
                        app1.approval_token,
                        _make_json_request({"decision": "rejected"}),
                        m="mgr1@example.test",
                        sig=sig_mgr1,
                        db=db,
                        email_service=email_service,
                    )
                )
            self.assertEqual(replay_ctx.exception.status_code, 409)

            # 2. Same Adobe Photoshop query with KB catalog requirement phrasing -> awaits selected manager
            res_kb = run_assistant(
                AssistantRequest(query=photoshop_query),
                db=db,
                orchestrator=kb_catalog_orch,
                email_service=email_service,
            )
            t2 = (
                db.query(EscalationTicket)
                .filter_by(id=res_kb.escalation.ticket.database_id)
                .one()
            )
            self.assertEqual(t2.status, "open")
            request_ticket_approval(
                t2.ticket_reference,
                ApprovalRequestPayload(manager_email="mgr2@example.test"),
                db=db,
                email_service=email_service,
            )
            db.refresh(t2)
            self.assertEqual(t2.status, "pending_approval")
            self.assertEqual(db.query(TicketApproval).filter_by(ticket_id=t2.id).count(), 1)
            self.assertEqual(db.query(TicketNotification).filter_by(ticket_id=t2.id).count(), 0)

            # 3. Direct laptop install phrasing ("Install Photoshop on my laptop") -> single selected manager
            res_laptop = run_assistant(
                AssistantRequest(query="Install Photoshop on my laptop"),
                db=db,
                orchestrator=insufficient_orch,
                email_service=email_service,
            )
            t3 = (
                db.query(EscalationTicket)
                .filter_by(id=res_laptop.escalation.ticket.database_id)
                .one()
            )
            self.assertEqual(t3.status, "open")
            request_ticket_approval(
                t3.ticket_reference,
                ApprovalRequestPayload(manager_email="mgr1@example.test"),
                db=db,
                email_service=email_service,
            )
            db.refresh(t3)
            self.assertEqual(t3.status, "pending_approval")
            self.assertEqual(db.query(TicketApproval).filter_by(ticket_id=t3.id).count(), 1)
            self.assertEqual(db.query(TicketNotification).filter_by(ticket_id=t3.id).count(), 0)

            # 4. Already-approved software installation even when sufficient_knowledge_found=False -> IT directly
            res_already = run_assistant(
                AssistantRequest(
                    query="Please install already-approved software Adobe Photoshop on my laptop"
                ),
                db=db,
                orchestrator=insufficient_orch,
                email_service=email_service,
            )
            t4 = (
                db.query(EscalationTicket)
                .filter_by(id=res_already.escalation.ticket.database_id)
                .one()
            )
            self.assertEqual(t4.status, "open")
            self.assertEqual(db.query(TicketApproval).filter_by(ticket_id=t4.id).count(), 0)
            notif4 = db.query(TicketNotification).filter_by(ticket_id=t4.id).one()
            self.assertEqual(notif4.email_status, "sent")
            self.assertEqual(notif4.recipients, "it@example.test")

            # 5. Genuine software installation failure/malfunction mentioning laptop -> P3 IT escalation, 0 manager approvals
            malfunction_orch = self._build_orchestrator(intent="technical_issue")
            res_fail = run_assistant(
                AssistantRequest(
                    query="Cannot install Adobe Photoshop on my laptop; installation fails with error code 1603",
                    feedback=AssistantFeedbackInput(resolution_status="unresolved", rating=1),
                    attempted_steps=["Restarted installer", "Checked disk space", "Retried as admin"],
                    failed_attempts=3,
                ),
                db=db,
                orchestrator=malfunction_orch,
                email_service=email_service,
            )
            self.assertEqual(res_fail.escalation.priority, "P3")
            t5 = (
                db.query(EscalationTicket)
                .filter_by(id=res_fail.escalation.ticket.database_id)
                .one()
            )
            self.assertEqual(db.query(TicketApproval).filter_by(ticket_id=t5.id).count(), 0)
            notif5 = db.query(TicketNotification).filter_by(ticket_id=t5.id).one()
            self.assertEqual(notif5.email_status, "sent")
            self.assertEqual(notif5.recipients, "it@example.test")

    def test_microsoft_account_ambiguity_photoshop_response_consistency_and_retrieval_rerank(
        self,
    ) -> None:
        from app.agents.retrieval_agent import RetrievalAgent
        from app.agents.utils import OUT_OF_SCOPE_RESPONSE_TEXT

        email_service = self._build_email_service(
            manager_emails="mgr1@example.test,mgr2@example.test",
            it_team_emails="it@example.test",
        )
        mock_client, mock_cm = _make_smtp_mocks()

        # Real RetrievalAgent with a deterministic stub ChromaDB containing 0.4377 KB-SERVICE-001 vs 0.4555 historical
        class HybridChromaStub:
            def similarity_search(self, query_embedding, *, top_k=5, where=None):
                sr_hit = {
                    "id": "10_sr_p1_c0",
                    "document": (
                        "KB-SERVICE-001 — Software installation request\n"
                        "Approved procedure: Create pending request; obtain catalog or license approval before IT installs."
                    ),
                    "metadata": {
                        "chunk_id": "10_sr_p1_c0",
                        "source_filename": "10_service_request_procedures.pdf",
                        "page_number": 1,
                        "document_category": "service_request_procedures",
                        "chunk_index": 0,
                    },
                    "similarity_score": 0.4377,
                }
                hist_hit = {
                    "id": "12_hist_p3_c5",
                    "document": "HIST-009 — Laptop overheating",
                    "metadata": {
                        "chunk_id": "12_hist_p3_c5",
                        "source_filename": "12_historical_support_tickets.pdf",
                        "page_number": 3,
                        "document_category": "historical_support_tickets",
                        "chunk_index": 5,
                    },
                    "similarity_score": 0.4555,
                }
                oos_hit = {
                    "id": "12_hist_oos",
                    "document": "Unrelated chunk below global cutoff",
                    "metadata": {
                        "chunk_id": "12_hist_oos",
                        "source_filename": "12_historical_support_tickets.pdf",
                        "page_number": 1,
                        "document_category": "historical_support_tickets",
                        "chunk_index": 0,
                    },
                    "similarity_score": 0.3738,
                }
                if query_embedding == [0.0, 1.0]:
                    if where == {"document_category": "service_request_procedures"}:
                        return [{**sr_hit, "similarity_score": 0.3061}]
                    return [oos_hit]
                if where == {"document_category": "service_request_procedures"}:
                    return [sr_hit]
                if where is not None:
                    return []
                return [hist_hit, sr_hit]

        class HybridEmbeddingStub:
            def embed_text(self, text):
                if "president" in text.lower():
                    return [0.0, 1.0]
                return [1.0, 0.0]

        retrieval_agent = RetrievalAgent(
            embedding_service=HybridEmbeddingStub(),  # type: ignore[arg-type]
            chroma_service=HybridChromaStub(),  # type: ignore[arg-type]
            groq_service=FakeGroqService(),  # type: ignore[arg-type]
        )

        cls_agent = MagicMock()
        ts_agent = MagicMock()
        sr_agent = MagicMock()
        esc_agent = EscalationAgent(
            embedding_service=FakeEmbeddingService(),  # type: ignore[arg-type]
            chroma_service=FakeChromaService(),  # type: ignore[arg-type]
            groq_service=FakeGroqService(),  # type: ignore[arg-type]
        )
        orchestrator = HelpDeskOrchestrator(
            classification_agent=cls_agent,
            retrieval_agent=retrieval_agent,
            troubleshooting_agent=ts_agent,
            service_request_agent=sr_agent,
            escalation_agent=esc_agent,
        )

        # Verify RetrievalAgent rescues 0.4377 service_request_procedures and ranks it #1
        ret_photoshop = retrieval_agent.retrieve(
            "I need Adobe Photoshop installed on my laptop for my project work. It is not currently installed.",
            classification={
                "intent": "service_request",
                "category": "software",
                "next_agent": "service_request_agent",
            },
            generate_answer=False,
        )
        self.assertTrue(ret_photoshop.sufficient_knowledge_found)
        self.assertEqual(
            ret_photoshop.sources[0].source_filename,
            "10_service_request_procedures.pdf",
        )
        # Global threshold 0.45 still blocks out-of-scope queries completely
        ret_oos = retrieval_agent.retrieve(
            "today usa president",
            classification={"intent": "other", "category": "other", "next_agent": "general_support_agent"},
            generate_answer=False,
        )
        self.assertFalse(ret_oos.sufficient_knowledge_found)
        self.assertEqual(ret_oos.sources, [])

        with (
            self.SessionLocal() as db,
            patch("app.services.email_service.smtplib.SMTP", return_value=mock_cm),
        ):
            # 1. Ambiguous "I want to install microsoft account" -> asks clarifying question, 0 tickets, 0 emails
            cls_agent.classify.return_value = ClassificationResponse(
                intent="service_request",
                category="account_access",
                priority="medium",
                next_agent="service_request_agent",
                reason="Ambiguous request mentioning microsoft account installation.",
            )
            res_ambiguous = run_assistant(
                AssistantRequest(query="I want to install microsoft account"),
                db=db,
                orchestrator=orchestrator,
                email_service=email_service,
            )
            self.assertIsNone(res_ambiguous.escalation)
            self.assertIn("clarify", res_ambiguous.answer.lower())
            self.assertIn("microsoft account", res_ambiguous.answer.lower())
            self.assertIn("account access", res_ambiguous.answer.lower())
            self.assertIn("software application installation", res_ambiguous.answer.lower())
            self.assertEqual(db.query(EscalationTicket).count(), 0)
            self.assertEqual(db.query(TicketApproval).count(), 0)
            self.assertEqual(db.query(TicketNotification).count(), 0)
            self.assertEqual(mock_client.send_message.call_count, 0)

            # 2. Out-of-scope query still gets OUT_OF_SCOPE_RESPONSE_TEXT, 0 tickets, 0 emails
            cls_agent.classify.return_value = ClassificationResponse(
                intent="other",
                category="other",
                priority="low",
                next_agent="general_support_agent",
                reason="Non-IT general knowledge question.",
            )
            res_oos = run_assistant(
                AssistantRequest(query="today usa president"),
                db=db,
                orchestrator=orchestrator,
                email_service=email_service,
            )
            self.assertIsNone(res_oos.escalation)
            self.assertEqual(res_oos.answer, OUT_OF_SCOPE_RESPONSE_TEXT)
            self.assertEqual(db.query(EscalationTicket).count(), 0)

            # 3. Adobe Photoshop install query -> consistent P4 response, service_request, Pending Manager Approval, MANAGER_EMAILS
            cls_agent.classify.return_value = ClassificationResponse(
                intent="service_request",
                category="software",
                priority="medium",
                next_agent="service_request_agent",
                reason="Software installation request for Adobe Photoshop.",
            )
            sr_agent.process_service_request.side_effect = (
                lambda q, _ret: ServiceRequestResponse(
                    query=q,
                    request_category="software_installation",
                    summary="Catalog or license approval required before IT installs (10_service_request_procedures.pdf, Page 1).",
                    required_information=["Device ID"],
                    approval_requirements=["Catalog or license approval before IT installs"],
                    next_steps=["Submit software request."],
                    sufficient_knowledge_found=True,
                    escalation_recommended=True,
                    escalation_guidance="IT governance for unapproved software.",
                    citations=["10_service_request_procedures.pdf (Page 1)"],
                    sources=ret_photoshop.sources,
                )
            )
            photoshop_query = (
                "I need Adobe Photoshop installed on my laptop for my project work. "
                "It is not currently installed."
            )
            res_ps = run_assistant(
                AssistantRequest(query=photoshop_query),
                db=db,
                orchestrator=orchestrator,
                email_service=email_service,
            )
            self.assertIsNotNone(res_ps.escalation)
            self.assertEqual(res_ps.escalation.priority, "P4")
            self.assertEqual(res_ps.escalation.ticket.status, "open")
            self.assertEqual(res_ps.service_request.request_category, "software_installation")
            self.assertIn("Software name (Adobe Photoshop)", res_ps.service_request.required_information)
            self.assertIn("Target device / device ID", res_ps.service_request.required_information)
            self.assertIn("Business purpose", res_ps.service_request.required_information)
            self.assertIn("Adobe Photoshop", res_ps.answer)
            self.assertIn("manager/business approval", res_ps.answer.lower())
            self.assertIn("select a manager", res_ps.answer.lower())
            self.assertNotIn("does not contain a specific procedure", res_ps.answer.lower())
            self.assertNotIn("mgr1@example.test", res_ps.answer)
            self.assertEqual(db.query(TicketApproval).count(), 0)
            self.assertEqual(db.query(TicketNotification).count(), 0)
            self.assertEqual(mock_client.send_message.call_count, 0)

            from app.schemas.approval import ApprovalRequestPayload

            req_ps = request_ticket_approval(
                res_ps.escalation.ticket.ticket_id,
                ApprovalRequestPayload(manager_email="mgr1@example.test"),
                db=db,
                email_service=email_service,
            )
            self.assertEqual(req_ps.ticket_status, "pending_approval")
            self.assertEqual(db.query(TicketApproval).count(), 1)
            self.assertEqual(mock_client.send_message.call_count, 1)
            self.assertEqual(mock_client.send_message.call_args.args[0]["To"], "mgr1@example.test")

            # 4. Already-approved software installation -> direct IT notification, consistent answer, no new TicketApproval
            res_approved_sw = run_assistant(
                AssistantRequest(
                    query="Please install already-approved software Adobe Photoshop on my laptop"
                ),
                db=db,
                orchestrator=orchestrator,
                email_service=email_service,
            )
            self.assertIsNotNone(res_approved_sw.escalation)
            self.assertIn("Submitted to IT Support Team", res_approved_sw.answer)
            self.assertEqual(db.query(TicketApproval).count(), 1)
            self.assertEqual(db.query(TicketNotification).count(), 1)

            # 5. Software malfunction / crash / activation error -> IT troubleshooting escalation, no TicketApproval
            cls_agent.classify.return_value = ClassificationResponse(
                intent="technical_issue",
                category="software",
                priority="medium",
                next_agent="troubleshooting_agent",
                reason="Existing software crashing with activation error.",
            )
            ts_agent.generate_troubleshooting_guide.side_effect = lambda q, _ret: TroubleshootResponse(
                query=q,
                summary="Software troubleshooting steps (04_software_troubleshooting.pdf, Page 1).",
                steps=["1. Repair installation.", "2. Re-sign activation license."],
                safety_warnings=[],
                verification="Confirm app opens cleanly.",
                sufficient_knowledge_found=True,
                escalation_recommended=True,
                escalation_guidance="Escalate to IT Support if activation error persists.",
                citations=["04_software_troubleshooting.pdf (Page 1)"],
                sources=[],
            )
            res_bug = run_assistant(
                AssistantRequest(
                    query="Adobe Photoshop keeps crashing on startup with activation error"
                ),
                db=db,
                orchestrator=orchestrator,
                email_service=email_service,
            )
            self.assertIsNotNone(res_bug.escalation)
            self.assertEqual(res_bug.escalation.priority, "P3")
            self.assertEqual(db.query(TicketApproval).count(), 1)
            self.assertEqual(db.query(TicketNotification).count(), 2)

    def test_universal_software_rule_arbitrary_names_missing_details_reinstall_and_failures(
        self,
    ) -> None:
        orchestrator = self._build_orchestrator(
            intent="service_request",
            request_category="unsupported_request",
            approval_requirements=[],
            sr_escalation_recommended=True,
            sr_sufficient_knowledge_found=False,
        )
        email_service = self._build_email_service(
            manager_emails="mgr1@example.test,mgr2@example.test",
            it_team_emails="it@example.test",
        )
        mock_client, mock_cm = _make_smtp_mocks()

        with (
            self.SessionLocal() as db,
            patch("app.services.email_service.smtplib.SMTP", return_value=mock_cm),
        ):
            # 1. Incomplete requests missing software name -> ask which software, NO ticket, NO emails, preserve manager rule
            incomplete_queries = (
                "I need software installed.",
                "Install this application on my laptop.",
                "I need a new application for my work.",
                "Please reinstall this software.",
                "I need an application installed on my computer.",
            )
            for incomplete_q in incomplete_queries:
                res_incomplete = run_assistant(
                    AssistantRequest(query=incomplete_q),
                    db=db,
                    orchestrator=orchestrator,
                    email_service=email_service,
                )
                self.assertIsNone(res_incomplete.escalation, msg=incomplete_q)
                self.assertIn("manager approval", res_incomplete.answer.lower(), msg=incomplete_q)
                self.assertIn("which software or application", res_incomplete.answer.lower(), msg=incomplete_q)
                self.assertIsNotNone(res_incomplete.service_request, msg=incomplete_q)
                self.assertTrue(
                    any("manager" in req.lower() for req in res_incomplete.service_request.approval_requirements),
                    msg=incomplete_q,
                )

            self.assertEqual(db.query(EscalationTicket).count(), 0)
            self.assertEqual(db.query(TicketApproval).count(), 0)
            self.assertEqual(db.query(TicketNotification).count(), 0)
            self.assertEqual(mock_client.send_message.call_count, 0)

            # 2. Arbitrary/unknown software names and concrete reinstall -> ALL trigger P4 Manager Approval
            named_queries = (
                ("I need ZyxelFlow Pro installed on my computer for project modeling", "ZyxelFlow Pro"),
                ("Install ChronoForge 4.2 on my laptop", "ChronoForge 4.2"),
                ("Please reinstall KestrelNote on my workstation", "KestrelNote"),
            )
            from app.schemas.approval import ApprovalRequestPayload

            for named_q, expected_app in named_queries:
                res_named = run_assistant(
                    AssistantRequest(query=named_q),
                    db=db,
                    orchestrator=orchestrator,
                    email_service=email_service,
                )
                self.assertIsNotNone(res_named.escalation, msg=named_q)
                self.assertEqual(res_named.escalation.priority, "P4", msg=named_q)
                self.assertEqual(res_named.escalation.ticket.status, "open", msg=named_q)
                self.assertIn(f"Software name ({expected_app})", res_named.service_request.required_information)
                send_res = request_ticket_approval(
                    res_named.escalation.ticket.ticket_id,
                    ApprovalRequestPayload(manager_email="mgr1@example.test"),
                    db=db,
                    email_service=email_service,
                )
                self.assertEqual(send_res.ticket_status, "pending_approval", msg=named_q)
                self.assertEqual(send_res.approval.manager_email, "mgr1@example.test", msg=named_q)

            self.assertEqual(db.query(EscalationTicket).count(), 3)
            self.assertEqual(db.query(TicketApproval).count(), 3)
            self.assertEqual(db.query(TicketNotification).count(), 0)
            # 1 selected manager per named software request = 3 SMTP sends total
            self.assertEqual(mock_client.send_message.call_count, 3)

            # 3. Technical installation failures / activation errors / login problems -> IT troubleshooting, 0 new TicketApproval
            tech_orch = self._build_orchestrator(
                intent="technical_issue",
                ts_escalation_recommended=True,
            )
            failure_queries = (
                "ChronoForge installation failed with error code 1603",
                "ZyxelFlow Pro shows an activation error after install",
                "KestrelNote has a login problem and cannot sign in",
            )
            for fail_q in failure_queries:
                res_fail = run_assistant(
                    AssistantRequest(
                        query=fail_q,
                        feedback=AssistantFeedbackInput(resolution_status="unresolved", rating=1),
                        attempted_steps=["Restarted app", "Cleared cache", "Retried credentials"],
                        failed_attempts=3,
                    ),
                    db=db,
                    orchestrator=tech_orch,
                    email_service=email_service,
                )
                self.assertIsNotNone(res_fail.escalation, msg=fail_q)
                self.assertEqual(res_fail.escalation.priority, "P3", msg=fail_q)

            self.assertEqual(db.query(TicketApproval).count(), 3)
            self.assertEqual(db.query(TicketNotification).filter_by(email_status="sent").count(), 3)


if __name__ == "__main__":
    unittest.main()
