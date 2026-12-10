# Contributing to IntelliDesk AI

Thank you for your interest in contributing to **IntelliDesk AI**! Whether you are fixing a bug, improving documentation, adding tests, or proposing an enhancement, your help is welcome.

## Code of Conduct

All contributors and maintainers are expected to follow our [Code of Conduct](CODE_OF_CONDUCT.md).

## Development Setup

1. Fork the repository and clone your fork locally:
   ```bash
   git clone https://github.com/mdhaseebbasha/IntelliDesk-AI.git
   cd IntelliDesk-AI
   ```
2. Follow the setup steps in [docs/installation-guide.md](docs/installation-guide.md) to configure the Python backend (`backend/`) and React + Vite frontend (`frontend/`).
3. Never commit `.env` files, API keys, SMTP credentials, SQLite databases, or downloaded model weights.

## Branch & Pull Request Guidelines

- Create a focused feature or fix branch from `main` (for example, `docs/improve-api-guide` or `fix/approval-edge-case`).
- Keep pull requests scoped to one logical change.
- Follow the existing code style:
  - **Backend (Python):** Type hints, Pydantic schemas, clear docstrings, and structured error handling via FastAPI `HTTPException` or domain exceptions.
  - **Frontend (JavaScript / React):** Functional React components, ES modules, and existing CSS patterns in `frontend/src/styles/portalGlass.css` and `frontend/src/App.css`.
- Update relevant documentation in `README.md`, `backend/README.md`, `frontend/README.md`, or `docs/` whenever behavior, endpoints, or configuration options change.

## Testing Requirements

Before opening a pull request, run both test suites and ensure all tests pass without sending real emails or mutating production data:

- **Backend tests** (uses isolated temporary SQLite databases and mocked `smtplib` / LLM dependencies):
  ```powershell
  backend\venv\Scripts\python.exe -m unittest discover -s backend/tests -p "test_*.py" -v
  ```
- **Frontend tests** (uses Node's built-in test runner and Vite SSR module loading with mocked `fetch`):
  ```bash
  node --test frontend/tests/approvalWorkflow.test.mjs frontend/tests/portalShell.test.mjs
  ```

## Reporting Issues

When opening a GitHub issue, please include:
- Steps to reproduce the behavior.
- Operating system, Python version, and Node.js version.
- Relevant error logs (with any secrets, emails, or tokens redacted).
- Expected vs. actual behavior.
