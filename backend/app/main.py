"""FastAPI application entry point for IntelliDesk AI."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
import logging
import os
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)
logger = logging.getLogger("intellidesk.app")

BASE_DIR = Path(__file__).resolve().parent.parent
ENV_FILE = BASE_DIR / ".env"


def load_environment() -> None:
    """Safely load environment variables from backend/.env if present."""
    try:
        if ENV_FILE.is_file():
            loaded = load_dotenv(dotenv_path=ENV_FILE, override=False)
            if loaded:
                logger.info("Environment variables loaded from %s", ENV_FILE.name)
            else:
                logger.warning("No environment variables were loaded from %s", ENV_FILE.name)
        else:
            logger.info("No .env file found; using system environment variables.")
    except OSError as exc:
        logger.error("Failed to read environment file %s: %s", ENV_FILE.name, exc)


load_environment()

from app.database import engine, init_db  # noqa: E402
from app.routes import (  # noqa: E402
    approvals_router,
    assistant_router,
    classification_router,
    escalation_router,
    feedback_router,
    llm_test_router,
    retrieval_router,
    service_request_router,
    troubleshooting_router,
)

APP_NAME = os.getenv("APP_NAME", "IntelliDesk AI")
APP_ENV = os.getenv("APP_ENV", "development")


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Initialize application resources on startup and clean up on shutdown."""
    init_db()
    try:
        yield
    finally:
        engine.dispose()


app = FastAPI(
    title=APP_NAME,
    description="Multi-Agent Generative AI Based IT Help Desk Assistant API",
    version="0.1.0",
    lifespan=lifespan,
)

app.include_router(llm_test_router)
app.include_router(classification_router)
app.include_router(retrieval_router)
app.include_router(service_request_router)
app.include_router(troubleshooting_router)
app.include_router(feedback_router)
app.include_router(escalation_router)
app.include_router(approvals_router)
app.include_router(assistant_router)


@app.exception_handler(StarletteHTTPException)
async def http_exception_handler(
    request: Request, exc: StarletteHTTPException
) -> JSONResponse:
    """Return structured JSON for HTTP exceptions."""
    logger.warning("HTTP %s on %s %s: %s", exc.status_code, request.method, request.url.path, exc.detail)
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "error": {
                "code": exc.status_code,
                "message": str(exc.detail),
            }
        },
    )


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(
    request: Request, exc: RequestValidationError
) -> JSONResponse:
    """Return structured JSON for request validation errors."""
    logger.warning("Validation error on %s %s", request.method, request.url.path)
    return JSONResponse(
        status_code=422,
        content={
            "error": {
                "code": 422,
                "message": "Request validation failed",
                "details": jsonable_encoder(exc.errors()),
            }
        },
    )


@app.exception_handler(Exception)
async def unhandled_exception_handler(
    request: Request, exc: Exception
) -> JSONResponse:
    """Catch unexpected errors without leaking internal details."""
    logger.exception("Unhandled error on %s %s", request.method, request.url.path)
    return JSONResponse(
        status_code=500,
        content={
            "error": {
                "code": 500,
                "message": "Internal server error",
            }
        },
    )


@app.get("/health", tags=["Health"])
async def health_check() -> JSONResponse:
    """Return the health status of the IntelliDesk AI backend."""
    try:
        return JSONResponse(
            status_code=200,
            content={
                "status": "healthy",
                "application": "IntelliDesk AI",
            },
        )
    except Exception:
        logger.exception("Health check failed unexpectedly")
        return JSONResponse(
            status_code=503,
            content={
                "status": "unhealthy",
                "application": "IntelliDesk AI",
            },
        )
