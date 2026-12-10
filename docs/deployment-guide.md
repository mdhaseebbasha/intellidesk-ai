# Deployment Guide

## Hybrid Deployment Architecture

IntelliDesk AI uses a **hybrid deployment** rather than a fully cloud-hosted backend:

| Component | Where It Runs | Role & Persistence |
|---|---|---|
| **Frontend (React + Vite)** | **Vercel** (`https://intellidesk-ai-tau.vercel.app`) | Continuously hosted static/SPA frontend on Vercel. |
| **Backend (Python + FastAPI)** | **Local Windows Laptop** (`http://127.0.0.1:8000`) | Runs the REST API, LangGraph multi-agent orchestration, and SMTP email notifications. |
| **Database & AI Components** | **Local Windows Laptop + Groq API** | SQLite (`backend/data/intellidesk.db`), ChromaDB (`backend/data/chroma_db`), and `BAAI/bge-m3` embeddings (`backend/data/models`) run locally; LLM inference calls Groq Cloud. |
| **Backend Connectivity** | **Cloudflare Quick Tunnel** (`trycloudflare.com`) | Exposes the local FastAPI backend over HTTPS so the Vercel frontend can reach it. |

> [!IMPORTANT]
> Because the FastAPI backend, SQLite database, ChromaDB vector store, and local embedding model run on your Windows laptop, **the laptop must remain powered on, awake, and connected to the internet** while the deployed Vercel frontend is in use.

---

## 1. Starting the Local Backend and Cloudflare Quick Tunnel

Open two PowerShell terminals on your Windows laptop:

### Terminal 1 — Start the FastAPI Backend

From `backend/`:

```powershell
.\venv\Scripts\uvicorn.exe app.main:app --host 127.0.0.1 --port 8000
```

Verify locally that `http://127.0.0.1:8000/health` returns `{"status": "healthy", "application": "IntelliDesk AI"}`.

### Terminal 2 — Start Cloudflare Quick Tunnel

In a second PowerShell window (with `cloudflared` installed):

```powershell
cloudflared tunnel --url http://127.0.0.1:8000
```

Cloudflare prints a temporary public HTTPS URL such as:

```text
https://<random-subdomain>.trycloudflare.com
```

Keep both terminals running for the duration of your session.

---

## 2. Updating Vercel After a Tunnel Restart

A Cloudflare Quick Tunnel generates a **new random URL whenever it is restarted**. Whenever the tunnel URL changes:

1. Open your **Vercel Dashboard** -> Project **Settings** -> **Environment Variables**.
2. Update `VITE_API_BASE_URL` to the new active tunnel URL (with **no trailing slash**, e.g., `https://<random-subdomain>.trycloudflare.com`).
3. **Trigger a Vercel redeployment** (Vite embeds `VITE_API_BASE_URL` at build time, so updating the variable alone does not affect an already-built deployment).
4. *(If using manager approval emails)* Update `APP_BASE_URL` in `backend/.env` to the same tunnel URL and restart Uvicorn so approval email links point to the active tunnel.
5. *(If using a different Vercel domain or preview URL)* Add that origin to `CORS_ALLOW_ORIGINS` in `backend/.env` (`https://intellidesk-ai-tau.vercel.app` is already allowed by default in `backend/app/main.py`).

---

## 3. Vercel Frontend Build Settings

- **Root Directory:** `frontend`
- **Build Command:** `npm run build` (`vite build`)
- **Output Directory:** `dist`
- **Environment Variable:** `VITE_API_BASE_URL=https://<your-active-tunnel>.trycloudflare.com`

To verify the production frontend bundle locally before pushing to Vercel:

```powershell
cd frontend
npm run build
npm run preview
```
