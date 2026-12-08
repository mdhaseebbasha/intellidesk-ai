"""Focused unit and integration tests for Phase 4 IT escalation email notifications."""

import logging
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

from fastapi import Response  # noqa: E402
from sqlalchemy import create_engine, event  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from app.agents.escalation_agent import EscalationAgent  # noqa: E402
from app.database import (  # noqa: E402
    Base,
    Conversation,
    Employee,
    EscalationTicket,
    TicketApproval,
    TicketNotification,
)
from app.orchestration.helpdesk_graph import HelpDeskOrchestrator  # noqa: E402
from app.routes.assistant import run_assistant  # noqa: E402
from app.routes.escalation import escalate_issue  # noqa: E402
from app.schemas.assistant import AssistantFeedbackInput, AssistantRequest  # noqa: E402
from app.schemas.classification import ClassificationResponse  # noqa: E402
from app.schemas.escalation import EscalationRequest  # noqa: E402
from app.schemas.retrieval import (  # noqa: E402
    RelevanceSummary,
    RetrievalResponse,
    RetrievedSource,
)
from app.schemas.service_request import ServiceRequestResponse  # noqa: E402
from app.schemas.troubleshooting import TroubleshootResponse  # noqa: E402
from app.services.email_service import EmailService  # noqa: E402
from app.services.groq_service import GroqCompletionResult  # noqa: E402
from app.services.notification_service import (  # noqa: E402
    notify_it_team_for_ticket,
    should_notify_it_team,
)


def _make_stub_source(filename: str = "02_network_troubleshooting.pdf", page: int = 1) -> RetrievedSource:
    return RetrievedSource(
        chunk_id=f"{filename}-p{page}-c1",
        text="Verify adapter state, renew DHCP lease, and escalate if unresolved.",
        source_filename=filename,
        page_number=page,
        category="network",
        chunk_index=0,
        similarity_score=0.88,
    )


def _make_stub_retrieval(
    query: str,
    *,
    sufficient: bool = True,
    filename: str = "02_network_troubleshooting.pdf",
) -> RetrievalResponse:
    sources = [_make_stub_source(filename=filename)] if sufficient else []
    return RetrievalResponse(
        query=query,
        answer="Grounded excerpt answer.",
        sufficient_knowledge_found=sufficient,
        escalation_recommended=not sufficient,
        relevance=RelevanceSummary(
            threshold=0.45,
            top_similarity_score=0.88 if sufficient else 0.1,
            candidates_checked=3,
            relevant_count=1 if sufficient else 0,
        ),
        sources=sources,
    )


def _make_smtp_mocks():
    mock_client = MagicMock()
    mock_smtp_cm = MagicMock()
    mock_smtp_cm.__enter__.return_value = mock_client
    mock_smtp_cm.__exit__.return_value = False
    return mock_client, mock_smtp_cm


class FakeEmbeddingService:
    def embed_text(self, _text: str) -> list[float]:
        return [0.1, 0.2, 0.3]


class FakeChromaService:
    def similarity_search(self, _vec: list[float], top_k: int = 3, where=None):
        return [
            {
                "similarity_score": 0.91,
                "metadata": {
                    "source_filename": "11_escalation_policies.pdf",
                    "page_number": 1,
                },
            }
        ]


class FakeGroqService:
    def __init__(self, summary: str = "Escalation summary generated for IT team.") -> None:
        self.summary = summary

    def generate_response(self, _prompt: str, **_kwargs) -> GroqCompletionResult:
        return GroqCompletionResult(content=self.summary, model="stub-model")


