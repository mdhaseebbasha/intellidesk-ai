"""Reusable SMTP email-sending service for IntelliDesk AI."""

from collections.abc import Sequence
from dataclasses import dataclass
from email.message import EmailMessage
from functools import lru_cache
import logging
import os
from pathlib import Path
import re
import smtplib
import socket
import ssl
from typing import Optional, Union

from dotenv import load_dotenv

logger = logging.getLogger("intellidesk.services.email")

BASE_DIR = Path(__file__).resolve().parent.parent.parent
ENV_FILE = BASE_DIR / ".env"
DEFAULT_SMTP_PORT = 587
DEFAULT_SMTP_TIMEOUT_SECONDS = 15.0

_HEADER_NEWLINE_RE = re.compile(r"[\r\n]")
_BASIC_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class EmailServiceError(Exception):
    """Base exception for email delivery and configuration errors."""

    def __init__(self, message: str, status_code: int = 502) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


class EmailConfigurationError(EmailServiceError):
    """Raised when required SMTP settings are missing or invalid."""

    def __init__(
        self,
        message: str = "Email service is not configured. Verify SMTP settings in backend/.env.",
    ) -> None:
        super().__init__(message=message, status_code=503)


class EmailInputError(EmailServiceError):
    """Raised when recipient, subject, or body input fails validation."""

    def __init__(self, message: str) -> None:
        super().__init__(message=message, status_code=400)


class EmailAuthenticationError(EmailServiceError):
    """Raised when the SMTP server rejects configured credentials."""

    def __init__(
        self,
        message: str = "SMTP authentication failed. Verify configured email credentials.",
    ) -> None:
        super().__init__(message=message, status_code=502)


class EmailTimeoutError(EmailServiceError):
    """Raised when an SMTP connection or send operation times out."""

    def __init__(
        self,
        message: str = "SMTP request timed out while sending email.",
    ) -> None:
        super().__init__(message=message, status_code=504)


class EmailDeliveryError(EmailServiceError):
    """Raised when SMTP transport or delivery fails."""

    def __init__(
        self,
        message: str = "Failed to send email via SMTP.",
        status_code: int = 502,
    ) -> None:
        super().__init__(message=message, status_code=status_code)


@dataclass(frozen=True)
class EmailSendResult:
    """Structured outcome returned after an email is handed off to SMTP."""

    recipient: str
    subject: str
    from_email: str
    status: str = "sent"


@dataclass(frozen=True)
class MultiRecipientEmailSendResult:
    """Structured outcome returned after an email is sent to one or more recipients."""

    recipients: tuple[str, ...]
    subject: str
    from_email: str
    status: str = "sent"


def _parse_bool(raw_value: Optional[str], *, default: bool = True) -> bool:
    """Parse boolean environment strings safely without raising on whitespace."""
    if raw_value is None or not raw_value.strip():
        return default
    normalized = raw_value.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    return default


def _parse_port(raw_value: Optional[str], *, default: int = DEFAULT_SMTP_PORT) -> Optional[int]:
    """Parse an integer TCP port in range 1..65535, returning None if invalid."""
    if raw_value is None or not raw_value.strip():
        return default
    try:
        parsed = int(raw_value.strip())
    except ValueError:
        return None
    if 1 <= parsed <= 65535:
        return parsed
    return None


def _validate_single_email_address(value: Optional[str], field_name: str) -> str:
    """Validate an email address for basic format and reject header-injection newlines."""
    if not isinstance(value, str) or not value.strip():
        raise EmailInputError(f"{field_name} must not be empty.")
    cleaned = value.strip()
    if _HEADER_NEWLINE_RE.search(cleaned):
        raise EmailInputError(f"{field_name} contains invalid newline characters.")
    if not _BASIC_EMAIL_RE.match(cleaned):
        raise EmailInputError(f"{field_name} must be a valid email address.")
    return cleaned


