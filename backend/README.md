# IntelliDesk AI – Backend (`backend/`)

FastAPI + LangGraph + ChromaDB + SQLite backend powering the **IntelliDesk AI** multi-agent IT Help Desk Assistant.

## 1. Backend Architecture

```text
backend/
├── app/
│   ├── main.py                  # FastAPI app, lifespan (DB init + optional ingest), CORS, error handlers
│   ├── agents/                  # 6 specialized AI agents + shared utilities
│   │   ├── classification_agent.py
│   │   ├── retrieval_agent.py
│   │   ├── troubleshooting_agent.py
│   │   ├── service_request_agent.py
│   │   ├── feedback_agent.py
│   │   ├── escalation_agent.py
│   │   └── utils.py
│   ├── orchestration/
│   │   ├── helpdesk_graph.py    # LangGraph 8-node StateGraph orchestrator
│   │   └── state.py             # HelpDeskState TypedDict
│   ├── routes/                  # FastAPI APIRouter modules mounted under /api
│   ├── schemas/                 # Pydantic v2 request/response models
│   ├── services/                # Groq, BGE-M3 embeddings, ChromaDB, PDF ingestion, SMTP email, notifications
│   └── database/                # SQLAlchemy engine, session dependency, additive migrations, ORM models
├── data/
│   ├── knowledge_base/          # 12 tracked IT support & policy PDFs
│   ├── chroma_db/               # Persistent local ChromaDB vector store (gitignored)
│   ├── models/                  # Cached Hugging Face / BGE-M3 model weights (gitignored)
│   └── intellidesk.db           # Local SQLite database (gitignored)
├── tests/                       # Python unittest suite (mocked SMTP/LLM, isolated temp DBs)
├── ingest_pdfs.py               # CLI script to extract, chunk, embed, and store KB PDFs
├── requirements.txt             # Python dependencies
└── .env.example                 # Safe environment variable template
```

## 2. Python Environment Setup

- **Python Version:** Python 3.11+ (verified on Python `3.11.9`).

**Windows (PowerShell):**
```powershell
cd backend
python -m venv venv
.\venv\Scripts\Activate.ps1
```

**macOS / Linux:**
```bash
cd backend
python3 -m venv venv
source venv/bin/activate
```

## 3. Dependency Installation

Dependencies are declared in `backend/requirements.txt`:
`fastapi`, `uvicorn`, `sqlalchemy`, `groq`, `python-dotenv`, `chromadb`, `sentence-transformers`, `pymupdf`, `langgraph`.

```powershell
python -m pip install --upgrade pip
pip install -r requirements.txt
```

## 4. Environment Variables

Copy `backend/.env.example` to `backend/.env`:

```powershell
Copy-Item .env.example .env
```

Key settings in `backend/.env`:
- `APP_NAME`, `APP_ENV`: Application metadata.
- `GROQ_API_KEY`, `GROQ_MODEL`: Groq inference credentials and model ID (defaults to `qwen/qwen3.8-27b`).
- `DATABASE_URL`: Optional SQLAlchemy database URL (defaults to `sqlite:///backend/data/intellidesk.db`).
- `CHROMA_DB_DIR`, `CHROMA_COLLECTION_NAME`: ChromaDB directory (`backend/data/chroma_db`) and collection (`intellidesk_knowledge`).
- `EMBEDDING_MODEL`, `EMBEDDING_CACHE_DIR`, `EMBEDDING_DEVICE`, `EMBEDDING_LOCAL_FILES_ONLY`, `AUTO_INGEST_ON_EMPTY`: Local `BAAI/bge-m3` embedding and startup ingestion controls.
- `APP_BASE_URL`: Public backend URL embedded into manager approval links (e.g., `http://127.0.0.1:8000` locally or your active Cloudflare Quick Tunnel URL).
- `APPROVAL_SIGNING_SECRET`: Secret key for HMAC-SHA256 signing of personalized manager approval URLs.
- `CORS_ALLOW_ORIGINS`: Optional comma-separated origins (in addition to `https://intellidesk-ai-tau.vercel.app`).
- `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_FROM_EMAIL`, `SMTP_USE_TLS`: SMTP settings for email notifications.
- `MANAGER_EMAILS`, `IT_TEAM_EMAILS`: Comma-separated manager allowlist and IT alert recipient list.

## 5. Database Configuration & Knowledge-Base Ingestion

- **SQLite / SQLAlchemy:** `init_db()` in `backend/app/database/connection.py` creates tables automatically on FastAPI startup (`employees`, `conversations`, `messages`, `feedback`, `escalation_tickets`, `ticket_approvals`, `ticket_notifications`) with SQLite `PRAGMA foreign_keys=ON` and additive migration support (`decided_by_email`).
- **Knowledge Base Ingestion:** Run once before querying RAG endpoints (unless `AUTO_INGEST_ON_EMPTY=true`):
  ```powershell
  python ingest_pdfs.py
  ```
  Optional flags: `--dir`, `--chunk-size`, `--chunk-overlap`, `--force`, `--local-only`.

## 6. Starting the Backend

From `backend/`:

```powershell
.\venv\Scripts\uvicorn.exe app.main:app --reload --host 127.0.0.1 --port 8000
```

## 7. API Documentation URLs

Once running at `http://127.0.0.1:8000`:
- **Swagger UI:** `http://127.0.0.1:8000/docs`
- **ReDoc:** `http://127.0.0.1:8000/redoc`
- **Health Check:** `http://127.0.0.1:8000/health`

## 8. Troubleshooting Common Setup Problems

| Issue | Likely Cause | Resolution |
|---|---|---|
| `GROQ_API_KEY is missing` (`503`) | `backend/.env` missing or `GROQ_API_KEY` blank | Copy `.env.example` to `.env` and set a valid `GROQ_API_KEY`. |
| `Unable to load local embedding model 'BAAI/bge-m3'` (`503`) | Model not downloaded yet and `EMBEDDING_LOCAL_FILES_ONLY=true` or offline network | Run `python ingest_pdfs.py` once with internet access, then optionally set `EMBEDDING_LOCAL_FILES_ONLY=true`. |
| Retrieval returns `sufficient_knowledge_found: false` for all queries | ChromaDB collection `intellidesk_knowledge` is empty | Run `python ingest_pdfs.py` from `backend/` to ingest all 12 PDFs. |
| Email notifications fail (`502` / `503`) | Missing SMTP settings or invalid Gmail/SMTP App Password | Verify `SMTP_HOST`, `SMTP_PORT=587`, `SMTP_USE_TLS=true`, `SMTP_USERNAME`, `SMTP_PASSWORD`, and `SMTP_FROM_EMAIL`. |
| Manager approval link opens `Invalid Approval Signature` (`403`) | `APPROVAL_SIGNING_SECRET` rotated or not set across backend restarts | Set a persistent `APPROVAL_SIGNING_SECRET` in `backend/.env`. |
| PowerShell blocks `Activate.ps1` | Windows ExecutionPolicy restriction | Run `.\venv\Scripts\python.exe` / `.\venv\Scripts\uvicorn.exe` directly or run `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`. |