class ITEscalationNotificationTests(unittest.TestCase):
    """Test suite verifying post-commit IT notifications across assistant & escalation flows."""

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
    def _build_email_service(
        *,
        it_team_emails: str = "it-oncall@example.test, sec-ops@example.test",
        manager_emails: str = "mgr@example.test",
        password: str = "unit-test-secret",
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

    def _build_orchestrator(
        self,
        *,
        intent: str = "technical_issue",
        ts_escalation_recommended: bool = False,
        sr_escalation_recommended: bool = False,
        retrieval_sufficient: bool = True,
    ) -> HelpDeskOrchestrator:
        cls_agent = MagicMock()
        cls_agent.classify.return_value = ClassificationResponse(
            intent=intent,
            category="network" if intent == "technical_issue" else "software",
            priority="medium",
            next_agent="troubleshooting_agent" if intent == "technical_issue" else "service_request_agent",
            reason="Test classification",
        )

        ret_agent = MagicMock()
        ret_agent.retrieve.side_effect = lambda q, **_kwargs: _make_stub_retrieval(
            q, sufficient=retrieval_sufficient
        )

        ts_agent = MagicMock()
        ts_agent.generate_troubleshooting_guide.side_effect = lambda q, _ret: TroubleshootResponse(
            query=q,
            summary="Follow Wi-Fi adapter reset steps (02_network_troubleshooting.pdf, Page 1).",
            steps=[
                "1. Toggle Wi-Fi off and back on.",
                "2. Renew DHCP lease.",
            ],
            safety_warnings=[],
            verification="Confirm corporate intranet loads.",
            sufficient_knowledge_found=True,
            escalation_recommended=ts_escalation_recommended,
            escalation_guidance="Escalate to IT Support if still disconnected.",
            citations=["02_network_troubleshooting.pdf (Page 1)"],
            sources=[_make_stub_source()],
        )

        sr_agent = MagicMock()
        sr_agent.process_service_request.side_effect = lambda q, _ret: ServiceRequestResponse(
            query=q,
            request_category="hardware_request",
            summary="New laptop request requires manager approval (10_service_request_procedures.pdf, Page 1).",
            required_information=["Business justification"],
            approval_requirements=["Manager approval required"],
            next_steps=["1. Submit laptop request with manager approval."],
            sufficient_knowledge_found=True,
            escalation_recommended=sr_escalation_recommended,
            escalation_guidance="Submit for manager approval.",
            citations=["10_service_request_procedures.pdf (Page 1)"],
            sources=[_make_stub_source(filename="10_service_request_procedures.pdf")],
        )

        esc_agent = EscalationAgent(
            embedding_service=FakeEmbeddingService(),  # type: ignore[arg-type]
            chroma_service=FakeChromaService(),  # type: ignore[arg-type]
            groq_service=FakeGroqService("IT team handoff summary for test ticket."),  # type: ignore[arg-type]
        )

        return HelpDeskOrchestrator(
            classification_agent=cls_agent,
            retrieval_agent=ret_agent,
            troubleshooting_agent=ts_agent,
            service_request_agent=sr_agent,
            escalation_agent=esc_agent,
        )

    def test_resolved_technical_issue_sends_no_ticket_or_email(self) -> None:
        orchestrator = self._build_orchestrator(
            intent="technical_issue",
            ts_escalation_recommended=False,
        )
        email_service = self._build_email_service()
        mock_client, mock_smtp_cm = _make_smtp_mocks()

        with (
            self.SessionLocal() as db,
            patch("app.services.email_service.smtplib.SMTP", return_value=mock_smtp_cm) as mock_smtp,
        ):
            res = run_assistant(
                AssistantRequest(query="My Wi-Fi drops every few minutes"),
                db=db,
                orchestrator=orchestrator,
                email_service=email_service,
            )

            self.assertIsNone(res.escalation)
            self.assertEqual(db.query(EscalationTicket).count(), 0)
            self.assertEqual(db.query(TicketNotification).count(), 0)
            self.assertEqual(db.query(TicketApproval).count(), 0)
            mock_smtp.assert_not_called()
            mock_client.send_message.assert_not_called()

    def test_unresolved_technical_issue_notifies_it_team_without_ticket_approval(self) -> None:
        orchestrator = self._build_orchestrator(
            intent="technical_issue",
            ts_escalation_recommended=True,
        )
        email_service = self._build_email_service()
        mock_client, mock_smtp_cm = _make_smtp_mocks()

        with (
            self.SessionLocal() as db,
            patch("app.services.email_service.smtplib.SMTP", return_value=mock_smtp_cm),
        ):
            res = run_assistant(
                AssistantRequest(query="Cannot connect to corporate Wi-Fi even after troubleshooting"),
                db=db,
                orchestrator=orchestrator,
                email_service=email_service,
            )

            self.assertIsNotNone(res.escalation)
            assert res.escalation is not None
            self.assertEqual(res.escalation.ticket.ticket_status, "created")
            self.assertEqual(res.escalation.priority, "P3")

            ticket_ref = res.escalation.ticket.ticket_id
            assert ticket_ref is not None

            notif = db.query(TicketNotification).one()
            self.assertEqual(notif.email_status, "sent")
            self.assertEqual(notif.notification_type, "it_escalation")
            self.assertIsNotNone(notif.sent_at)
            self.assertEqual(db.query(TicketApproval).count(), 0)

            mock_client.send_message.assert_called_once()
            sent_msg = mock_client.send_message.call_args.args[0]
            self.assertIn(ticket_ref, sent_msg["Subject"])
            self.assertIn("P3", sent_msg["Subject"])
            self.assertEqual(
                mock_client.send_message.call_args.kwargs.get("to_addrs"),
                ["it-oncall@example.test", "sec-ops@example.test"],
            )

            plain_body = sent_msg.get_payload()[0].get_content()
            self.assertIn(ticket_ref, plain_body)
            self.assertIn("Priority: P3", plain_body)
            self.assertIn("Escalation Reason:", plain_body)
            self.assertIn("Issue Summary:", plain_body)
            self.assertIn("Follow Wi-Fi adapter reset steps", plain_body)
            self.assertIn("Toggle Wi-Fi off and back on", plain_body)
            self.assertNotIn("/api/approvals/", plain_body)

    def test_critical_security_incident_and_safety_hazard_trigger_immediate_it_alert(self) -> None:
        orchestrator = self._build_orchestrator(intent="technical_issue")
        email_service = self._build_email_service()
        mock_client, mock_smtp_cm = _make_smtp_mocks()

        with (
            self.SessionLocal() as db,
            patch("app.services.email_service.smtplib.SMTP", return_value=mock_smtp_cm),
        ):
            sec_res = run_assistant(
                AssistantRequest(query="I clicked a phishing email and suspect malware on my laptop"),
                db=db,
                orchestrator=orchestrator,
                email_service=email_service,
            )
            self.assertIsNotNone(sec_res.escalation)
            assert sec_res.escalation is not None
            self.assertEqual(sec_res.escalation.priority, "P1")
            self.assertIn("KB-ESCALATION-001", sec_res.escalation.policy_reference or "")

            hazard_res = run_assistant(
                AssistantRequest(query="My laptop battery is swollen and emitting smoke"),
                db=db,
                orchestrator=orchestrator,
                email_service=email_service,
            )
            self.assertIsNotNone(hazard_res.escalation)
            assert hazard_res.escalation is not None
            self.assertEqual(hazard_res.escalation.priority, "P1")
            self.assertIn("KB-ESCALATION-008", hazard_res.escalation.policy_reference or "")

            self.assertEqual(mock_client.send_message.call_count, 2)
            self.assertEqual(db.query(TicketNotification).filter_by(email_status="sent").count(), 2)
            self.assertEqual(db.query(TicketApproval).count(), 0)

            first_msg = mock_client.send_message.call_args_list[0].args[0]
            self.assertIn("[URGENT P1]", first_msg["Subject"])
            self.assertIn(sec_res.escalation.ticket.ticket_id, first_msg["Subject"])

    def test_service_request_ticket_does_not_trigger_it_team_email(self) -> None:
        orchestrator = self._build_orchestrator(
            intent="service_request",
            sr_escalation_recommended=True,
        )
        email_service = self._build_email_service()
        mock_client, mock_smtp_cm = _make_smtp_mocks()

        with (
            self.SessionLocal() as db,
            patch("app.services.email_service.smtplib.SMTP", return_value=mock_smtp_cm) as mock_smtp,
        ):
            res = run_assistant(
                AssistantRequest(query="I want a new laptop request for engineering work"),
                db=db,
                orchestrator=orchestrator,
                email_service=email_service,
            )

            self.assertIsNotNone(res.escalation)
            assert res.escalation is not None
            self.assertEqual(res.escalation.ticket.ticket_status, "created")
            self.assertEqual(res.escalation.priority, "P4")
            self.assertEqual(db.query(EscalationTicket).count(), 1)
            # No automatic broadcast to IT_TEAM_EMAILS or all managers on creation.
            self.assertEqual(db.query(TicketNotification).count(), 0)
            self.assertEqual(db.query(TicketApproval).count(), 0)
            mock_client.send_message.assert_not_called()

            from app.routes.approvals import request_ticket_approval
            from app.schemas.approval import ApprovalRequestPayload

            req_res = request_ticket_approval(
                res.escalation.ticket.ticket_id,
                ApprovalRequestPayload(manager_email="mgr@example.test"),
                db=db,
                email_service=email_service,
            )
            self.assertEqual(req_res.ticket_status, "pending_approval")
            self.assertEqual(db.query(TicketNotification).count(), 0)
            self.assertEqual(db.query(TicketApproval).count(), 1)
            mock_client.send_message.assert_called_once()
            sent_msg = mock_client.send_message.call_args.args[0]
            self.assertEqual(sent_msg["To"], "mgr@example.test")
            self.assertNotIn("it-oncall@example.test", sent_msg["To"])
            self.assertNotIn("sec-ops@example.test", sent_msg["To"])

    def test_empty_it_team_emails_preserves_ticket_and_records_skipped_safely(self) -> None:
        orchestrator = self._build_orchestrator(
            intent="technical_issue",
            ts_escalation_recommended=True,
        )
        email_service = self._build_email_service(it_team_emails="")

        with (
            self.SessionLocal() as db,
            patch("app.services.email_service.smtplib.SMTP") as mock_smtp,
            self.assertLogs("intellidesk.services.notification", level=logging.WARNING) as log_cm,
        ):
            res = run_assistant(
                AssistantRequest(query="VPN client fails to connect after troubleshooting"),
                db=db,
                orchestrator=orchestrator,
                email_service=email_service,
            )

            mock_smtp.assert_not_called()
            self.assertIsNotNone(res.escalation)
            assert res.escalation is not None
            self.assertEqual(res.escalation.ticket.ticket_status, "created")
            self.assertEqual(db.query(EscalationTicket).count(), 1)

            notif = db.query(TicketNotification).one()
            self.assertEqual(notif.email_status, "skipped")
            self.assertIn("IT_TEAM_EMAILS", notif.email_error or "")
            self.assertIn("IT_TEAM_EMAILS is empty", "\n".join(log_cm.output))

    def test_smtp_failure_preserves_committed_ticket_and_sanitizes_logs(self) -> None:
        secret_pw = "super-secret-smtp-token-999"
        orchestrator = self._build_orchestrator(
            intent="technical_issue",
            ts_escalation_recommended=True,
        )
        email_service = self._build_email_service(password=secret_pw)

        with (
            self.SessionLocal() as db,
            patch(
                "app.services.email_service.smtplib.SMTP",
                side_effect=smtplib.SMTPConnectError(421, b"Upstream mail server unavailable"),
            ),
            self.assertLogs("intellidesk.services.notification", level=logging.WARNING) as log_cm,
        ):
            res = run_assistant(
                AssistantRequest(query="Corporate printer offline across third floor"),
                db=db,
                orchestrator=orchestrator,
                email_service=email_service,
            )

            self.assertIsNotNone(res.escalation)
            assert res.escalation is not None
            ticket_id = res.escalation.ticket.database_id
            persisted_ticket = db.get(EscalationTicket, ticket_id)
            self.assertIsNotNone(persisted_ticket)
            assert persisted_ticket is not None
            self.assertEqual(persisted_ticket.status, "open")

            notif = db.query(TicketNotification).one()
            self.assertEqual(notif.email_status, "failed")
            self.assertIsNotNone(notif.email_error)
            self.assertNotIn(secret_pw, notif.email_error or "")

            joined_logs = "\n".join(log_cm.output)
            self.assertNotIn(secret_pw, joined_logs)
            self.assertNotIn("it-oncall@example.test", joined_logs)
            self.assertNotIn("sec-ops@example.test", joined_logs)

    def test_duplicate_prevention_and_safe_retry_after_failure(self) -> None:
        orchestrator = self._build_orchestrator(
            intent="technical_issue",
            ts_escalation_recommended=True,
        )
        email_service = self._build_email_service()
        mock_client, mock_smtp_cm = _make_smtp_mocks()

        with self.SessionLocal() as db:
            # First attempt fails due to transient SMTP error.
            with patch(
                "app.services.email_service.smtplib.SMTP",
                side_effect=smtplib.SMTPServerDisconnected("Temporary disconnect"),
            ):
                res = run_assistant(
                    AssistantRequest(query="Cannot connect to Ethernet port in lab"),
                    db=db,
                    orchestrator=orchestrator,
                    email_service=email_service,
                )

            assert res.escalation is not None
            db_ticket_id = res.escalation.ticket.database_id
            assert db_ticket_id is not None

            failed_notif = db.query(TicketNotification).filter_by(ticket_id=db_ticket_id).one()
            self.assertEqual(failed_notif.email_status, "failed")

            # Safe retry succeeds and reuses the single TicketNotification row.
            with patch("app.services.email_service.smtplib.SMTP", return_value=mock_smtp_cm):
                retried = notify_it_team_for_ticket(
                    db,
                    ticket_id=db_ticket_id,
                    email_service=email_service,
                )
                # Subsequent call is a no-op and must not send a duplicate email.
                second_call = notify_it_team_for_ticket(
                    db,
                    ticket_id=db_ticket_id,
                    email_service=email_service,
                )

            self.assertIsNotNone(retried)
            self.assertIsNotNone(second_call)
            assert retried is not None
            assert second_call is not None
            self.assertEqual(retried.id, failed_notif.id)
            self.assertEqual(second_call.id, failed_notif.id)
            self.assertEqual(retried.email_status, "sent")
            self.assertEqual(db.query(TicketNotification).filter_by(ticket_id=db_ticket_id).count(), 1)
            mock_client.send_message.assert_called_once()

    def test_direct_escalate_route_and_feedback_escalation_notify_it_team(self) -> None:
        email_service = self._build_email_service()
        esc_agent = EscalationAgent(
            embedding_service=FakeEmbeddingService(),  # type: ignore[arg-type]
            chroma_service=FakeChromaService(),  # type: ignore[arg-type]
            groq_service=FakeGroqService("Unresolved technical escalation summary."),  # type: ignore[arg-type]
        )
        orchestrator = self._build_orchestrator(intent="technical_issue")
        mock_client, mock_smtp_cm = _make_smtp_mocks()

        with (
            self.SessionLocal() as db,
            patch("app.services.email_service.smtplib.SMTP", return_value=mock_smtp_cm),
        ):
            emp = Employee(
                employee_code="EMP-900",
                full_name="Test Employee",
                email="employee@example.test",
            )
            db.add(emp)
            db.flush()
            conv = Conversation(employee_id=emp.id, title="VPN issue", status="active")
            db.add(conv)
            db.commit()

            # 1) Direct POST /api/escalate path for unresolved technical issue.
            esc_res = escalate_issue(
                EscalationRequest(
                    issue="VPN client fails with TLS handshake error",
                    source_agent="troubleshooting_agent",
                    resolution_status="unresolved",
                    attempted_steps=["Restarted VPN client", "Checked DNS"],
                    failed_attempts=3,
                    create_ticket=True,
                ),
                response=Response(),
                db=db,
                agent=esc_agent,
                email_service=email_service,
            )
            self.assertEqual(esc_res.ticket.ticket_status, "created")

            # 2) Feedback-driven escalation via POST /api/assistant.
            fb_res = run_assistant(
                AssistantRequest(
                    query="VPN client keeps disconnecting every 5 minutes",
                    conversation_id=conv.id,
                    feedback=AssistantFeedbackInput(
                        resolution_status="unresolved",
                        rating=1,
                        comment="Tried all steps, still failing.",
                    ),
                    attempted_steps=["Flushed DNS", "Reconnected VPN"],
                    create_ticket=True,
                ),
                db=db,
                orchestrator=orchestrator,
                email_service=email_service,
            )
            self.assertIsNotNone(fb_res.escalation)
            assert fb_res.escalation is not None
            self.assertEqual(fb_res.escalation.ticket.ticket_status, "created")

            self.assertEqual(mock_client.send_message.call_count, 2)
            self.assertEqual(db.query(TicketNotification).filter_by(email_status="sent").count(), 2)
            self.assertEqual(db.query(TicketApproval).count(), 0)

    def test_should_notify_it_team_decision_matrix(self) -> None:
        base_kwargs = {
            "ticket_reference": "ESC-000999",
            "source_agent": "troubleshooting_agent",
            "original_issue": "Test issue",
            "escalation_recommended": True,
            "escalation_reason": "Reason",
            "structured_summary": "Summary",
            "status": "open",
        }

        sr_ticket = EscalationTicket(
            **{
                **base_kwargs,
                "source_agent": "service_request_agent",
                "priority": "P4",
                "policy_reference": "KB-ESCALATION-005 (11_escalation_policies.pdf, Pages 1-2)",
            }
        )
        self.assertFalse(should_notify_it_team(sr_ticket, classification_intent="service_request"))

        p1_ticket = EscalationTicket(
            **{
                **base_kwargs,
                "source_agent": "orchestrator",
                "priority": "P1",
                "policy_reference": "KB-ESCALATION-001 (11_escalation_policies.pdf, Page 1)",
            }
        )
        self.assertTrue(should_notify_it_team(p1_ticket))

        not_rec = EscalationTicket(**{**base_kwargs, "escalation_recommended": False})
        self.assertFalse(should_notify_it_team(not_rec))


if __name__ == "__main__":
    unittest.main()
