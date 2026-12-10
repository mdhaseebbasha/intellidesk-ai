# IntelliDesk AI – Test Suite Guide

This repository contains automated unit and integration tests for both the **FastAPI backend** (`backend/tests/`) and the **React frontend** (`frontend/tests/`). All tests are safe to run offline/locally—they use isolated temporary SQLite databases, mocked `smtplib` / LLM calls, and mocked `fetch` responses so **no real emails are sent and no live approval workflows are triggered**.

---

## 1. Existing Test Suites

### Backend Tests (`backend/tests/` — Python `unittest`)

| Test File | Scope |
|---|---|
| [`test_ticket_approval_model.py`](../backend/tests/test_ticket_approval_model.py) | `TicketApproval` ORM schema, unique token generation, foreign keys, cascade delete, and DB check constraints. |
| [`test_email_service.py`](../backend/tests/test_email_service.py) | `EmailService` configuration validation, STARTTLS SMTP mocking, header-injection guards, and recipient parsing. |
| [`test_approval_workflow.py`](../backend/tests/test_approval_workflow.py) | Approval request dispatch, HMAC-signed link verification, HTML confirmation form, single-use atomic decisions, rollback handling, and IT fulfillment email notifications. |
| [`test_it_escalation_notifications.py`](../backend/tests/test_it_escalation_notifications.py) | `TicketNotification` idempotency, P1/P2/P3 IT alert routing, HTML escaping, and SMTP failure resilience. |
| [`test_out_of_scope_guard.py`](../backend/tests/test_out_of_scope_guard.py) | Non-IT/greeting out-of-scope detection (`is_out_of_scope_non_it_query`) while preserving in-scope IT escalation (`KB-ESCALATION-006`). |
| [`test_service_request_manager_approval.py`](../backend/tests/test_service_request_manager_approval.py) | Software installation/license manager approval rules, already-approved direct-IT routing, clarification prompts, and end-to-end LangGraph orchestration tests with mocked services. |

### Frontend Tests (`frontend/tests/` — Node.js `node --test` + Vite SSR)

| Test File | Scope |
|---|---|
| [`approvalWorkflow.test.mjs`](../frontend/tests/approvalWorkflow.test.mjs) | `chatService` API payloads/token stripping, `deriveTicketWorkflow`, and `EscalationCard` SSR rendering across open, pending approval, approved, rejected, technical escalation, and error states. |
| [`portalShell.test.mjs`](../frontend/tests/portalShell.test.mjs) | `CompanyPortal`, `FloatingLauncher`, `LiquidGlassModal`, `App` initial render, and reduced-motion/scroll CSS invariants. |

---

## 2. Running the Tests

### Backend (49 tests)

Run from the repository root (`D:\intellidesk-ai`) using the project virtual environment:

```powershell
backend\venv\Scripts\python.exe -m unittest discover -s backend/tests -p "test_*.py" -v
```

### Frontend (16 tests)

Run from the repository root (`D:\intellidesk-ai`):

```bash
node --test frontend/tests/approvalWorkflow.test.mjs frontend/tests/portalShell.test.mjs
```

---

## 3. Verified Baseline Results

When executed on this repository state without modifying application code:
- **Backend:** 49 tests passed (`OK`).
- **Frontend:** 16 tests passed (`16 pass, 0 fail`).

---

## 4. Guidelines for Adding New Tests

- Use isolated temporary SQLite databases (`tempfile.NamedTemporaryFile`) for backend database tests; never run tests against `backend/data/intellidesk.db`.
- Mock `smtplib.SMTP`, `GroqService`, and `fetch` so tests never send real emails or depend on external Groq API quotas.
- Avoid embedding real email addresses, API keys, or secrets in test fixtures—use `@example.com` or `@example.test` domains.