def parse_email_list(
    raw_emails: Optional[Union[str, Sequence[str]]],
    *,
    field_name: str = "recipients",
) -> list[str]:
    """Parse comma-separated or sequence email inputs, trimming whitespace and deduplicating."""
    if raw_emails is None:
        return []

    if isinstance(raw_emails, str):
        if _HEADER_NEWLINE_RE.search(raw_emails):
            raise EmailInputError(f"{field_name} contains invalid newline characters.")
        candidates = raw_emails.split(",")
    elif isinstance(raw_emails, Sequence) and not isinstance(raw_emails, (bytes, bytearray)):
        candidates = []
        for entry in raw_emails:
            if not isinstance(entry, str):
                raise EmailInputError(f"{field_name} entries must be email address strings.")
            if _HEADER_NEWLINE_RE.search(entry):
                raise EmailInputError(f"{field_name} contains invalid newline characters.")
            candidates.extend(entry.split(","))
    else:
        raise EmailInputError(f"{field_name} must be a comma-separated string or list of email addresses.")

    cleaned_list: list[str] = []
    seen: set[str] = set()
    for raw_item in candidates:
        stripped = raw_item.strip()
        if not stripped:
            continue
        validated = _validate_single_email_address(stripped, field_name)
        dedupe_key = validated.lower()
        if dedupe_key in seen:
            continue
        seen.add(dedupe_key)
        cleaned_list.append(validated)

    return cleaned_list


