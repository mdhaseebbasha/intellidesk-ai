# Security Policy

## Reporting a Vulnerability

If you discover a security vulnerability in **IntelliDesk AI**, please report it responsibly instead of opening a public GitHub issue with exploit details.

- **Contact:** Reach out to the project maintainer via GitHub (`@mdhaseebbasha`) or private repository security advisory (GitHub Security Advisories, if enabled).
- **Include:** A clear description of the issue, affected files/endpoints, reproduction steps, and potential impact.

## Security Architecture & Current Controls

IntelliDesk AI implements several safeguards in the current codebase:

- **Secrets Isolation:** API keys (`GROQ_API_KEY`), SMTP credentials (`SMTP_PASSWORD`), and signing keys (`APPROVAL_SIGNING_SECRET`) are loaded from `backend/.env` or environment variables and excluded via `.gitignore`.
- **Prompt Injection Boundary:** LLM prompts wrap untrusted employee queries in `<employee_query>` / `<employee_request>` tags with explicit system instructions to treat them strictly as data, and server-side enums (`INTENT_TO_NEXT_AGENT`) enforce agent routing.
- **Manager Approval Link Security:**
  - Approval tokens are generated using `secrets.token_urlsafe(32)`.
  - Personalized manager links are signed with HMAC-SHA256 (`APPROVAL_SIGNING_SECRET`) and verified in constant time (`hmac.compare_digest`).
  - Clicking an email link (`GET /api/approvals/{token}`) renders a confirmation form without mutating ticket state, protecting against automated email security scanners.
  - Decisions (`POST /api/approvals/{token}/decision`) use atomic single-use database updates (`WHERE decision = 'pending'`) and reject unsigned identity overrides.
  - Public ticket endpoints (`GET /api/tickets/{ticket_reference}`) strip `approval_token` via `TicketApprovalSummary`.
- **HTML Escaping & Email Header Protection:** Dynamic values in email bodies and approval HTML pages are escaped with `html.escape(..., quote=True)`, and `EmailService` rejects `\r`/`\n` in headers.

## Known Security Limitations (Current Scope)

- **No Employee Authentication / RBAC:** Chat (`POST /api/assistant`), ticket lookup (`GET /api/tickets/{ticket_reference}`), and approval dispatch (`POST /api/tickets/{ticket_reference}/request-approval`) endpoints do not yet enforce user login, JWT, or SSO sessions.
- **Fallback HMAC Key:** If `APPROVAL_SIGNING_SECRET`, `SMTP_PASSWORD`, and `GROQ_API_KEY` are all unset, an ephemeral in-memory key is generated at runtime (links will invalidate on restart). Always set a dedicated `APPROVAL_SIGNING_SECRET` in production.
- **Demo Tunnel Exposure:** When exposing a local backend via a Cloudflare Quick Tunnel, anyone with the temporary URL can reach unauthenticated API endpoints; restrict `CORS_ALLOW_ORIGINS` and avoid exposing sensitive production data over temporary tunnels.
