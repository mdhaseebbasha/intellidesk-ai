"""Focused unit tests for EmailService using mocked smtplib (no real emails sent)."""

import logging
import os
import smtplib
import socket
import sys
from pathlib import Path
import unittest
from unittest.mock import MagicMock, patch

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.services.email_service import (  # noqa: E402
    DEFAULT_SMTP_TIMEOUT_SECONDS,
    EmailAuthenticationError,
    EmailConfigurationError,
    EmailDeliveryError,
    EmailInputError,
    EmailSendResult,
    EmailService,
    EmailTimeoutError,
    MultiRecipientEmailSendResult,
    parse_email_list,
    send_email,
    send_email_to_recipients,
)


class EmailServiceTests(unittest.TestCase):
    """Verify SMTP configuration handling, MIME generation, TLS/auth, and error safety."""

    def test_optional_when_unconfigured_never_connects(self) -> None:
        with patch.object(EmailService, "_load_env"), patch.dict(os.environ, {}, clear=True):
            service = EmailService()
            self.assertFalse(service.is_configured())

            with patch("app.services.email_service.smtplib.SMTP") as mock_smtp:
                with self.assertRaises(EmailConfigurationError) as ctx:
                    service.send_email(
                        recipient="manager@example.com",
                        subject="Approval Request",
                        text_body="Please review ticket ESC-000001.",
                    )
                mock_smtp.assert_not_called()
                self.assertEqual(ctx.exception.status_code, 503)
                self.assertIn("SMTP_HOST", ctx.exception.message)

    def test_reads_smtp_settings_from_environment(self) -> None:
        env_values = {
            "SMTP_HOST": "smtp.gmail.com",
            "SMTP_PORT": "587",
            "SMTP_USERNAME": "helpdesk@example.com",
            "SMTP_PASSWORD": "super-secret-app-password",
            "SMTP_FROM_EMAIL": "IntelliDesk <helpdesk@example.com>",
            "SMTP_USE_TLS": "true",
        }
        # Note: SMTP_FROM_EMAIL with display name is only valid if bare email; test bare address here.
        env_values["SMTP_FROM_EMAIL"] = "helpdesk@example.com"
        with patch.object(EmailService, "_load_env"), patch.dict(os.environ, env_values, clear=True):
            service = EmailService()
            self.assertTrue(service.is_configured())
            self.assertEqual(service.host, "smtp.gmail.com")
            self.assertEqual(service.port, 587)
            self.assertEqual(service.username, "helpdesk@example.com")
            self.assertEqual(service.from_email, "helpdesk@example.com")
            self.assertTrue(service.use_tls)

    def test_send_email_with_starttls_and_html_body(self) -> None:
        service = EmailService(
            host="smtp.gmail.com",
            port=587,
            username="bot@example.com",
            password="app-password-secret",
            from_email="bot@example.com",
            use_tls=True,
            timeout=12.0,
        )

        mock_client = MagicMock()
        mock_smtp_cm = MagicMock()
        mock_smtp_cm.__enter__.return_value = mock_client
        mock_smtp_cm.__exit__.return_value = False

        with patch("app.services.email_service.smtplib.SMTP", return_value=mock_smtp_cm) as mock_smtp:
            result = send_email(
                recipient="manager@example.com",
                subject="Ticket ESC-000001 Approval Needed",
                text_body="Plain text summary for ESC-000001.",
                html_body="<p>HTML summary for <strong>ESC-000001</strong>.</p>",
                email_service=service,
            )

        self.assertIsInstance(result, EmailSendResult)
        self.assertEqual(result.status, "sent")
        self.assertEqual(result.recipient, "manager@example.com")
        self.assertEqual(result.from_email, "bot@example.com")

        mock_smtp.assert_called_once_with("smtp.gmail.com", 587, timeout=12.0)
        self.assertEqual(mock_client.ehlo.call_count, 2)
        mock_client.starttls.assert_called_once()
        mock_client.login.assert_called_once_with("bot@example.com", "app-password-secret")
        mock_client.send_message.assert_called_once()

        sent_msg = mock_client.send_message.call_args.args[0]
        self.assertEqual(sent_msg["From"], "bot@example.com")
        self.assertEqual(sent_msg["To"], "manager@example.com")
        self.assertEqual(sent_msg["Subject"], "Ticket ESC-000001 Approval Needed")
        self.assertTrue(sent_msg.is_multipart())
        payloads = sent_msg.get_payload()
        self.assertEqual(len(payloads), 2)
        self.assertIn("Plain text summary for ESC-000001.", payloads[0].get_content())
        self.assertIn("<strong>ESC-000001</strong>", payloads[1].get_content())

    def test_send_email_without_tls_skips_starttls(self) -> None:
        service = EmailService(
            host="localhost",
            port=1025,
            username="dev@example.com",
            password="dev-password",
            from_email="dev@example.com",
            use_tls=False,
        )

        mock_client = MagicMock()
        mock_smtp_cm = MagicMock()
        mock_smtp_cm.__enter__.return_value = mock_client
        mock_smtp_cm.__exit__.return_value = False

        with patch("app.services.email_service.smtplib.SMTP", return_value=mock_smtp_cm) as mock_smtp:
            result = service.send_email(
                recipient="manager@example.com",
                subject="Plain Only",
                text_body="Hello manager.",
            )

        mock_smtp.assert_called_once_with("localhost", 1025, timeout=DEFAULT_SMTP_TIMEOUT_SECONDS)
        mock_client.starttls.assert_not_called()
        mock_client.login.assert_called_once_with("dev@example.com", "dev-password")
        sent_msg = mock_client.send_message.call_args.args[0]
        self.assertFalse(sent_msg.is_multipart())
        self.assertEqual(result.status, "sent")

    def test_auth_failure_does_not_expose_credentials(self) -> None:
        secret = "my-gmail-app-secret-1234"
        service = EmailService(
            host="smtp.gmail.com",
            port=587,
            username="bot@example.com",
            password=secret,
            from_email="bot@example.com",
            use_tls=True,
        )

        mock_client = MagicMock()
        mock_client.login.side_effect = smtplib.SMTPAuthenticationError(
            535, f"Username and Password not accepted for {secret}".encode("utf-8")
        )
        mock_smtp_cm = MagicMock()
        mock_smtp_cm.__enter__.return_value = mock_client
        mock_smtp_cm.__exit__.return_value = False

        with (
            patch("app.services.email_service.smtplib.SMTP", return_value=mock_smtp_cm),
            self.assertLogs("intellidesk.services.email", level=logging.WARNING) as log_cm,
        ):
            with self.assertRaises(EmailAuthenticationError) as ctx:
                service.send_email(
                    recipient="manager@example.com",
                    subject="Test",
                    text_body="Body",
                )

        self.assertEqual(ctx.exception.status_code, 502)
        self.assertNotIn(secret, ctx.exception.message)
        self.assertNotIn(secret, "\n".join(log_cm.output))

    def test_timeout_and_smtp_errors_handled_safely(self) -> None:
        secret = "top-secret-pass"
        service = EmailService(
            host="smtp.gmail.com",
            port=587,
            username="bot@example.com",
            password=secret,
            from_email="bot@example.com",
        )

        with patch("app.services.email_service.smtplib.SMTP", side_effect=socket.timeout("timed out")):
            with self.assertRaises(EmailTimeoutError) as ctx_to:
                service.send_email(recipient="m@example.com", subject="Hi", text_body="Text")
            self.assertEqual(ctx_to.exception.status_code, 504)

        with patch(
            "app.services.email_service.smtplib.SMTP",
            side_effect=smtplib.SMTPConnectError(421, b"Service unavailable"),
        ):
            with self.assertRaises(EmailDeliveryError) as ctx_del:
                service.send_email(recipient="m@example.com", subject="Hi", text_body="Text")
            self.assertEqual(ctx_del.exception.status_code, 502)
            self.assertNotIn(secret, ctx_del.exception.message)

    def test_input_validation_rejects_invalid_and_header_injection(self) -> None:
        service = EmailService(
            host="smtp.gmail.com",
            port=587,
            username="bot@example.com",
            password="pw",
            from_email="bot@example.com",
        )

        with patch("app.services.email_service.smtplib.SMTP") as mock_smtp:
            for bad_kwargs in (
                {"recipient": "not-an-email", "subject": "Ok", "text_body": "Body"},
                {"recipient": "a@b.com\r\nBcc: evil@x.com", "subject": "Ok", "text_body": "Body"},
                {"recipient": "a@b.com", "subject": "Bad\nSubject", "text_body": "Body"},
                {"recipient": "a@b.com", "subject": "   ", "text_body": "Body"},
                {"recipient": "a@b.com", "subject": "Ok", "text_body": "   "},
            ):
                with self.assertRaises(EmailInputError):
                    service.send_email(**bad_kwargs)
            mock_smtp.assert_not_called()

    def test_parse_email_list_handles_valid_empty_duplicate_and_invalid_inputs(self) -> None:
        self.assertEqual(
            parse_email_list("  mgr1@example.com , mgr2@example.com  "),
            ["mgr1@example.com", "mgr2@example.com"],
        )
        self.assertEqual(
            parse_email_list("it1@example.com, IT1@example.com, , it2@example.com, it1@EXAMPLE.com"),
            ["it1@example.com", "it2@example.com"],
        )
        self.assertEqual(
            parse_email_list(["ops1@example.com", "ops2@example.com, ops1@example.com"]),
            ["ops1@example.com", "ops2@example.com"],
        )
        self.assertEqual(parse_email_list(None), [])
        self.assertEqual(parse_email_list(""), [])
        self.assertEqual(parse_email_list("  ,  , "), [])
        self.assertEqual(parse_email_list([]), [])

        for bad_value in (
            "invalid-email",
            "ok@example.com, not-an-email",
            "ok@example.com\r\nBcc: attacker@evil.com",
            ["ok@example.com", "bad"],
            ["ok@example.com", 123],  # type: ignore[list-item]
        ):
            with self.assertRaises(EmailInputError):
                parse_email_list(bad_value)  # type: ignore[arg-type]

    def test_reads_manager_and_it_team_email_lists_with_backward_compatibility(self) -> None:
        # Backward compatibility: falls back to singular MANAGER_EMAIL when MANAGER_EMAILS is unset.
        with patch.object(EmailService, "_load_env"), patch.dict(
            os.environ,
            {"MANAGER_EMAIL": "  legacy.manager@example.com  "},
            clear=True,
        ):
            service = EmailService()
            self.assertEqual(service.manager_emails, ["legacy.manager@example.com"])
            self.assertEqual(service.get_manager_emails(), ["legacy.manager@example.com"])
            self.assertEqual(service.it_team_emails, [])

        # Plural MANAGER_EMAILS and IT_TEAM_EMAILS parse, strip, and deduplicate.
        with patch.object(EmailService, "_load_env"), patch.dict(
            os.environ,
            {
                "MANAGER_EMAIL": "legacy.manager@example.com",
                "MANAGER_EMAILS": "mgr1@example.com, MGR1@example.com , mgr2@example.com",
                "IT_TEAM_EMAILS": "it-oncall@example.com, sec@example.com, IT-ONCALL@example.com",
            },
            clear=True,
        ):
            service = EmailService()
            self.assertEqual(service.manager_emails, ["mgr1@example.com", "mgr2@example.com"])
            self.assertEqual(service.it_team_emails, ["it-oncall@example.com", "sec@example.com"])

        # Empty MANAGER_EMAILS falls back cleanly to MANAGER_EMAIL.
        with patch.object(EmailService, "_load_env"), patch.dict(
            os.environ,
            {
                "MANAGER_EMAIL": "fallback@example.com",
                "MANAGER_EMAILS": "   ",
                "IT_TEAM_EMAILS": " , ",
            },
            clear=True,
        ):
            service = EmailService()
            self.assertEqual(service.manager_emails, ["fallback@example.com"])
            self.assertEqual(service.it_team_emails, [])

        # Invalid address configured in environment raises EmailConfigurationError.
        with patch.object(EmailService, "_load_env"), patch.dict(
            os.environ,
            {"IT_TEAM_EMAILS": "valid@example.com, broken-address"},
            clear=True,
        ):
            service = EmailService()
            with self.assertRaises(EmailConfigurationError) as ctx:
                _ = service.it_team_emails
            self.assertIn("IT_TEAM_EMAILS", ctx.exception.message)

    def test_send_email_to_recipients_success_validation_and_error_safety(self) -> None:
        secret = "multi-recipient-secret-pw"
        service = EmailService(
            host="smtp.gmail.com",
            port=587,
            username="bot@example.com",
            password=secret,
            from_email="bot@example.com",
            use_tls=True,
        )

        mock_client = MagicMock()
        mock_smtp_cm = MagicMock()
        mock_smtp_cm.__enter__.return_value = mock_client
        mock_smtp_cm.__exit__.return_value = False

        with patch("app.services.email_service.smtplib.SMTP", return_value=mock_smtp_cm) as mock_smtp:
            result = send_email_to_recipients(
                recipients="it1@example.com, IT1@example.com , it2@example.com",
                subject="Urgent: Ticket ESC-000010",
                text_body="Technical escalation details for ESC-000010.",
                html_body="<p>Technical escalation for <strong>ESC-000010</strong>.</p>",
                email_service=service,
            )

        self.assertIsInstance(result, MultiRecipientEmailSendResult)
        self.assertEqual(result.status, "sent")
        self.assertEqual(result.recipients, ("it1@example.com", "it2@example.com"))
        self.assertEqual(result.from_email, "bot@example.com")

        mock_smtp.assert_called_once_with("smtp.gmail.com", 587, timeout=DEFAULT_SMTP_TIMEOUT_SECONDS)
        mock_client.starttls.assert_called_once()
        mock_client.login.assert_called_once_with("bot@example.com", secret)
        mock_client.send_message.assert_called_once()

        sent_msg = mock_client.send_message.call_args.args[0]
        self.assertEqual(sent_msg["To"], "it1@example.com, it2@example.com")
        self.assertEqual(
            mock_client.send_message.call_args.kwargs.get("to_addrs"),
            ["it1@example.com", "it2@example.com"],
        )

        # Rejects empty or invalid recipient lists before opening SMTP connections.
        with patch("app.services.email_service.smtplib.SMTP") as mock_smtp_no_conn:
            for bad_recipients in ("", " , ", [], "valid@example.com, not-valid"):
                with self.assertRaises(EmailInputError):
                    service.send_email_to_recipients(
                        recipients=bad_recipients,
                        subject="Escalation",
                        text_body="Details",
                    )
            mock_smtp_no_conn.assert_not_called()

        # Authentication error stays sanitized and never leaks credentials.
        auth_client = MagicMock()
        auth_client.login.side_effect = smtplib.SMTPAuthenticationError(
            535, f"Bad credentials {secret}".encode("utf-8")
        )
        auth_cm = MagicMock()
        auth_cm.__enter__.return_value = auth_client
        auth_cm.__exit__.return_value = False

        with patch("app.services.email_service.smtplib.SMTP", return_value=auth_cm):
            with self.assertRaises(EmailAuthenticationError) as ctx_auth:
                service.send_email_to_recipients(
                    recipients=["it@example.com"],
                    subject="Alert",
                    text_body="Body",
                )
            self.assertNotIn(secret, ctx_auth.exception.message)


if __name__ == "__main__":
    unittest.main()
