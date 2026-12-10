# System Architecture

This document describes the verified software architecture of **IntelliDesk AI** based on the source code in `backend/` and `frontend/`.

## High-Level Component Overview

```mermaid
flowchart LR
    subgraph Client["Frontend (React 19 + Vite 6)"]
        Portal["CompanyPortal.jsx<br/>(Meridian Workspace)"]
        Launcher["FloatingLauncher.jsx"]
        Modal["LiquidGlassModal.jsx"]
        ChatUI["Sidebar / WelcomeScreen /<br/>MessageList / FeedbackForm / ChatInput"]
        Service["chatService.js"]
        Portal --> Launcher --> Modal --> ChatUI --> Service
    end

    subgraph Backend["Backend (FastAPI + Python 3.11)"]
        Main["app/main.py<br/>CORS, Lifespan, Error Handlers"]
        Routes["app/routes/*<br/>(assistant, approvals, classify,<br/>retrieve, troubleshoot, service_request,<br/>feedback, escalate, test-llm)"]
        Graph["HelpDeskOrchestrator<br/>(LangGraph StateGraph)"]
        Agents["6 Domain Agents<br/>(app/agents/*)"]
        Services["Core Services<br/>(Groq, BGE-M3, Chroma, Email, Notifications)"]
        DB["SQLAlchemy ORM + SQLite<br/>(app/database/*)"]

        Main --> Routes
        Routes --> Graph --> Agents --> Services
        Routes --> Services
        Graph --> DB
        Agents --> DB
    end

    Service -->|"HTTP/JSON (/api/*)"| Main
```

## 1. Frontend Architecture (`frontend/`)

- **Framework:** React `^19.0.0` bundled with Vite `^6.2.0` (`frontend/package.json`).
- **Entrypoint:** `frontend/index.html` mounts `src/main.jsx`, which renders `src/App.jsx`.
- **UI Components (`frontend/src/components/`):**
  - `CompanyPortal.jsx`: *Meridian Workspace* employee intranet shell with navigation (`Home`, `Services`, `Resources`), search filtering over service cards, and a static preview user profile (`Sarah Jenkins`).
  - `FloatingLauncher.jsx`: Bottom-right glass launcher button that opens the assistant modal.
  - `LiquidGlassModal.jsx`: Accessible dialog (`role="dialog"`, `aria-modal="true"`) with Escape-key closing, reduced-motion awareness, and focus restoration.
  - `Sidebar.jsx`: Slide-out drawer with **New Chat**, static preview conversations (`RECENT_CONVERSATIONS`), and support contact card (`EMPLOYEE_SUPPORT_INFO`).
  - `WelcomeScreen.jsx`: Suggested IT prompts (`SUGGESTED_QUERIES`).
  - `MessageList.jsx`: Renders user/assistant/error/notice bubbles, structured troubleshooting steps, safety warnings, verification checks, service request details, inline `FeedbackForm`, human escalation actions, and `EscalationCard` (manager dropdown, approval dispatch, live ticket status refresh, and IT notification state).
  - `ChatInput.jsx`: Multi-line composer with Enter-to-send and Shift+Enter newline support.
- **API Client (`frontend/src/services/chatService.js`):**
  - Reads `API_BASE_URL` from `frontend/src/config/env.js` (`VITE_API_BASE_URL`, defaulting to `""` for relative `/api/*` paths via the Vite dev proxy).
  - Uses `AbortController` timeouts (`35s` default, `90s` for `/api/assistant`).
  - Sanitizes responses and strips any accidental `approval_token` fields before rendering.

## 2. Backend Architecture (`backend/`)

### 2.1 Application Entrypoint (`backend/app/main.py`)
- Loads `backend/.env` via `load_environment()` (`override=False`).
- Lifespan hook initializes SQLite tables and additive migrations via `init_db()` and optionally starts a daemon thread (`_ingest_knowledge_base_if_empty`) when `AUTO_INGEST_ON_EMPTY=true`.
- Configures `CORSMiddleware` with `DEFAULT_CORS_ORIGINS` (`https://intellidesk-ai-tau.vercel.app`) plus `CORS_ALLOW_ORIGINS`.
- Registers 9 API routers under `/api` and a `GET /health` endpoint.
- Optionally serves `frontend/dist` static assets and SPA fallback when built locally (used in single-container Docker deployments).
- Provides structured JSON error responses for HTTP exceptions, Pydantic validation errors (`422`), and unhandled exceptions (`500`).

