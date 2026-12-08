"""Reusable Groq LLM client and completion service for IntelliDesk AI."""

from dataclasses import dataclass
import logging
import os
from pathlib import Path
from typing import Optional

from dotenv import load_dotenv
from groq import (
    APIConnectionError,
    APIError,
    APIStatusError,
    APITimeoutError,
    AuthenticationError,
    Groq,
    RateLimitError,
)

logger = logging.getLogger("intellidesk.services.groq")

BASE_DIR = Path(__file__).resolve().parent.parent.parent
ENV_FILE = BASE_DIR / ".env"
DEFAULT_GROQ_MODEL = "qwen/qwen3.8-27b"
DEFAULT_TIMEOUT_SECONDS = 30.0


class GroqServiceError(Exception):
    """Base exception for Groq LLM service failures."""

    def __init__(self, message: str, status_code: int = 502) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


class GroqConfigurationError(GroqServiceError):
    """Raised when required Groq configuration (such as GROQ_API_KEY) is missing."""

    def __init__(self, message: str = "Groq LLM service is not configured.") -> None:
        super().__init__(message=message, status_code=503)


class GroqAuthenticationError(GroqServiceError):
    """Raised when Groq rejects the configured API credentials."""

    def __init__(self, message: str = "Groq authentication failed. Verify GROQ_API_KEY.") -> None:
        super().__init__(message=message, status_code=401)


class GroqTimeoutError(GroqServiceError):
    """Raised when a Groq API request times out."""

    def __init__(self, message: str = "Groq LLM request timed out.") -> None:
        super().__init__(message=message, status_code=504)


class GroqUpstreamError(GroqServiceError):
    """Raised when Groq returns an API, connection, or rate-limit error."""

    def __init__(self, message: str, status_code: int = 502) -> None:
        super().__init__(message=message, status_code=status_code)


@dataclass(frozen=True)
class GroqCompletionResult:
    """Structured result returned by GroqService completions."""

    model: str
    content: str


class GroqService:
    """Reusable wrapper around the official Groq Python SDK."""

    def __init__(
        self,
        api_key: Optional[str] = None,
        model: Optional[str] = None,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
    ) -> None:
        self._load_env()
        self._api_key = (
            api_key.strip() if api_key is not None else os.getenv("GROQ_API_KEY", "").strip()
        )
        configured_model = (
            model.strip() if model is not None else os.getenv("GROQ_MODEL", "").strip()
        )
        self.model = configured_model or DEFAULT_GROQ_MODEL
        self.timeout = timeout
        self._client: Optional[Groq] = None

    @staticmethod
    def _load_env() -> None:
        """Load environment variables from backend/.env if present."""
        try:
            if ENV_FILE.is_file():
                load_dotenv(dotenv_path=ENV_FILE, override=False)
        except OSError as exc:
            logger.error("Failed to access .env file: %s", exc)

    def _get_client(self) -> Groq:
        """Validate configuration and return a reusable Groq SDK client."""
        if not self._api_key:
            logger.error("GROQ_API_KEY is missing or empty.")
            raise GroqConfigurationError(
                "GROQ_API_KEY is missing. Set it in backend/.env before calling the LLM."
            )

        if self._client is None:
            self._client = Groq(
                api_key=self._api_key,
                timeout=self.timeout,
            )
        return self._client

    def generate_response(
        self,
        prompt: str,
        *,
        system_prompt: Optional[str] = None,
        temperature: float = 0.2,
        max_tokens: int = 512,
    ) -> GroqCompletionResult:
        """Send a prompt to the configured Groq model and return the response text."""
        cleaned_prompt = prompt.strip()
        if not cleaned_prompt:
            raise GroqServiceError("Prompt must not be empty.", status_code=400)

        client = self._get_client()
        messages = []
        if system_prompt and system_prompt.strip():
            messages.append({"role": "system", "content": system_prompt.strip()})
        messages.append({"role": "user", "content": cleaned_prompt})

        try:
            completion = client.chat.completions.create(
                model=self.model,
                messages=messages,
                temperature=temperature,
                max_tokens=max_tokens,
            )
        except AuthenticationError as exc:
            logger.warning("Groq authentication error (status=%s).", getattr(exc, "status_code", 401))
            raise GroqAuthenticationError() from exc
        except APITimeoutError as exc:
            logger.warning("Groq API request timed out after %.1fs.", self.timeout)
            raise GroqTimeoutError() from exc
        except RateLimitError as exc:
            logger.warning("Groq API rate limit exceeded.")
            raise GroqUpstreamError(
                "Groq rate limit exceeded. Please try again shortly.",
                status_code=429,
            ) from exc
        except APIConnectionError as exc:
            logger.error("Failed to connect to Groq API.")
            raise GroqUpstreamError(
                "Unable to reach Groq API. Check network connectivity.",
                status_code=502,
            ) from exc
        except APIStatusError as exc:
            logger.error("Groq API returned status %s.", exc.status_code)
            raise GroqUpstreamError(
                f"Groq API returned an error (HTTP {exc.status_code}).",
                status_code=502,
            ) from exc
        except APIError as exc:
            logger.error("Groq API error occurred: %s", type(exc).__name__)
            raise GroqUpstreamError("Groq API request failed.", status_code=502) from exc

        choices = getattr(completion, "choices", None) or []
        if not choices or not getattr(choices[0], "message", None):
            logger.error("Groq API returned an empty choices payload.")
            raise GroqUpstreamError("Groq API returned an empty response.", status_code=502)

        content = (choices[0].message.content or "").strip()
        if not content:
            logger.error("Groq API returned empty message content.")
            raise GroqUpstreamError("Groq API returned empty message content.", status_code=502)

        used_model = getattr(completion, "model", None) or self.model
        return GroqCompletionResult(model=used_model, content=content)


def get_groq_service() -> GroqService:
    """Create a GroqService configured from environment variables."""
    return GroqService()