class EmailService:
    """Reusable SMTP client supporting STARTTLS and optional configuration."""

    def __init__(
        self,
        *,
        host: Optional[str] = None,
        port: Optional[int] = None,
        username: Optional[str] = None,
        password: Optional[str] = None,
        from_email: Optional[str] = None,
        use_tls: Optional[bool] = None,
        timeout: float = DEFAULT_SMTP_TIMEOUT_SECONDS,
        manager_emails: Optional[Union[str, Sequence[str]]] = None,
        it_team_emails: Optional[Union[str, Sequence[str]]] = None,
    ) -> None:
        self._load_env()

        self.host = (
            host.strip() if host is not None else os.getenv("SMTP_HOST", "").strip()
        )
        if port is not None:
            self.port: Optional[int] = port if 1 <= port <= 65535 else None
        else:
            self.port = _parse_port(os.getenv("SMTP_PORT"))

        self.username = (
            username.strip()
            if username is not None
            else os.getenv("SMTP_USERNAME", "").strip()
        )
        self._password = (
            password.strip()
            if password is not None
            else os.getenv("SMTP_PASSWORD", "").strip()
        )

        raw_from = (
            from_email.strip()
            if from_email is not None
            else os.getenv("SMTP_FROM_EMAIL", "").strip()
        )
        self.from_email = raw_from or self.username

        self.use_tls = (
            bool(use_tls)
            if use_tls is not None
            else _parse_bool(os.getenv("SMTP_USE_TLS"), default=True)
        )

        if timeout <= 0:
            raise EmailConfigurationError("SMTP timeout must be greater than zero.")
        self.timeout = float(timeout)

        if manager_emails is not None:
            self._manager_emails_source: Optional[Union[str, Sequence[str]]] = manager_emails
            self._manager_emails_from_env = False
        else:
            configured_managers = os.getenv("MANAGER_EMAILS", "").strip()
            legacy_manager = os.getenv("MANAGER_EMAIL", "").strip()
            self._manager_emails_source = configured_managers or legacy_manager or None
            self._manager_emails_from_env = True

        if it_team_emails is not None:
            self._it_team_emails_source: Optional[Union[str, Sequence[str]]] = it_team_emails
            self._it_team_emails_from_env = False
        else:
            configured_it = os.getenv("IT_TEAM_EMAILS", "").strip()
            self._it_team_emails_source = configured_it or None
            self._it_team_emails_from_env = True

    @staticmethod
    def _resolve_recipient_list(
        source: Optional[Union[str, Sequence[str]]],
        *,
        field_name: str,
        from_env: bool,
    ) -> list[str]:
        """Parse and validate a configured recipient list without hiding malformed inputs."""
        try:
            return parse_email_list(source, field_name=field_name)
        except EmailInputError as exc:
            if from_env:
                raise EmailConfigurationError(
                    f"Invalid email address configured in {field_name}: {exc.message}"
                ) from exc
            raise

    def get_manager_emails(self) -> list[str]:
        """Return validated manager recipients from MANAGER_EMAILS (falling back to MANAGER_EMAIL)."""
        return self._resolve_recipient_list(
            self._manager_emails_source,
            field_name="MANAGER_EMAILS",
            from_env=self._manager_emails_from_env,
        )

    def get_it_team_emails(self) -> list[str]:
        """Return validated IT support recipients configured in IT_TEAM_EMAILS."""
        return self._resolve_recipient_list(
            self._it_team_emails_source,
            field_name="IT_TEAM_EMAILS",
            from_env=self._it_team_emails_from_env,
        )

    @property
    def manager_emails(self) -> list[str]:
        """Configured manager recipients resolved from MANAGER_EMAILS / MANAGER_EMAIL."""
        return self.get_manager_emails()

    @property
    def it_team_emails(self) -> list[str]:
        """Configured IT support recipients resolved from IT_TEAM_EMAILS."""
        return self.get_it_team_emails()

    @staticmethod
    def _load_env() -> None:
        """Load environment variables from backend/.env if present without overwriting existing env."""
        try:
            if ENV_FILE.is_file():
                load_dotenv(dotenv_path=ENV_FILE, override=False)
        except OSError as exc:
            logger.error("Failed to access .env file while loading email configuration: %s", type(exc).__name__)

    def is_configured(self) -> bool:
        """Return True only when all required SMTP connection and credential fields are valid."""
        return bool(
            self.host
            and self.port is not None
            and self.username
            and self._password
            and self.from_email
            and not _HEADER_NEWLINE_RE.search(self.from_email)
            and _BASIC_EMAIL_RE.match(self.from_email)
        )

    def _validate_configuration(self) -> int:
        """Validate SMTP settings before attempting network I/O without leaking secrets."""
        missing: list[str] = []
        if not self.host:
            missing.append("SMTP_HOST")
        if self.port is None:
            missing.append("SMTP_PORT")
        if not self.username:
            missing.append("SMTP_USERNAME")
        if not self._password:
            missing.append("SMTP_PASSWORD")
        if not self.from_email:
            missing.append("SMTP_FROM_EMAIL")

        if missing:
            raise EmailConfigurationError(
                f"Email service is not configured (missing or invalid: {', '.join(missing)})."
            )

        if _HEADER_NEWLINE_RE.search(self.from_email) or not _BASIC_EMAIL_RE.match(self.from_email):
            raise EmailConfigurationError("Configured SMTP_FROM_EMAIL is not a valid email address.")

        assert self.port is not None
        return self.port

    def _build_mime_payload(
        self,
        *,
        to_header: str,
        subject: str,
        text_body: str,
        html_body: Optional[str] = None,
    ) -> EmailMessage:
        """Validate subject/body inputs and assemble a MIME EmailMessage."""
        if not isinstance(subject, str) or not subject.strip():
            raise EmailInputError("Email subject must not be empty.")
        cleaned_subject = subject.strip()
        if _HEADER_NEWLINE_RE.search(cleaned_subject):
            raise EmailInputError("Email subject contains invalid newline characters.")

        if not isinstance(text_body, str) or not text_body.strip():
            raise EmailInputError("Email plain-text body must not be empty.")

        message = EmailMessage()
        message["From"] = self.from_email
        message["To"] = to_header
        message["Subject"] = cleaned_subject
        message.set_content(text_body)

        if isinstance(html_body, str) and html_body.strip():
            message.add_alternative(html_body, subtype="html")

        return message

    def build_message(
        self,
        *,
        recipient: str,
        subject: str,
        text_body: str,
        html_body: Optional[str] = None,
    ) -> EmailMessage:
        """Validate inputs and construct a MIME EmailMessage safely."""
        cleaned_recipient = _validate_single_email_address(recipient, "recipient")
        return self._build_mime_payload(
            to_header=cleaned_recipient,
            subject=subject,
            text_body=text_body,
            html_body=html_body,
        )

    def _deliver_message(
        self,
        *,
        message: EmailMessage,
        port: int,
        to_addrs: Optional[Sequence[str]] = None,
    ) -> None:
        """Send an assembled EmailMessage via SMTP while keeping credentials private."""
        try:
            with smtplib.SMTP(self.host, port, timeout=self.timeout) as smtp_client:
                smtp_client.ehlo()
                if self.use_tls:
                    tls_context = ssl.create_default_context()
                    smtp_client.starttls(context=tls_context)
                    smtp_client.ehlo()
                smtp_client.login(self.username, self._password)
                if to_addrs is None:
                    smtp_client.send_message(message)
                else:
                    smtp_client.send_message(message, to_addrs=list(to_addrs))
        except smtplib.SMTPAuthenticationError as exc:
            logger.warning("SMTP authentication failed (code=%s).", getattr(exc, "smtp_code", "unknown"))
            raise EmailAuthenticationError() from exc
        except (TimeoutError, socket.timeout) as exc:
            logger.warning("SMTP operation timed out after %.1fs.", self.timeout)
            raise EmailTimeoutError() from exc
        except (smtplib.SMTPException, OSError) as exc:
            logger.error("SMTP delivery failed (%s).", type(exc).__name__)
            raise EmailDeliveryError(
                f"Failed to send email via SMTP ({type(exc).__name__})."
            ) from exc

    def send_email(
        self,
        *,
        recipient: str,
        subject: str,
        text_body: str,
        html_body: Optional[str] = None,
    ) -> EmailSendResult:
        """Send an email via SMTP with optional STARTTLS and authentication."""
        port = self._validate_configuration()
        message = self.build_message(
            recipient=recipient,
            subject=subject,
            text_body=text_body,
            html_body=html_body,
        )
        self._deliver_message(message=message, port=port)

        logger.info("Email sent via SMTP to '%s' (subject='%s').", message["To"], message["Subject"])
        return EmailSendResult(
            recipient=message["To"],
            subject=message["Subject"],
            from_email=self.from_email,
            status="sent",
        )

    def send_email_to_recipients(
        self,
        *,
        recipients: Union[str, Sequence[str]],
        subject: str,
        text_body: str,
        html_body: Optional[str] = None,
    ) -> MultiRecipientEmailSendResult:
        """Validate recipient list and send an email to multiple recipients via SMTP."""
        port = self._validate_configuration()
        cleaned_recipients = parse_email_list(recipients, field_name="recipients")
        if not cleaned_recipients:
            raise EmailInputError("At least one valid recipient email address is required.")

        message = self._build_mime_payload(
            to_header=", ".join(cleaned_recipients),
            subject=subject,
            text_body=text_body,
            html_body=html_body,
        )
        self._deliver_message(message=message, port=port, to_addrs=cleaned_recipients)

        logger.info(
            "Email sent via SMTP to %d recipient(s) (subject='%s').",
            len(cleaned_recipients),
            message["Subject"],
        )
        return MultiRecipientEmailSendResult(
            recipients=tuple(cleaned_recipients),
            subject=message["Subject"],
            from_email=self.from_email,
            status="sent",
        )


@lru_cache(maxsize=1)
def get_email_service() -> EmailService:
    """Return a singleton EmailService configured from backend/.env."""
    return EmailService()


def send_email(
    recipient: str,
    subject: str,
    text_body: str,
    html_body: Optional[str] = None,
    *,
    email_service: Optional[EmailService] = None,
) -> EmailSendResult:
    """Reusable helper function to send an email via EmailService."""
    service = email_service or get_email_service()
    return service.send_email(
        recipient=recipient,
        subject=subject,
        text_body=text_body,
        html_body=html_body,
    )


def send_email_to_recipients(
    recipients: Union[str, Sequence[str]],
    subject: str,
    text_body: str,
    html_body: Optional[str] = None,
    *,
    email_service: Optional[EmailService] = None,
) -> MultiRecipientEmailSendResult:
    """Reusable helper function to send an email to multiple recipients via EmailService."""
    service = email_service or get_email_service()
    return service.send_email_to_recipients(
        recipients=recipients,
        subject=subject,
        text_body=text_body,
        html_body=html_body,
    )
