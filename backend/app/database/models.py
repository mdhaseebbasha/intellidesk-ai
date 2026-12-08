"""Initial SQLAlchemy ORM models for IntelliDesk AI."""

from datetime import datetime
import secrets
from typing import Optional

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.connection import Base


def generate_approval_token() -> str:
    """Generate a cryptographically secure, URL-safe approval token."""
    return secrets.token_urlsafe(32)


class Employee(Base):
    """Represents an employee interacting with the IT help desk."""

    __tablename__ = "employees"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    employee_code: Mapped[str] = mapped_column(String(50), unique=True, nullable=False, index=True)
    full_name: Mapped[str] = mapped_column(String(120), nullable=False)
    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False, index=True)
    department: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    job_title: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )

    conversations: Mapped[list["Conversation"]] = relationship(
        "Conversation",
        back_populates="employee",
        cascade="all, delete-orphan",
    )


class Conversation(Base):
    """Represents a help desk conversation session for an employee."""

    __tablename__ = "conversations"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    employee_id: Mapped[int] = mapped_column(
        ForeignKey("employees.id", ondelete="CASCADE"), nullable=False, index=True
    )
    title: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    status: Mapped[str] = mapped_column(String(50), default="active", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )

    employee: Mapped["Employee"] = relationship("Employee", back_populates="conversations")
    messages: Mapped[list["Message"]] = relationship(
        "Message",
        back_populates="conversation",
        cascade="all, delete-orphan",
        order_by="Message.created_at",
    )


class Message(Base):
    """Represents an individual message exchanged within a conversation."""

    __tablename__ = "messages"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    conversation_id: Mapped[int] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    sender_type: Mapped[str] = mapped_column(String(50), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    conversation: Mapped["Conversation"] = relationship("Conversation", back_populates="messages")


class Feedback(Base):
    """Represents post-interaction employee feedback linked to a conversation/employee."""

    __tablename__ = "feedback"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    conversation_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("conversations.id", ondelete="SET NULL"), nullable=True, index=True
    )
    employee_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("employees.id", ondelete="SET NULL"), nullable=True, index=True
    )
    resolution_status: Mapped[str] = mapped_column(String(32), nullable=False)
    rating: Mapped[int] = mapped_column(Integer, nullable=False)
    comment: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    escalation_needed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    escalation_reason: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    conversation: Mapped[Optional["Conversation"]] = relationship("Conversation")
    employee: Mapped[Optional["Employee"]] = relationship("Employee")


class EscalationTicket(Base):
    """Represents a persisted IT escalation ticket when escalation and ticket creation apply."""

    __tablename__ = "escalation_tickets"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    ticket_reference: Mapped[str] = mapped_column(String(32), unique=True, nullable=False, index=True)
    conversation_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("conversations.id", ondelete="SET NULL"), nullable=True, index=True
    )
    employee_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("employees.id", ondelete="SET NULL"), nullable=True, index=True
    )
    feedback_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("feedback.id", ondelete="SET NULL"), nullable=True, index=True
    )
    source_agent: Mapped[str] = mapped_column(String(64), nullable=False)
    original_issue: Mapped[str] = mapped_column(Text, nullable=False)
    resolution_status: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    escalation_recommended: Mapped[bool] = mapped_column(Boolean, nullable=False)
    escalation_reason: Mapped[str] = mapped_column(Text, nullable=False)
    priority: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    policy_reference: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    structured_summary: Mapped[str] = mapped_column(Text, nullable=False)
    attempted_steps: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    citations: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    missing_information: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="open", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    conversation: Mapped[Optional["Conversation"]] = relationship("Conversation")
    employee: Mapped[Optional["Employee"]] = relationship("Employee")
    feedback: Mapped[Optional["Feedback"]] = relationship("Feedback")
    approvals: Mapped[list["TicketApproval"]] = relationship(
        "TicketApproval",
        back_populates="ticket",
        cascade="all, delete-orphan",
        order_by="TicketApproval.created_at",
    )
    notifications: Mapped[list["TicketNotification"]] = relationship(
        "TicketNotification",
        back_populates="ticket",
        cascade="all, delete-orphan",
        order_by="TicketNotification.created_at",
    )


class TicketApproval(Base):
    """Represents a manager approval request and decision for an escalation ticket."""

    __tablename__ = "ticket_approvals"
    __table_args__ = (
        CheckConstraint(
            "decision IN ('pending', 'approved', 'rejected')",
            name="ck_ticket_approvals_decision",
        ),
        CheckConstraint(
            "email_status IN ('pending', 'sent', 'failed')",
            name="ck_ticket_approvals_email_status",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    ticket_id: Mapped[int] = mapped_column(
        ForeignKey("escalation_tickets.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    manager_email: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    decided_by_email: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    approval_token: Mapped[str] = mapped_column(
        String(128),
        unique=True,
        nullable=False,
        index=True,
        default=generate_approval_token,
    )
    decision: Mapped[str] = mapped_column(
        String(32), default="pending", nullable=False, index=True
    )
    manager_comment: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    email_status: Mapped[str] = mapped_column(
        String(32), default="pending", nullable=False
    )
    email_error: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    sent_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    decided_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    ticket: Mapped["EscalationTicket"] = relationship(
        "EscalationTicket", back_populates="approvals"
    )


class TicketNotification(Base):
    """Tracks IT/security escalation notifications separately from manager approval requests."""

    __tablename__ = "ticket_notifications"
    __table_args__ = (
        UniqueConstraint(
            "ticket_id",
            "notification_type",
            name="uq_ticket_notifications_ticket_type",
        ),
        CheckConstraint(
            "email_status IN ('pending', 'sent', 'failed', 'skipped')",
            name="ck_ticket_notifications_email_status",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    ticket_id: Mapped[int] = mapped_column(
        ForeignKey("escalation_tickets.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    notification_type: Mapped[str] = mapped_column(
        String(32), default="it_escalation", nullable=False
    )
    recipients: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    email_status: Mapped[str] = mapped_column(
        String(32), default="pending", nullable=False, index=True
    )
    email_error: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    sent_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )

    ticket: Mapped["EscalationTicket"] = relationship(
        "EscalationTicket", back_populates="notifications"
    )
