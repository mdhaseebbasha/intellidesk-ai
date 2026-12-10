# Installation Guide

This guide covers setting up **IntelliDesk AI** locally on Windows (PowerShell) and Unix-like systems (macOS / Linux).

## System Requirements

- **Python:** 3.11+ (tested on Python `3.11.9`)
- **Node.js & npm:** Node.js 20+ recommended (tested on Node `v24.18.0`, npm `11.16.0`)
- **Memory & Disk:** ~4 GB RAM recommended and ~3 GB free disk space for PyTorch + local `BAAI/bge-m3` model weights (~2.2 GB)
- **Groq API Key:** Obtain an API key from [Groq Console](https://console.groq.com/)

---

## 1. Clone the Repository

```bash
git clone https://github.com/mdhaseebbasha/IntelliDesk-AI.git
cd IntelliDesk-AI
```

---

## 2. Backend Setup

### Windows (PowerShell)

```powershell
cd backend
python -m venv venv
.\venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
Copy-Item .env.example .env
```

### macOS / Linux

```bash
cd backend
python3 -m venv venv
source venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt
cp .env.example .env
```

> **Note on PyTorch:** `backend/requirements.txt` installs `sentence-transformers`, which pulls PyTorch. If you want a smaller CPU-only PyTorch wheel on Linux/Windows without CUDA libraries, install `torch` from the PyTorch CPU index before `pip install -r requirements.txt` (as shown in the root `Dockerfile`).

---

## 3. Configure `backend/.env`

Open `backend/.env` and configure at minimum:

```env
APP_NAME="IntelliDesk AI"
APP_ENV=development
GROQ_API_KEY=your_groq_api_key_here
GROQ_MODEL=qwen/qwen3.8-27b
```

To enable email notifications and manager approval workflows, also configure:
- `APP_BASE_URL` (e.g., `http://127.0.0.1:8000` locally, or your active tunnel/public URL)
- `APPROVAL_SIGNING_SECRET` (a long random string)
- `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_FROM_EMAIL`, `SMTP_USE_TLS`
- `MANAGER_EMAILS` and `IT_TEAM_EMAILS`

---

## 4. Ingest the Knowledge Base PDFs

The repository includes 12 IT support and policy PDFs in `backend/data/knowledge_base/`. Run the ingestion CLI from `backend/` before your first query:

```powershell
# From backend/ with venv activated
python ingest_pdfs.py
```

Useful CLI flags (`backend/ingest_pdfs.py`):
- `--dir <path>`: Custom PDF directory (default: `backend/data/knowledge_base`)
- `--chunk-size 800`: Maximum characters per chunk
- `--chunk-overlap 120`: Overlap characters between consecutive chunks
- `--force`: Re-ingest all PDFs even if SHA-256 hashes are unchanged
- `--local-only`: Load `BAAI/bge-m3` strictly from local cache without contacting Hugging Face

Once the model weights are cached inside `backend/data/models/`, you can set `EMBEDDING_LOCAL_FILES_ONLY=true` in `backend/.env` for faster offline startup.

---

## 5. Frontend Setup

From the repository root:

```bash
cd frontend
npm install
```

Copy `frontend/.env.example` to `frontend/.env`:

- **Windows (PowerShell):** `Copy-Item .env.example .env`
- **macOS / Linux:** `cp .env.example .env`

Leave `VITE_API_BASE_URL=` empty during local development so Vite proxies `/api/*` requests directly to `http://127.0.0.1:8000` (configured in `frontend/vite.config.js`).

---

## 6. Run the Application Locally

Start the backend (from `backend/`):

```powershell
.\venv\Scripts\uvicorn.exe app.main:app --reload --host 127.0.0.1 --port 8000
```

Start the frontend (from `frontend/`):

```bash
npm run dev
```

Open `http://localhost:5173` in your browser and click the bottom-right **IT Help Assistant** launcher.
