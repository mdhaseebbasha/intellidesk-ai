# IntelliDesk AI – Frontend (`frontend/`)

React 19 + Vite 6 single-page application (*Meridian Workspace*) providing the enterprise employee intranet portal and interactive IT Help Assistant UI for **IntelliDesk AI**.

## 1. React & Vite Architecture

```text
frontend/
├── index.html                        # App shell ("Meridian Workspace • IntelliDesk AI")
├── package.json                      # Dependencies: react, react-dom, lucide-react; devDeps: vite, @vitejs/plugin-react
├── vite.config.js                    # Dev server on localhost:5173 + /api proxy to http://127.0.0.1:8000
├── .env.example                      # Safe frontend environment template (VITE_API_BASE_URL)
├── tests/                            # Node test runner + Vite SSR UI tests
│   ├── approvalWorkflow.test.mjs
│   └── portalShell.test.mjs
└── src/
    ├── main.jsx                      # React StrictMode root mount
    ├── App.jsx                       # Assistant state, message lifecycle, feedback, escalation, approval actions
    ├── App.css                       # Assistant modal & chat component styling
    ├── index.css                     # Base reset & typography
    ├── styles/portalGlass.css        # Meridian Workspace portal & liquid-glass modal animations
    ├── config/env.js                 # Reads VITE_API_BASE_URL (defaults to "" for relative /api calls)
    ├── constants/chatData.js         # Suggested prompts, preview conversations, support card data
    ├── services/chatService.js       # Timeout-aware fetch client & response validators
    ├── assets/meridian-office.jpg    # Hero office photography
    └── components/
        ├── CompanyPortal.jsx         # Enterprise intranet landing shell & service cards
        ├── FloatingLauncher.jsx      # Bottom-right floating glass assistant launcher
        ├── LiquidGlassModal.jsx      # Accessible centered modal dialog with reduced-motion support
        ├── Sidebar.jsx               # New Chat, preview conversations, Employee Support info
        ├── WelcomeScreen.jsx         # Suggested prompt cards
        ├── MessageList.jsx           # Structured answers, citations, FeedbackForm, EscalationCard
        ├── FeedbackForm.jsx          # Resolution status + 1-5 star rating + comment form
        └── ChatInput.jsx             # Message composer with Enter-to-send
```

## 2. Node.js Requirements

- **Node.js:** v20+ recommended (verified on Node `v24.18.0`, npm `11.16.0`).

## 3. Dependency Installation

```bash
cd frontend
npm install
```

## 4. Environment Configuration

Copy `frontend/.env.example` to `frontend/.env`:

**Windows (PowerShell):**
```powershell
Copy-Item .env.example .env
```

**macOS / Linux:**
```bash
cp .env.example .env
```

- **Local Development:** Leave `VITE_API_BASE_URL=` empty so `frontend/src/config/env.js` emits relative `/api/*` requests, which `frontend/vite.config.js` proxies to `http://127.0.0.1:8000`.
- **Hosted Frontend (e.g., Vercel):** Set `VITE_API_BASE_URL` to your active backend URL without a trailing slash (for example, the active Cloudflare Quick Tunnel `https://<subdomain>.trycloudflare.com`).

> Note: Never store API keys, SMTP passwords, or private secrets in `VITE_*` variables, as Vite embeds them into client-side browser bundles.

## 5. Starting the Frontend

From `frontend/`:

```bash
npm run dev
```

Vite starts on `http://localhost:5173` (`strictPort: true`).

## 6. Connecting to the Backend

1. Ensure the FastAPI backend is running on `http://127.0.0.1:8000` (see [`../backend/README.md`](../backend/README.md)).
2. Keep `VITE_API_BASE_URL=` blank in `frontend/.env` for local development so Vite proxies `/api/assistant`, `/api/approvals/managers`, `/api/tickets/*`, etc. cleanly without CORS issues.
3. For the **Vercel** deployment (`https://intellidesk-ai-tau.vercel.app`), set `VITE_API_BASE_URL` in the Vercel project environment to the active backend tunnel URL.

## 7. Production Build Instructions

Create an optimized production bundle in `frontend/dist/`:

```bash
cd frontend
npm run build
```

Preview the production build locally on `http://localhost:4173`:

```bash
npm run preview
```

## 8. Running Frontend Tests

```bash
node --test frontend/tests/approvalWorkflow.test.mjs frontend/tests/portalShell.test.mjs
```

All frontend tests use Vite SSR module loading, `react-dom/server`, and mocked `globalThis.fetch` without contacting live backend or SMTP servers.
