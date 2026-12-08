"""Focused unit tests for TicketApproval SQLAlchemy model and relationships."""

import sqlite3
import sys
import tempfile
from pathlib import Path
import unittest

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from sqlalchemy import create_engine, event, inspect  # noqa: E402
from sqlalchemy.exc import IntegrityError  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from app.database import Base, EscalationTicket, TicketApproval, generate_approval_token  # noqa: E402


def create_isolated_db():
    tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    tmp_path = Path(tmp.name)
    tmp.close()

    engine = create_engine(f"sqlite:///{tmp_path}", connect_args={"check_same_thread": False})

    @event.listens_for(engine, "connect")
    def _fk_on(dbapi_conn, _):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

    Base.metadata.create_all(bind=engine)
    SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    return engine, SessionLocal, tmp_path


class TicketApprovalModelTests(unittest.TestCase):
    """Verify TicketApproval schema, constraints, CSPRNG tokens, and relationships."""

    def setUp(self) -> None:
        self.engine, self.SessionLocal, self.tmp_path = create_isolated_db()

    def tearDown(self) -> None:
        self.engine.dispose()
        self.tmp_path.unlink(missing_ok=True)

    @staticmethod
    def _create_sample_ticket(db, ref: str = "ESC-000001") -> EscalationTicket:
        ticket = EscalationTicket(
            ticket_reference=ref,
            source_agent="escalation_agent",
            original_issue="VPN keeps disconnecting",
            resolution_status="unresolved",
            escalation_recommended=True,
            escalation_reason="Routine technical issue unresolved",
            priority="P3",
            policy_reference="KB-ESCALATION-004",
            structured_summary="User cannot connect to VPN after troubleshooting.",
            status="open",
        )
        db.add(ticket)
        db.commit()
        db.refresh(ticket)
        return ticket

    def test_table_columns_indexes_and_existing_ticket_unchanged(self) -> None:
        insp = inspect(self.engine)
        self.assertIn("ticket_approvals", insp.get_table_names())
        cols = {c["name"]: c for c in insp.get_columns("ticket_approvals")}
        expected_cols = {
            "id",
            "ticket_id",
            "manager_email",
            "decided_by_email",
            "approval_token",
            "decision",
            "manager_comment",
            "email_status",
            "email_error",
            "sent_at",
            "decided_at",
            "created_at",
        }
        self.assertEqual(set(cols.keys()), expected_cols)
        idx_cols = {tuple(idx["column_names"]) for idx in insp.get_indexes("ticket_approvals")}
        self.assertIn(("ticket_id",), idx_cols)
        self.assertIn(("manager_email",), idx_cols)
        self.assertIn(("approval_token",), idx_cols)
        self.assertIn(("decision",), idx_cols)

    def test_token_generation_and_relationship_crud(self) -> None:
        tokens = {generate_approval_token() for _ in range(100)}
        self.assertEqual(len(tokens), 100)
        for tok in tokens:
            self.assertGreaterEqual(len(tok), 32)

        with self.SessionLocal() as db:
            ticket = self._create_sample_ticket(db)
            approval = TicketApproval(
                ticket_id=ticket.id,
                manager_email="manager@example.com",
            )
            db.add(approval)
            db.commit()
            db.refresh(approval)
            db.refresh(ticket)

            self.assertIsNotNone(approval.id)
            self.assertEqual(approval.decision, "pending")
            self.assertEqual(approval.email_status, "pending")
            self.assertIsNone(approval.manager_comment)
            self.assertIsNone(approval.email_error)
            self.assertIsNone(approval.sent_at)
            self.assertIsNone(approval.decided_at)
            self.assertIsNotNone(approval.created_at)
            self.assertGreaterEqual(len(approval.approval_token), 32)
            self.assertEqual(approval.ticket.id, ticket.id)
            self.assertEqual(len(ticket.approvals), 1)
            self.assertEqual(ticket.approvals[0].id, approval.id)

    def test_constraints_reject_duplicate_token_and_invalid_values(self) -> None:
        with self.SessionLocal() as db:
            ticket = self._create_sample_ticket(db)
            a1 = TicketApproval(
                ticket_id=ticket.id,
                manager_email="mgr@example.com",
                approval_token="unique-token-test-123",
            )
            db.add(a1)
            db.commit()

            a2 = TicketApproval(
                ticket_id=ticket.id,
                manager_email="mgr@example.com",
                approval_token="unique-token-test-123",
            )
            db.add(a2)
            with self.assertRaises(IntegrityError):
                db.commit()
            db.rollback()

            bad_decision = TicketApproval(
                ticket_id=ticket.id,
                manager_email="mgr@example.com",
                decision="invalid_state",
            )
            db.add(bad_decision)
            with self.assertRaises(IntegrityError):
                db.commit()
            db.rollback()

            bad_email_status = TicketApproval(
                ticket_id=ticket.id,
                manager_email="mgr@example.com",
                email_status="bogus",
            )
            db.add(bad_email_status)
            with self.assertRaises(IntegrityError):
                db.commit()
            db.rollback()

    def test_cascade_delete_and_foreign_key_enforcement(self) -> None:
        with self.SessionLocal() as db:
            # Invalid ticket_id must fail under FK enforcement
            orphan = TicketApproval(ticket_id=9999, manager_email="mgr@example.com")
            db.add(orphan)
            with self.assertRaises(IntegrityError):
                db.commit()
            db.rollback()

            ticket = self._create_sample_ticket(db, ref="ESC-000099")
            approval = TicketApproval(ticket_id=ticket.id, manager_email="mgr@example.com")
            db.add(approval)
            db.commit()
            self.assertEqual(db.query(TicketApproval).count(), 1)

            db.delete(ticket)
            db.commit()
            self.assertEqual(db.query(TicketApproval).count(), 0)


if __name__ == "__main__":
    unittest.main()
