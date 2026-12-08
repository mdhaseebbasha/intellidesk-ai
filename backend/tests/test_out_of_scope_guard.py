"""Focused tests for the Out-of-Scope Guard and preserved escalation workflows."""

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
from app.agents.utils import (  # noqa: E402
    GREETING_RESPONSE_TEXT,
    OUT_OF_SCOPE_RESPONSE_TEXT,
    is_out_of_scope_non_it_query,
)
from app.database import (  # noqa: E402
    Base,
    EscalationTicket,
    TicketApproval,
    TicketNotification,
)
from app.orchestration.helpdesk_graph import HelpDeskOrchestrator  # noqa: E402
from app.routes.assistant import run_assistant  # noqa: E402
from app.routes.escalation import escalate_issue  # noqa: E402
from app.schemas.assistant import AssistantRequest  # noqa: E402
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
        return GroqCompletionResult(content="Escalation summary.", model="stub")


def _make_smtp_mocks():
    mock_client = MagicMock()
    mock_cm = MagicMock()
    mock_cm.__enter__.return_value = mock_client
    mock_cm.__exit__.return_value = False
    return mock_client, mock_cm


class OutOfScopeGuardTests(unittest.TestCase):
    """Verify out-of-scope filtering without blocking undocumented IT issues or existing workflows."""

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
    def _build_email_service() -> EmailService:
        return EmailService(
            host="smtp.example.test",
            port=587,
            username="noreply@example.test",
            password="guard-test-password",
            from_email="noreply@example.test",
            use_tls=True,
            manager_emails="mgr@example.test",
            it_team_emails="it@example.test",
        )

    @staticmethod
    def _build_orchestrator(
        *,
        intent: str = "other",
        classification_reason: str = "Non-IT general knowledge query.",
        sufficient_knowledge: bool = False,
        ts_escalation: bool = False,
        sr_escalation: bool = False,
        sr_approval_reqs: list[str] | None = None,
    ) -> HelpDeskOrchestrator:
        src = RetrievedSource(
            chunk_id="kb-src-1",
            text="Enterprise IT documentation excerpt.",
            source_filename="02_network_troubleshooting.pdf",
            page_number=1,
            category="network_troubleshooting",
            chunk_index=0,
            similarity_score=0.9 if sufficient_knowledge else 0.12,
        )

        next_agent = (
            "troubleshooting_agent"
            if intent == "technical_issue"
            else "service_request_agent"
            if intent == "service_request"
            else "general_support_agent"
        )

        cls_agent = MagicMock()
        cls_agent.classify.return_value = ClassificationResponse(
            intent=intent,
            category="other" if intent == "other" else "network",
            priority="low" if intent == "other" else "medium",
            next_agent=next_agent,
            reason=classification_reason,
        )

        ret_agent = MagicMock()
        ret_agent.retrieve.side_effect = lambda q, **_kwargs: RetrievalResponse(
            query=q,
            answer="Insufficient knowledge base documentation found." if not sufficient_knowledge else "Grounded guidance.",
            sufficient_knowledge_found=sufficient_knowledge,
            escalation_recommended=not sufficient_knowledge,
            relevance=RelevanceSummary(
                threshold=0.45,
                top_similarity_score=0.9 if sufficient_knowledge else 0.12,
                candidates_checked=3,
                relevant_count=1 if sufficient_knowledge else 0,
            ),
            sources=[src] if sufficient_knowledge else [],
        )

        ts_agent = MagicMock()
        ts_agent.generate_troubleshooting_guide.side_effect = lambda q, _ret: TroubleshootResponse(
            query=q,
            summary="Follow troubleshooting steps.",
            steps=["1. Reset network settings."],
            safety_warnings=[],
            verification="Check connectivity.",
            sufficient_knowledge_found=True,
            escalation_recommended=ts_escalation,
            escalation_guidance="Escalate to IT support if unresolved.",
            citations=["02_network_troubleshooting.pdf (Page 1)"],
            sources=[src],
        )

        sr_agent = MagicMock()
        sr_agent.process_service_request.side_effect = lambda q, _ret: ServiceRequestResponse(
            query=q,
            request_category="hardware_request",
            summary="Hardware request requires manager approval.",
            required_information=["Business justification"],
            approval_requirements=list(sr_approval_reqs or ["Manager approval required"]),
            next_steps=["1. Submit for manager approval."],
            sufficient_knowledge_found=True,
            escalation_recommended=sr_escalation,
            escalation_guidance="Await manager approval.",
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

    def test_unrelated_queries_receive_polite_response_and_create_no_tickets_or_emails(self) -> None:
        orchestrator = self._build_orchestrator(
            intent="other",
            classification_reason="Non-IT general inquiry.",
            sufficient_knowledge=False,
        )
        email_service = self._build_email_service()
        mock_client, mock_cm = _make_smtp_mocks()

        unrelated_queries = [
            "today usa president",
            "tell me a funny joke",
            "what is on the cafeteria lunch menu today?",
            "who won yesterday's cricket match in world cup?",
            "recommend a good Netflix movie for entertainment",
            "hello",
        ]

        with (
            self.SessionLocal() as db,
            patch("app.services.email_service.smtplib.SMTP", return_value=mock_cm) as mock_smtp,
        ):
            for query_text in unrelated_queries:
                res = run_assistant(
                    AssistantRequest(query=query_text),
                    db=db,
                    orchestrator=orchestrator,
                    email_service=email_service,
                )
                self.assertFalse(res.escalation_recommended)
                self.assertFalse(res.needs_feedback)
                self.assertIsNone(res.escalation)
                if query_text == "hello":
                    self.assertEqual(res.answer, GREETING_RESPONSE_TEXT)
                else:
                    self.assertEqual(res.answer, OUT_OF_SCOPE_RESPONSE_TEXT)
                self.assertNotIn("retrieval_agent", res.answer)
                self.assertNotIn("KB-", res.answer)

            self.assertEqual(db.query(EscalationTicket).count(), 0)
            self.assertEqual(db.query(TicketNotification).count(), 0)
            self.assertEqual(db.query(TicketApproval).count(), 0)
            mock_smtp.assert_not_called()
            mock_client.send_message.assert_not_called()

    def test_escalation_agent_defense_in_depth_blocks_out_of_scope_retrieval_fallback(self) -> None:
        esc_agent = EscalationAgent(
            embedding_service=FakeEmbeddingService(),  # type: ignore[arg-type]
            chroma_service=FakeChromaService(),  # type: ignore[arg-type]
            groq_service=FakeGroqService(),  # type: ignore[arg-type]
        )
        email_service = self._build_email_service()
        mock_client, mock_cm = _make_smtp_mocks()

        with (
            self.SessionLocal() as db,
            patch("app.services.email_service.smtplib.SMTP", return_value=mock_cm) as mock_smtp,
        ):
            res = escalate_issue(
                EscalationRequest(
                    issue="today usa president",
                    source_agent="retrieval_agent",
                    classification_intent="other",
                    create_ticket=True,
                ),
                response=Response(),
                db=db,
                agent=esc_agent,
                email_service=email_service,
            )
            self.assertFalse(res.escalation_recommended)
            self.assertEqual(res.ticket.ticket_status, "not_required")
            self.assertEqual(db.query(EscalationTicket).count(), 0)
            mock_smtp.assert_not_called()
            mock_client.send_message.assert_not_called()

    def test_undocumented_enterprise_it_issues_remain_eligible_for_kb_escalation_006(self) -> None:
        email_service = self._build_email_service()
        mock_client, mock_cm = _make_smtp_mocks()

        # Even if ClassificationAgent labels an unfamiliar enterprise app query as "other",
        # IT/auth domain hints must keep KB-ESCALATION-006 enabled.
        for expected_count, (intent_val, query_text) in enumerate(
            (
                ("technical_issue", "Our internal SAP Ariba portal throws HTTP 500 error"),
                ("other", "Custom Okta SSO authentication fails on company login portal"),
            ),
            start=1,
        ):
            orchestrator = self._build_orchestrator(
                intent=intent_val,
                classification_reason="Enterprise application problem.",
                sufficient_knowledge=False,
            )
            with (
                self.SessionLocal() as db,
                patch("app.services.email_service.smtplib.SMTP", return_value=mock_cm),
            ):
                res = run_assistant(
                    AssistantRequest(query=query_text),
                    db=db,
                    orchestrator=orchestrator,
                    email_service=email_service,
                )
                self.assertIsNotNone(res.escalation)
                assert res.escalation is not None
                self.assertEqual(res.escalation.ticket.ticket_status, "created")
                self.assertIn("KB-ESCALATION-006", res.escalation.policy_reference or "")
                self.assertEqual(db.query(EscalationTicket).count(), expected_count)
                self.assertEqual(
                    db.query(TicketNotification).filter_by(email_status="sent").count(),
                    expected_count,
                )
                self.assertEqual(db.query(TicketApproval).count(), 0)

    def test_preserves_p1_security_p3_technical_p4_approval_and_explicit_human_request(self) -> None:
        email_service = self._build_email_service()
        mock_client, mock_cm = _make_smtp_mocks()

        with (
            self.SessionLocal() as db,
            patch("app.services.email_service.smtplib.SMTP", return_value=mock_cm),
        ):
            # 1. Existing P1 security incident -> IT_TEAM_EMAILS
            orch_p1 = self._build_orchestrator(intent="technical_issue", sufficient_knowledge=True)
            p1_res = run_assistant(
                AssistantRequest(query="I clicked a phishing link and suspect malware compromise"),
                db=db,
                orchestrator=orch_p1,
                email_service=email_service,
            )
            self.assertEqual(p1_res.escalation.priority, "P1")

            # 2. Existing P3 technical escalation -> IT_TEAM_EMAILS
            orch_p3 = self._build_orchestrator(
                intent="technical_issue",
                sufficient_knowledge=True,
                ts_escalation=True,
            )
            p3_res = run_assistant(
                AssistantRequest(query="Corporate Wi-Fi broken even after troubleshooting"),
                db=db,
                orchestrator=orch_p3,
                email_service=email_service,
            )
            self.assertEqual(p3_res.escalation.priority, "P3")

            # 3. P4 service request requiring manager approval -> MANAGER_EMAILS
            orch_p4 = self._build_orchestrator(
                intent="service_request",
                sufficient_knowledge=True,
                sr_escalation=True,
                sr_approval_reqs=["Manager approval required"],
            )
            p4_res = run_assistant(
                AssistantRequest(query="New laptop request for engineering"),
                db=db,
                orchestrator=orch_p4,
                email_service=email_service,
            )
            self.assertEqual(p4_res.escalation.priority, "P4")

            # 4. Explicit human escalation remains allowed
            human_res = run_assistant(
                AssistantRequest(query="I need help from a support agent", user_requested_human=True),
                db=db,
                orchestrator=orch_p3,
                email_service=email_service,
            )
            self.assertEqual(human_res.escalation.ticket.ticket_status, "created")
            self.assertIn("KB-ESCALATION-007", human_res.escalation.policy_reference or "")

            self.assertEqual(db.query(EscalationTicket).count(), 4)
            self.assertEqual(db.query(TicketNotification).filter_by(email_status="sent").count(), 3)
            # P4 service request awaits explicit single-manager selection (no auto-broadcast).
            self.assertEqual(db.query(TicketApproval).count(), 0)
            self.assertEqual(mock_client.send_message.call_count, 3)

    def test_helper_distinguishes_non_it_vs_it_domain_queries(self) -> None:
        self.assertTrue(is_out_of_scope_non_it_query("today usa president", classification_intent="other"))
        self.assertFalse(
            is_out_of_scope_non_it_query(
                "President laptop VPN fails with timeout",
                classification_intent="other",
            )
        )
        self.assertFalse(
            is_out_of_scope_non_it_query(
                "What is the cafeteria menu?",
                classification_intent="other",
                user_requested_human=True,
            )
        )


if __name__ == "__main__":
    unittest.main()
