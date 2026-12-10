# API Documentation

All endpoints are served by the FastAPI application (`backend/app/main.py`). When running locally, interactive OpenAPI documentation is available at:

- **Swagger UI:** `http://127.0.0.1:8000/docs`
- **ReDoc:** `http://127.0.0.1:8000/redoc`

## Error Format

Unhandled validation or HTTP errors use structured JSON (`http_exception_handler` / `validation_exception_handler` in `backend/app/main.py`):

```json
{
  "error": {
    "code": 422,
    "message": "Request validation failed",
    "details": []
  }
}
```

---

## 1. Health Check

### `GET /health`
Returns backend health status.

**Response (`200 OK`):**
```json
{
  "status": "healthy",
  "application": "IntelliDesk AI"
}
```

---

## 2. Multi-Agent Orchestrator

### `POST /api/assistant`
Primary LangGraph orchestration endpoint handling IT queries, follow-up feedback submissions, and human escalation requests.

**Request Body (`AssistantRequest`):**
| Field | Type | Default | Constraints / Notes |
|---|---|---|---|
| `query` | `string \| null` | `null` | Max 2000 chars. Required unless `feedback` is provided. |
| `conversation_id` | `integer \| null` | `null` | `> 0` |
| `employee_id` | `integer \| null` | `null` | `> 0` |
| `feedback` | `AssistantFeedbackInput \| null` | `null` | `{ resolution_status, rating (1-5), comment? }` |
| `user_requested_human` | `boolean` | `false` | Routes immediately to escalation |
| `failed_attempts` | `integer` | `0` | `0..50` |
| `attempted_steps` | `string[]` | `[]` | Steps already tried |
| `unresolved_symptoms` | `string \| null` | `null` | Max 2000 chars |
| `create_ticket` | `boolean` | `true` | Persist `EscalationTicket` when recommended |
| `top_k` | `integer` | `5` | `1..20` |
| `relevance_threshold` | `number` | `0.45` | `0.0..1.0` |
| `classification_intent` | `string \| null` | `null` | Optional context preserved across follow-ups |
| `service_request_category` | `string \| null` | `null` | Optional context preserved across follow-ups |
| `approval_requirements` | `string[]` | `[]` | Optional context preserved across follow-ups |

**Example Request:**
```json
{
  "query": "My laptop is not connecting to Wi-Fi",
  "create_ticket": true
}
```

**Response (`200 OK` — `AssistantResponse`):**
Returns `active_agent`, `answer`, `conversation_id`, `employee_id`, `persisted_message_ids`, `citations`, `escalation_recommended`, `needs_feedback`, and optional structured sub-payloads: `classification`, `retrieval`, `troubleshooting`, `service_request`, `feedback`, and `escalation`.

---

## 3. Individual Agent Endpoints

### `POST /api/classify`
Runs `ClassificationAgent` directly (`ClassificationRequest` -> `ClassificationResponse`).

**Request:** `{"query": "My VPN keeps disconnecting"}`
**Response (`200 OK`):**
```json
{
  "intent": "technical_issue",
  "category": "network",
  "priority": "medium",
  "next_agent": "troubleshooting_agent",
  "reason": "The employee is experiencing a recurring VPN connection failure."
}
```

### `POST /api/retrieve`
Runs `RetrievalAgent` directly (`RetrievalRequest` -> `RetrievalResponse`).
Accepts `query`, optional `classification`, `top_k` (`1..20`, default `5`), and `relevance_threshold` (`0.0..1.0`, default `0.45`).

### `POST /api/troubleshoot`
Runs `RetrievalAgent` (`generate_answer=False`) followed by `TroubleshootingAgent` (`TroubleshootRequest` -> `TroubleshootResponse`).
Returns `summary`, `steps`, `safety_warnings`, `verification`, `sufficient_knowledge_found`, `escalation_recommended`, `escalation_guidance`, `citations`, and `sources`.

### `POST /api/service-request`
Runs `RetrievalAgent` (`generate_answer=False`) followed by `ServiceRequestAgent` (`ServiceRequestPayload` -> `ServiceRequestResponse`).
Returns `request_category`, `summary`, `required_information`, `approval_requirements`, `next_steps`, `sufficient_knowledge_found`, `escalation_recommended`, `escalation_guidance`, `citations`, and `sources`.

### `POST /api/feedback`
Validates and stores employee feedback (`FeedbackRequest` -> `FeedbackResponse`, **`201 Created`**).

**Request:**
```json
{
  "conversation_id": 1,
  "employee_id": 1,
  "resolution_status": "partially_resolved",
  "rating": 2,
  "comment": "Steps worked temporarily but issue returned."
}
```

### `POST /api/escalate`
Evaluates deterministic escalation policies and optionally creates an `EscalationTicket` (`EscalationRequest` -> `EscalationResponse`).
Returns **`201 Created`** if a ticket is persisted (`ticket_status == "created"`), or **`200 OK`** if `recommended_only` or `not_required`. Triggers post-commit IT notification (`notify_it_team_for_ticket`) when applicable.

---

## 4. Approvals & Ticket Status Endpoints

### `GET /api/approvals/managers`
Returns deduplicated manager emails configured in `MANAGER_EMAILS` (or `MANAGER_EMAIL` fallback).

**Response (`200 OK`):**
```json
{
  "managers": ["manager1@example.com", "manager2@example.com"]
}
```

### `POST /api/tickets/{ticket_reference}/request-approval`
Creates (or retries) a pending `TicketApproval` record for a single selected manager from the `MANAGER_EMAILS` allowlist and sends an email containing HMAC-SHA256 signed review/approve/reject links.

**Request Body (`ApprovalRequestPayload`):**
```json
{
  "manager_email": "manager1@example.com"
}
```

**Response (`200 OK` — `ApprovalRequestResponse`):**
Returns `ticket_reference`, `ticket_status` (`"pending_approval"`), sanitized `approval` summary (never exposes `approval_token`), and `message`. Returns `409 Conflict` if already sent or already decided.

### `GET /api/approvals/{token}`
Renders an HTML confirmation page (`HTMLResponse`) showing the ticket details and **Approve Ticket** / **Reject Ticket** buttons. Does **not** mutate ticket state on `GET`. Validates optional `m` and `sig` HMAC query parameters and rejects unsigned override parameters (`manager`, `manager_email`, `decided_by_email`) with `403`.

### `POST /api/approvals/{token}/decision`
Accepts either HTML form submission (`application/x-www-form-urlencoded`) or JSON (`ApprovalDecisionPayload`: `decision` in `["approved", "rejected"]`, optional `manager_comment`).
- Enforces single-use atomic database update (`WHERE decision = 'pending'`), returning `409` on duplicate submissions.
- Verifies HMAC signature (`m`, `sig`) when present.
- If `decision == "approved"`, triggers `notify_it_team_for_approved_service_request` to notify `IT_TEAM_EMAILS`.

### `GET /api/tickets/{ticket_reference}`
Returns `TicketStatusResponse` including `ticket_reference`, `status`, `priority`, `escalation_reason`, `structured_summary`, `created_at`, sanitized `latest_approval` (without `approval_token`), and `available_managers`.

---

## 5. LLM Connectivity Test

### `POST /api/test-llm`
Temporary diagnostic route (`LLMTestRequest`: `{"prompt": "..."}` -> `LLMTestResponse`: `{"model": "...", "response": "..."}`) verifying `GroqService` connectivity.
