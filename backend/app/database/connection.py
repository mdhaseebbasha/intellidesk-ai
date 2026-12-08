"""SQLite database connection, session management, and initialization."""

from collections.abc import Generator
import logging
import os
from pathlib import Path

from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

logger = logging.getLogger("intellidesk.database")

BASE_DIR = Path(__file__).resolve().parent.parent.parent
DATA_DIR = BASE_DIR / "data"
DEFAULT_DB_PATH = DATA_DIR / "intellidesk.db"


def _ensure_data_directory(db_url: str) -> None:
    """Ensure the SQLite data directory exists before opening connections."""
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        if db_url.startswith("sqlite:///") and not db_url.startswith("sqlite:///:memory:"):
            raw_path = db_url.removeprefix("sqlite:///")
            db_path = Path(raw_path)
            if not db_path.is_absolute():
                db_path = BASE_DIR / db_path
            db_path.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        logger.error("Failed to create database data directory: %s", exc)
        raise


def _resolve_database_url() -> str:
    """Resolve the database URL from environment or default to backend/data/intellidesk.db."""
    configured_url = os.getenv("DATABASE_URL", "").strip()
    if configured_url:
        return configured_url
    return f"sqlite:///{DEFAULT_DB_PATH.as_posix()}"


DATABASE_URL = _resolve_database_url()
_ensure_data_directory(DATABASE_URL)

_connect_args = {"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {}

engine = create_engine(
    DATABASE_URL,
    connect_args=_connect_args,
    echo=False,
    future=True,
)


@event.listens_for(engine, "connect")
def _set_sqlite_pragma(dbapi_connection, _connection_record) -> None:
    """Enable foreign key constraints for SQLite connections."""
    if DATABASE_URL.startswith("sqlite"):
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA foreign_keys=ON")
        finally:
            cursor.close()


SessionLocal = sessionmaker(
    autocommit=False,
    autoflush=False,
    bind=engine,
    expire_on_commit=False,
)


class Base(DeclarativeBase):
    """Base class for all SQLAlchemy ORM models."""


def get_db() -> Generator[Session, None, None]:
    """Provide a transactional database session per request."""
    db = SessionLocal()
    try:
        yield db
    except SQLAlchemyError:
        db.rollback()
        logger.exception("Database error encountered; transaction rolled back.")
        raise
    finally:
        db.close()


def apply_additive_migrations(target_engine=engine) -> bool:
    """Safely apply non-destructive additive column migrations while preserving existing rows."""
    inspector = inspect(target_engine)
    if not inspector.has_table("ticket_approvals"):
        return False

    existing_columns = {col["name"] for col in inspector.get_columns("ticket_approvals")}
    if "decided_by_email" in existing_columns:
        return False

    with target_engine.begin() as connection:
        connection.execute(
            text("ALTER TABLE ticket_approvals ADD COLUMN decided_by_email VARCHAR(255)")
        )
    logger.info("Applied additive migration: added decided_by_email column to ticket_approvals.")
    return True


def init_db() -> None:
    """Create all registered database tables if they do not already exist."""
    try:
        _ensure_data_directory(DATABASE_URL)
        from app.database import models  # noqa: F401

        Base.metadata.create_all(bind=engine)
        apply_additive_migrations(engine)
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
        logger.info("Database initialized successfully at %s", DATABASE_URL)
    except (SQLAlchemyError, OSError):
        logger.exception("Failed to initialize database.")
        raise