### 2.2 Multi-Agent Layer (`backend/app/agents/`)
1. `ClassificationAgent` (`classification_agent.py`): Structured JSON intent/category/priority classification using `GroqService`. Enforces server-side `INTENT_TO_NEXT_AGENT` mapping.
2. `RetrievalAgent` (`retrieval_agent.py`): Generates normalized `BAAI/bge-m3` embeddings, runs ChromaDB cosine similarity queries (`top_k * 3` candidate expansion + category-filtered lookups), reranks candidates (`_rerank_score`), and optionally generates grounded answers via `GroqService`.
3. `TroubleshootingAgent` (`troubleshooting_agent.py`): Synthesizes numbered steps, safety warnings, verification instructions, and escalation guidance strictly from retrieved excerpts.
4. `ServiceRequestAgent` (`service_request_agent.py`): Extracts request category, required employee inputs, approval requirements, and ordered next steps from retrieved KB procedures.
5. `FeedbackAgent` (`feedback_agent.py`): Validates conversation/employee links, evaluates `evaluate_escalation_need(resolution_status, rating)`, and stores `Feedback` records.
6. `EscalationAgent` (`escalation_agent.py`): Evaluates deterministic rules (`_evaluate_escalation_policy`) mapped to `KB-ESCALATION-001` through `KB-ESCALATION-008`, retrieves policy citations from `11_escalation_policies.pdf`, computes missing handoff info, generates an IT handoff summary via Groq (with deterministic fallback), and persists `EscalationTicket` records.

### 2.3 Shared Utilities (`backend/app/agents/utils.py`)
- `is_out_of_scope_non_it_query` and `build_out_of_scope_response` (greetings and non-IT topic filtering with IT-domain fail-safe hints).
- `is_ambiguous_software_account_query` and `is_incomplete_software_install_query` clarification guards.
- `extract_requested_software_name` for general software product name extraction.

### 2.4 RAG & Knowledge Base (`backend/app/services/`, `backend/ingest_pdfs.py`)
- **Source Documents (`backend/data/knowledge_base/`):** 12 PDFs covering company IT policies, network/hardware/software/Windows/Linux/printer troubleshooting, account & access management, cybersecurity policies, service request procedures, escalation policies, and simulated historical support tickets.
- **Ingestion (`pdf_ingestion_service.py`):** Uses PyMuPDF (`pymupdf`) to extract page text, strips repeating headers, groups `KB-*`/`HIST-*` semantic blocks, chunks text (`DEFAULT_CHUNK_SIZE = 800`, `DEFAULT_CHUNK_OVERLAP = 120`), computes SHA-256 file hashes for idempotent updates, and upserts vectors into ChromaDB.
- **Embeddings (`embedding_service.py`):** Thread-safe lazy singleton loading `BAAI/bge-m3` via `sentence-transformers` with L2 normalization.
- **Vector Store (`chroma_service.py`):** Thread-safe persistent ChromaDB client (`backend/data/chroma_db`, collection `intellidesk_knowledge`, cosine space).

### 2.5 Database Schema (`backend/app/database/models.py`)

```mermaid
erDiagram
    EMPLOYEES ||--o{ CONVERSATIONS : has
    CONVERSATIONS ||--o{ MESSAGES : contains
    CONVERSATIONS ||--o{ FEEDBACK : receives
    EMPLOYEES ||--o{ FEEDBACK : submits
    CONVERSATIONS ||--o{ ESCALATION_TICKETS : escalates
    EMPLOYEES ||--o{ ESCALATION_TICKETS : owns
    FEEDBACK ||--o{ ESCALATION_TICKETS : triggers
    ESCALATION_TICKETS ||--o{ TICKET_APPROVALS : requires
    ESCALATION_TICKETS ||--o{ TICKET_NOTIFICATIONS : dispatches

    EMPLOYEES {
        int id PK
        string employee_code UK
        string full_name
        string email UK
        string department
        string job_title
        bool is_active
    }
    CONVERSATIONS {
        int id PK
        int employee_id FK
        string title
        string status
    }
    MESSAGES {
        int id PK
        int conversation_id FK
        string sender_type
        text content
    }
    FEEDBACK {
        int id PK
        int conversation_id FK
        int employee_id FK
        string resolution_status
        int rating
        text comment
        bool escalation_needed
        string escalation_reason
    }
    ESCALATION_TICKETS {
        int id PK
        string ticket_reference UK
        int conversation_id FK
        int employee_id FK
        int feedback_id FK
        string source_agent
        text original_issue
        string priority
        string policy_reference
        string status
    }
    TICKET_APPROVALS {
        int id PK
        int ticket_id FK
        string manager_email
        string decided_by_email
        string approval_token UK
        string decision
        string email_status
    }
    TICKET_NOTIFICATIONS {
        int id PK
        int ticket_id FK
        string notification_type
        text recipients
        string email_status
    }
```

### 2.6 Email & Notification Services (`email_service.py`, `notification_service.py`)
- `EmailService`: Reusable SMTP client with STARTTLS, recipient list parsing, and header newline-injection checks.
- `notification_service.py`:
  - `notify_it_team_for_ticket`: Idempotently sends IT/security alerts (`TicketNotification`, `notification_type = "it_escalation"`) for P1/P2 critical incidents, P3 technical issues, and already-approved software requests.
  - `dispatch_manager_approval_for_ticket`: Generates single-use `TicketApproval` records and emails personalized HMAC-SHA256 signed links to configured `MANAGER_EMAILS`.
  - `notify_it_team_for_approved_service_request`: Idempotently notifies `IT_TEAM_EMAILS` (`notification_type = "it_fulfillment"`) once a manager records an `approved` decision.
