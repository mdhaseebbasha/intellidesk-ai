# Deployment Guide

## Current Hosting Architecture (Important Transparency Note)

IntelliDesk AI currently uses a **hybrid demonstration setup** rather than permanent end-to-end cloud hosting:

| Component | Current Hosting | Persistence & Availability |
|---|---|---|
| **Frontend (React + Vite)** | **Vercel** (`https://intellidesk-ai-tau.vercel.app`) | Continuously hosted static/SPA build on Vercel. |
| **Backend (FastAPI + LangGraph + ChromaDB + SQLite)** | **Local Developer Machine + Cloudflare Quick Tunnel** | **Temporary demo hosting only.** Availability depends on the local machine remaining powered on and the `cloudflared` tunnel process staying active. |

---

## 1. Running the Current Vercel + Cloudflare Quick Tunnel Setup

### Step 1: Start the Local Backend

From `backend/`:

```powershell
.\venv\Scripts\uvicorn.exe app.main:app --host 127.0.0.1 --port 8000
```

### Step 2: Expose the Local Backend via Cloudflare Quick Tunnel

In a separate terminal (requires `cloudflared` installed):

```powershell
cloudflared tunnel --url http://127.0.0.1:8000
```

Cloudflare prints a temporary `https://<random-subdomain>.trycloudflare.com` URL.

### Step 3: Synchronize URLs

Because Quick Tunnel generates a **new URL every time it restarts**:
1. Update `APP_BASE_URL` in `backend/.env` to the new `https://<random-subdomain>.trycloudflare.com` URL (so manager approval email links resolve externally) and restart Uvicorn.
2. Ensure `https://intellidesk-ai-tau.vercel.app` is allowed by CORS (already included in `DEFAULT_CORS_ORIGINS` in `backend/app/main.py`; additional origins can be added via `CORS_ALLOW_ORIGINS`).
3. Update `VITE_API_BASE_URL` in your Vercel project environment variables to the active tunnel URL and redeploy the frontend if needed.

---

## 2. Frontend Production Build (Vercel)

- **Root Directory:** `frontend`
- **Build Command:** `npm run build` (`vite build`)
- **Output Directory:** `dist`
- **Environment Variable:** `VITE_API_BASE_URL=https://<your-active-backend-url>` (no trailing slash)

To verify the production bundle locally:

```bash
cd frontend
npm run build
npm run preview
```

---

## 3. Container / Railway Preparation Files

The local repository working tree also includes container deployment preparation files:
- [`Dockerfile`](../Dockerfile): Multi-stage build (Node 20 frontend build + Python 3.11 CPU-only PyTorch backend runtime serving `frontend/dist` and `/api/*`).
- [`.dockerignore`](../.dockerignore): Excludes `venv`, `node_modules`, `.env`, local databases, and `scratch_edge_prof`.
- [`railway.toml`](../railway.toml): Configures Dockerfile builder and `/health` healthcheck (`healthcheckTimeout = 120`).
- [`DEPLOYMENT.md`](../DEPLOYMENT.md): Step-by-step notes for deploying the combined container to Railway with a `/data` persistent volume and at least 4 GB RAM.

> Note: Until the backend is deployed to a permanent cloud host (such as Railway with a persistent volume), the live Vercel frontend depends on the local backend and Cloudflare Quick Tunnel remaining active.
