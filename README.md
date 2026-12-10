# IntelliDesk AI – Multi-Agent Generative AI IT Helpdesk

[![Python 3.11](https://img.shields.io/badge/Python-3.11-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.165-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![LangGraph](https://img.shields.io/badge/LangGraph-1.2-1C3C3C)](https://langchain-ai.github.io/langgraph/)
[![React 19](https://img.shields.io/badge/React-19-61DAFB?logo=react&logoColor=black)](https://react.dev/)
[![Vite 6](https://img.shields.io/badge/Vite-6-646CFF?logo=vite&logoColor=white)](https://vite.dev/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

**IntelliDesk AI** is an end-to-end, multi-agent Generative AI IT Helpdesk platform built with **FastAPI**, **LangGraph**, **ChromaDB**, **BGE-M3** local embeddings, **Groq LLM inference**, **SQLite / SQLAlchemy**, and a **React + Vite** enterprise intranet portal (*Meridian Workspace*). It automates IT query triage, grounded Retrieval-Augmented Generation (RAG), step-by-step troubleshooting, service request guidance, post-interaction feedback collection, policy-driven ticket escalation, and HMAC-signed manager email approval workflows.

---

## Table of Contents

1. [Project Purpose & Problem Statement](#1-project-purpose--problem-statement)
2. [Main Features](#2-main-features)
3. [Six Specialized AI Agents](#3-six-specialized-ai-agents)
4. [System Architecture](#4-system-architecture)
5. [Technology Stack](#5-technology-stack)
6. [System Workflow](#6-system-workflow)
7. [Screenshots](#7-screenshots)
8. [Installation Instructions](#8-installation-instructions)
9. [Environment Variable Setup](#9-environment-variable-setup)
10. [Starting Backend & Frontend](#10-starting-backend--frontend)
11. [API Documentation](#11-api-documentation)
12. [Testing Instructions](#12-testing-instructions)
13. [Deployment Information](#13-deployment-information)
14. [Security Considerations](#14-security-considerations)
15. [Known Limitations](#15-known-limitations)
16. [Future Enhancements](#16-future-enhancements)
17. [Contribution Guidelines](#17-contribution-guidelines)
18. [License](#18-license)
19. [Author](#19-author)

---

## 1. Project Purpose & Problem Statement

Enterprise IT Service Desks handle a high volume of repetitive L1 tickets—Wi-Fi dropouts, VPN failures, software installation requests, hardware provisioning, and password/MFA lockouts—alongside critical security or safety incidents that require immediate human intervention.

Traditional rule-based chatbots often fail because they:
- Hallucinate unsupported internal procedures or software policies.
- Trap employees experiencing urgent security incidents (e.g., phishing, ransomware, lost laptops) or hardware hazards (e.g., swollen batteries, smoke) in multi-turn retry loops.
- Lack deterministic escalation criteria, structured technician handoff packages, and auditable manager approval flows for software/hardware requests.

**IntelliDesk AI** addresses these gaps by combining **LangGraph stateful orchestration** with **grounded RAG over 12 IT policy and troubleshooting PDFs**, **deterministic P1–P4 escalation rules**, and **SMTP-backed IT alert & manager approval workflows**.

---

## 2. Main Features

- **Multi-Agent LangGraph Orchestration (`POST /api/assistant`):** Coordinates six specialized agents across an 8-node `StateGraph` (`resolve_context`, `classify`, `retrieve`, `troubleshoot`, `service_request`, `feedback`, `escalate`, `persist_turn`).
- **Grounded RAG Knowledge Base:** Ingests 12 curated IT policy, troubleshooting, escalation, and historical ticket PDFs (`backend/data/knowledge_base/`) using **PyMuPDF**, **BAAI/bge-m3** (`sentence-transformers`) local embeddings, and **ChromaDB** cosine similarity search with hybrid lexical + category reranking.
- **Immediate Critical Incident Fast-Path:** Detects P1 physical safety hazards, security incidents (phishing, malware, lost devices), and critical widespread outages before retrieval/troubleshooting retry loops and escalates immediately.
- **Clarification & Out-of-Scope Guards:** Prompts employees for missing software names/device details before creating premature tickets, disambiguates "account setup vs. software install" requests, and declines non-IT queries without creating support tickets.
- **Deterministic P1–P4 Escalation & Ticket Persistence:** Evaluates documented rules from `11_escalation_policies.pdf` and persists structured `EscalationTicket` records (`ESC-000001`, etc.) in SQLite.
- **Manager Email Approval Workflow:** Dispatches HTML/plain-text approval emails to a selected manager from `MANAGER_EMAILS` with `secrets.token_urlsafe(32)` tokens and HMAC-SHA256 signed identity links, presenting a confirmation form (`GET /api/approvals/{token}`) before recording single-use atomic decisions (`POST /api/approvals/{token}/decision`) and notifying IT upon approval.
- **Idempotent IT & Security Email Notifications:** Sends urgency-formatted SMTP alerts to `IT_TEAM_EMAILS` for critical P1/P2 incidents, unresolved P3 technical issues, already-approved software installations, and manager-approved service requests, tracked via `TicketNotification`.
- **Enterprise Intranet UI (*Meridian Workspace*):** React 19 + Vite SPA featuring an intranet landing shell, floating glass launcher, liquid-glass modal workspace, suggested prompts, interactive feedback ratings, escalation buttons, manager selector dropdowns, and live ticket status refresh.

---

## 3. Six Specialized AI Agents

| # | Agent | Source Module | Primary Responsibility |
|---|---|---|---|
| 1 | **Classification Agent** | [`classification_agent.py`](backend/app/agents/classification_agent.py) | Categorizes queries via Groq LLM (`temperature=0.0`) into `intent` (`technical_issue`, `service_request`, `other`), `category` (`network`, `hardware`, `software`, `account_access`, `other`), `priority` (`low`, `medium`, `high`), `next_agent`, and `reason`. |
| 2 | **Retrieval Agent** | [`retrieval_agent.py`](backend/app/agents/retrieval_agent.py) | Embeds queries locally with `BAAI/bge-m3`, queries ChromaDB (`intellidesk_knowledge`), performs category-aware lookup and hybrid lexical/category reranking, enforces relevance thresholds (`0.45` default), and optionally synthesizes grounded answers with citations. |
| 3 | **Troubleshooting Agent** | [`troubleshooting_agent.py`](backend/app/agents/troubleshooting_agent.py) | Converts retrieved knowledge-base chunks into plain-language numbered steps, safety warnings, verification checks, and escalation guidance without inventing undocumented procedures. |
| 4 | **Service Request Agent** | [`service_request_agent.py`](backend/app/agents/service_request_agent.py) | Extracts service request categories, required employee information, approval requirements, and next steps from company procedures; coordinates software installation/license manager-approval vs. already-approved direct-IT routing. |
| 5 | **Feedback Agent** | [`feedback_agent.py`](backend/app/agents/feedback_agent.py) | Validates conversation/employee links, records `resolved` / `partially_resolved` / `unresolved` feedback with 1–5 ratings in SQLite, and flags `unresolved` or low-rated (`<= 2`) `partially_resolved` cases for escalation. |
| 6 | **Escalation Agent** | [`escalation_agent.py`](backend/app/agents/escalation_agent.py) | Deterministically applies `KB-ESCALATION-001` through `KB-ESCALATION-008` policy rules to assign `P1`–`P4` priorities, gathers policy citations and missing handoff details, summarizes context via Groq (with deterministic fallback), and persists `EscalationTicket` records. |

---

## 4. System Architecture

```mermaid
flowchart TB
    User["Employee / Manager Browser"] -->|"HTTPS / Vite Proxy (/api/*)"| Frontend["React 19 + Vite UI<br/>(Meridian Workspace)<br/>Hosted on Vercel or Local Dev"]
    Frontend -->|"REST JSON"| API["FastAPI Backend<br/>(backend/app/main.py)<br/>Local Machine + Cloudflare Quick Tunnel (Demo)"]

    subgraph Orchestration["LangGraph Multi-Agent Orchestrator"]
        Graph["HelpDeskOrchestrator<br/>(StateGraph: 8 Nodes)"]
        A1["ClassificationAgent"]
        A2["RetrievalAgent"]
        A3["TroubleshootingAgent"]
        A4["ServiceRequestAgent"]
        A5["FeedbackAgent"]
        A6["EscalationAgent"]
        Graph --> A1 & A2 & A3 & A4 & A5 & A6
    end

    API --> Graph

    subgraph Services["Backend Services & Storage"]
        Groq["Groq API<br/>(GroqService)"]
        BGE["Local BGE-M3 Embeddings<br/>(SentenceTransformer)"]
        Chroma["ChromaDB Vector Store<br/>(backend/data/chroma_db)"]
        SQLite["SQLite + SQLAlchemy<br/>(backend/data/intellidesk.db)"]
        SMTP["SMTP Notification &<br/>HMAC Approval Service"]
    end

    A1 & A2 & A3 & A4 & A6 --> Groq
    A2 & A6 --> BGE --> Chroma
    A5 & A6 & Graph --> SQLite
    API --> SMTP
    SMTP -->|"Approval & Alert Emails"| User
```

For a deeper breakdown of database models, RAG chunking, and service boundaries, see [docs/architecture.md](docs/architecture.md).

---

## 5. Technology Stack

| Layer | Technologies Used |
|---|---|
| **Backend API** | Python 3.11, FastAPI, Uvicorn, Pydantic v2, `python-dotenv` |
| **Agent Orchestration** | LangGraph (`StateGraph`) |
| **LLM Inference** | Groq Python SDK (`groq`, default configured model `qwen/qwen3.8-27b`) |
| **RAG & Embeddings** | ChromaDB (`chromadb`, HNSW cosine space), `sentence-transformers` (`BAAI/bge-m3`), PyMuPDF (`pymupdf`) |
| **Database & ORM** | SQLite, SQLAlchemy 2.x |
| **Email & Security** | Python `smtplib` (STARTTLS), `secrets` CSPRNG tokens, `hmac` / `hashlib` (HMAC-SHA256) |
| **Frontend UI** | React 19, Vite 6, `lucide-react`, custom CSS (*Meridian Workspace* & Liquid Glass modal) |
| **Testing** | Python `unittest` + `unittest.mock`, Node.js built-in test runner (`node --test`) + Vite SSR + `react-dom/server` |
| **Hosting (Current)** | Vercel (Frontend SPA) + Local Machine & Cloudflare Quick Tunnel (Backend Demo) |

---

## 6. System Workflow

```mermaid
flowchart TD
    Start([POST /api/assistant]) --> Ctx[resolve_context]
    Ctx -->|error| EndErr([Return Structured Error])
    Ctx -->|feedback submitted| FB[feedback_agent]
    Ctx -->|user_requested_human OR P1 hazard/security/outage| Esc[escalation_agent]
    Ctx -->|standard query| Cls[classification_agent]

    Cls --> Ret[retrieval_agent]
    Ret -->|out_of_scope OR clarification_needed| Persist[persist_turn]
    Ret -->|insufficient knowledge| Esc
    Ret -->|technical_issue| TS[troubleshooting_agent]
    Ret -->|service_request| SR[service_request_agent]
    Ret -->|other + sufficient KB| Persist

    TS -->|escalation_recommended| Esc
    TS -->|resolved / self-service| Persist

    SR -->|escalation_recommended| Esc
    SR -->|no escalation needed| Persist

    FB -->|escalation_needed OR human requested| Esc
    FB -->|resolved| Persist

    Esc --> Persist
    Persist --> Notify{"Post-Commit Email Routing<br/>(routes/assistant.py)"}
    Notify -->|P1/P2/P3 Technical or Already-Approved SW| ITMail["Notify IT_TEAM_EMAILS<br/>(TicketNotification)"]
    Notify -->|Manager Approval Required| MgrUI["UI Enables Manager Selection<br/>(POST /api/tickets/{ref}/request-approval)"]
```

See [docs/system-workflow.md](docs/system-workflow.md) for detailed routing conditions, priority assignment rules (`P1`–`P4`), and manager approval state transitions.

---

## 7. Screenshots

Actual UI screenshots can be placed in [`docs/screenshots/`](docs/screenshots/README.md) and linked here.

| View | Preview Placeholder | Description |
|---|---|---|
| **Company Portal (*Meridian Workspace*)** | `[Screenshot placeholder: docs/screenshots/portal-home.png]` | Enterprise intranet landing page with floating assistant launcher. |
| **IT Help Assistant Chat Modal** | `[Screenshot placeholder: docs/screenshots/assistant-chat.png]` | Liquid-glass chat modal showing grounded troubleshooting steps and citations. |
| **Service Request & Manager Approval** | `[Screenshot placeholder: docs/screenshots/manager-approval.png]` | Ticket card with manager selection dropdown and status tracking. |
| **Manager Confirmation Email Page** | `[Screenshot placeholder: docs/screenshots/approval-confirmation.png]` | Server-rendered HTML confirmation page (`GET /api/approvals/{token}`). |

---

## 8. Installation Instructions

### Prerequisites

- **Python:** 3.11+ (verified with Python `3.11.9`)
- **Node.js & npm:** Node.js 20+ recommended (verified with Node `v24.18.0`, npm `11.16.0`)
- **Groq API Key:** Required for LLM classification, RAG answer synthesis, troubleshooting, service requests, and escalation summaries
- **RAM / Disk:** Local `BAAI/bge-m3` model weights download ~2.2 GB on first run/ingestion; ~4 GB RAM recommended

### Windows (PowerShell) Setup

```powershell
# 1. Clone the repository
git clone https://github.com/mdhaseebbasha/IntelliDesk-AI.git
cd IntelliDesk-AI

# 2. Backend setup
cd backend
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install --upgrade pip
pip install -r requirements.txt

# 3. Configure backend environment variables
Copy-Item .env.example .env
# Edit backend\.env and add GROQ_API_KEY (and optional SMTP / manager / IT emails)

# 4. Ingest the 12 knowledge-base PDFs into ChromaDB (first-time setup)
python ingest_pdfs.py
cd ..

# 5. Frontend setup
cd frontend
npm install
Copy-Item .env.example .env
cd ..
```

### macOS / Linux Setup

```bash
git clone https://github.com/mdhaseebbasha/IntelliDesk-AI.git
cd IntelliDesk-AI

# Backend
cd backend
python3 -m venv venv
source venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
cp .env.example .env
# Edit backend/.env to add GROQ_API_KEY
python ingest_pdfs.py
cd ..

# Frontend
cd frontend
npm install
cp .env.example .env
cd ..
```

For full troubleshooting and ingestion flags, see [docs/installation-guide.md](docs/installation-guide.md).

---

## 9. Environment Variable Setup

Environment templates exist at:
- Root reference: [`.env.example`](.env.example)
- Backend template: [`backend/.env.example`](backend/.env.example)
- Frontend template: [`frontend/.env.example`](frontend/.env.example)

Key variables:

| Variable | Location | Required | Purpose |
|---|---|---|---|
| `GROQ_API_KEY` | `backend/.env` | Yes | Groq API credential for LLM calls |
| `GROQ_MODEL` | `backend/.env` | No | Model ID (defaults to `qwen/qwen3.8-27b`) |
| `DATABASE_URL` | `backend/.env` | No | SQLAlchemy DB URL (defaults to `sqlite:///backend/data/intellidesk.db`) |
| `CHROMA_DB_DIR` | `backend/.env` | No | ChromaDB path (defaults to `backend/data/chroma_db`) |
| `EMBEDDING_CACHE_DIR` | `backend/.env` | No | Hugging Face / BGE-M3 cache path (defaults to `backend/data/models`) |
| `EMBEDDING_LOCAL_FILES_ONLY` | `backend/.env` | No | Set `true` after model weights are cached locally |
| `AUTO_INGEST_ON_EMPTY` | `backend/.env` | No | Set `true` to auto-ingest PDFs at startup if ChromaDB is empty |
| `APP_BASE_URL` | `backend/.env` | For emails | Public backend URL used inside manager approval email links |
| `APPROVAL_SIGNING_SECRET` | `backend/.env` | Recommended | Secret key for HMAC-SHA256 signing of manager approval links |
| `CORS_ALLOW_ORIGINS` | `backend/.env` | Optional | Comma-separated allowed origins (Vercel production URL is built-in default) |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_FROM_EMAIL`, `SMTP_USE_TLS` | `backend/.env` | For emails | SMTP server settings for IT alerts and manager approvals |
| `MANAGER_EMAILS`, `IT_TEAM_EMAILS` | `backend/.env` | For emails | Comma-separated recipient allowlists |
| `VITE_API_BASE_URL` | `frontend/.env` | Prod only | Leave empty in Vite dev (uses proxy); set to backend URL in production builds |

---

## 10. Starting Backend & Frontend

Open two terminals from the repository root (`D:\intellidesk-ai`):

**Terminal 1 — FastAPI Backend (`http://127.0.0.1:8000`):**

```powershell
cd backend
.\venv\Scripts\uvicorn.exe app.main:app --reload --host 127.0.0.1 --port 8000
```

**Terminal 2 — React + Vite Frontend (`http://localhost:5173`):**

```powershell
cd frontend
npm run dev
```

Vite proxies `/api/*` requests to `http://127.0.0.1:8000` automatically when `VITE_API_BASE_URL` is empty.

---

## 11. API Documentation

When the FastAPI backend is running locally:
- **Swagger UI:** `http://127.0.0.1:8000/docs`
- **ReDoc:** `http://127.0.0.1:8000/redoc`

### Endpoint Summary

| Method | Path | Description |
|---|---|---|
| `GET` | `/health` | Health check returning `{"status": "healthy", "application": "IntelliDesk AI"}` |
| `POST` | `/api/assistant` | Primary LangGraph multi-agent orchestration endpoint |
| `POST` | `/api/classify` | Direct Classification Agent endpoint |
| `POST` | `/api/retrieve` | Direct Retrieval Agent (RAG) endpoint |
| `POST` | `/api/troubleshoot` | Retrieval + Troubleshooting Agent endpoint |
| `POST` | `/api/service-request` | Retrieval + Service Request Agent endpoint |
| `POST` | `/api/feedback` | Direct Feedback Agent endpoint |
| `POST` | `/api/escalate` | Direct Escalation Agent endpoint |
| `GET` | `/api/approvals/managers` | List configured `MANAGER_EMAILS` |
| `POST` | `/api/tickets/{ticket_reference}/request-approval` | Send approval request email to a selected manager |
| `GET` | `/api/approvals/{token}` | Render manager approval HTML confirmation page |
| `POST` | `/api/approvals/{token}/decision` | Record single-use manager decision (`approved` / `rejected`) |
| `GET` | `/api/tickets/{ticket_reference}` | Fetch ticket status & sanitized approval summary |
| `POST` | `/api/test-llm` | Temporary Groq LLM connectivity verification endpoint |

Full request/response schemas and examples are documented in [docs/api-documentation.md](docs/api-documentation.md).

---

## 12. Testing Instructions

All existing tests mock external SMTP connections and LLM/network calls and use isolated temporary SQLite databases—no real emails are sent.

**Run Backend Tests (49 tests via `unittest`):**

```powershell
backend\venv\Scripts\python.exe -m unittest discover -s backend/tests -p "test_*.py" -v
```

**Run Frontend Tests (16 tests via `node --test`):**

```bash
node --test frontend/tests/approvalWorkflow.test.mjs frontend/tests/portalShell.test.mjs
```

See [tests/README.md](tests/README.md) for test file coverage details.

---

## 13. Deployment Information

> [!IMPORTANT]
> **Hybrid Deployment:** IntelliDesk AI uses a **hybrid deployment**, not a fully cloud-hosted backend.

- **Frontend (Vercel):** The React + Vite frontend is deployed on **Vercel** (`https://intellidesk-ai-tau.vercel.app` is allowed by default in `backend/app/main.py`).
- **Backend, Database & AI Components (Local Windows Laptop):** The Python + FastAPI backend, SQLite database (`backend/data/intellidesk.db`), ChromaDB vector store (`backend/data/chroma_db`), and local `BAAI/bge-m3` embeddings (`backend/data/models`) run locally on a Windows laptop (with LLM inference routed to Groq).
- **Connectivity (Cloudflare Quick Tunnel):** A **Cloudflare Quick Tunnel** (`cloudflared tunnel --url http://127.0.0.1:8000`) exposes the local FastAPI backend over HTTPS to the Vercel frontend.
- **Operational Requirements:**
  - The Windows laptop must remain **powered on, awake, and connected to the internet** while the live app is in use.
  - Because Cloudflare Quick Tunnel assigns a **new URL on restart**, you must update `VITE_API_BASE_URL` in Vercel and **redeploy the Vercel frontend** whenever the tunnel restarts (and update `APP_BASE_URL` in `backend/.env` for manager approval email links).

See [docs/deployment-guide.md](docs/deployment-guide.md) for step-by-step startup and Vercel update instructions.

---

## 14. Security Considerations

- Never commit `.env` files, `GROQ_API_KEY`, `SMTP_PASSWORD`, or `APPROVAL_SIGNING_SECRET`.
- Set a strong dedicated `APPROVAL_SIGNING_SECRET` so HMAC-SHA256 signed manager approval links remain valid across backend restarts.
- Manager approval links require an explicit `POST` confirmation form submission so email security link-scanners do not accidentally approve or reject tickets on `GET` prefetch.
- See [SECURITY.md](SECURITY.md) for the complete security overview and vulnerability reporting process.

---

## 15. Known Limitations

1. **No User Authentication / RBAC:** Chat, ticket lookup, and approval-trigger endpoints do not yet implement login, SSO, or JWT authorization. The *Meridian Workspace* portal displays static preview user details (`Sarah Jenkins`) and preview sidebar conversations (`RECENT_CONVERSATIONS`).
2. **Hybrid Backend Availability:** Because the backend runs on a local Windows laptop behind a Cloudflare Quick Tunnel rather than always-on cloud hosting, uptime depends on the laptop staying powered on and connected, and tunnel restarts require updating `VITE_API_BASE_URL` and redeploying on Vercel.
3. **Heavy Local Embedding Footprint:** `BAAI/bge-m3` with PyTorch requires ~2.2 GB disk cache and substantial memory (~4 GB RAM recommended).
4. **No Automated CI/CD Pipeline Yet:** GitHub Actions workflows are not yet configured in `.github/workflows/`.
5. **SQLite Concurrency:** SQLite fits single-instance demos well, while multi-worker production scaling would benefit from PostgreSQL.

---

## 16. Future Enhancements

- Permanent cloud backend hosting with managed database and vector storage.
- Enterprise SSO / OAuth2 / JWT authentication and role-based access control (Employee, Manager, IT Technician).
- Persisted conversation history sidebar loading from SQLite `conversations` and `messages` tables.
- Admin dashboard for viewing open escalation tickets, SLA timers, and knowledge-base PDF uploads.
- CI/CD automation with GitHub Actions running `unittest`, `node --test`, and Vite production build checks.

---

## 17. Contribution Guidelines

Contributions are welcome! Please review [CONTRIBUTING.md](CONTRIBUTING.md) and adhere to our [Code of Conduct](CODE_OF_CONDUCT.md).

---

## 18. License

This project is licensed under the **MIT License** — see [LICENSE](LICENSE) for details.

> **Dependency Licensing Note:** While IntelliDesk AI's source code is licensed under MIT, the backend uses `pymupdf` (listed in `backend/requirements.txt`), which is dual-licensed under **GNU AGPL-3.0** or an **Artifex Commercial License**. Review dependency license obligations before distributing or hosting modified builds commercially.

---

## 19. Author

- **Author:** `[Your Full Name]` (GitHub: [`@mdhaseebbasha`](https://github.com/mdhaseebbasha))
- **Role / Affiliation:** `[Your Title / University / Organization]`
- **Email:** `[your.email@example.com]`
- **LinkedIn:** `[https://www.linkedin.com/in/your-profile]`
- **Repository:** [https://github.com/mdhaseebbasha/IntelliDesk-AI](https://github.com/mdhaseebbasha/IntelliDesk-AI)
