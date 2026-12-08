"""Database package exports for IntelliDesk AI."""

from app.database.connection import (
    DATABASE_URL,
    DATA_DIR,
    Base,
    SessionLocal,
    apply_additive_migrations,
    engine,
    get_db,
    init_db,
)
from app.database.models import (
    Conversation,
    Employee,
    EscalationTicket,
    Feedback,
    Message,
    TicketApproval,
    TicketNotification,
    generate_approval_token,
)

__all__ = [
    "Base",
    "Conversation",
    "DATA_DIR",
    "DATABASE_URL",
    "Employee",
    "EscalationTicket",
    "Feedback",
    "Message",
    "SessionLocal",
    "TicketApproval",
    "TicketNotification",
    "apply_additive_migrations",
    "engine",
    "generate_approval_token",
    "get_db",
    "init_db",
]
