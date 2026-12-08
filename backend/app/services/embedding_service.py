"""Local BGE-M3 embedding service for IntelliDesk AI."""

import logging
import math
import os
from pathlib import Path
from threading import Lock
from typing import Any, Optional, Sequence

from dotenv import load_dotenv

logger = logging.getLogger("intellidesk.services.embedding")

BASE_DIR = Path(__file__).resolve().parent.parent.parent
ENV_FILE = BASE_DIR / ".env"
DEFAULT_EMBEDDING_MODEL = "BAAI/bge-m3"
DEFAULT_CACHE_DIR = BASE_DIR / "data" / "models"

_EMBEDDING_SINGLETON_LOCK = Lock()
_MODEL_LOAD_LOCK = Lock()
_SHARED_MODELS: dict[tuple[str, str, Optional[str], bool], Any] = {}
_embedding_service_instance: Optional["EmbeddingService"] = None


class EmbeddingServiceError(Exception):
    """Base exception for local embedding service failures."""

    def __init__(self, message: str, status_code: int = 500) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


class EmbeddingModelLoadError(EmbeddingServiceError):
    """Raised when the local BGE-M3 embedding model fails to load."""

    def __init__(self, message: str = "Failed to load local embedding model.") -> None:
        super().__init__(message=message, status_code=503)


class EmbeddingInputError(EmbeddingServiceError):
    """Raised when invalid input text is supplied for embedding."""

    def __init__(self, message: str = "Invalid text input for embedding.") -> None:
        super().__init__(message=message, status_code=400)


def _normalize_and_validate_vector(raw_vector: Any) -> list[float]:
    """Validate finiteness and L2-normalize an embedding vector."""
    if hasattr(raw_vector, "tolist"):
        raw_vector = raw_vector.tolist()

    if not isinstance(raw_vector, (list, tuple)) or len(raw_vector) == 0:
        raise EmbeddingServiceError("Embedding model returned an empty or invalid vector.")

    floats: list[float] = []
    squared_norm = 0.0
    for val in raw_vector:
        try:
            fval = float(val)
        except (TypeError, ValueError) as exc:
            raise EmbeddingServiceError("Embedding vector contains non-numeric values.") from exc
        if not math.isfinite(fval):
            raise EmbeddingServiceError("Embedding vector contains non-finite values.")
        floats.append(fval)
        squared_norm += fval * fval

    norm = math.sqrt(squared_norm)
    if norm <= 0.0 or not math.isfinite(norm):
        raise EmbeddingServiceError("Embedding vector has zero or non-finite norm.")

    if abs(norm - 1.0) > 1e-4:
        return [val / norm for val in floats]
    return floats


class EmbeddingService:
    """Thread-safe lazy loader and encoder for local BAAI/bge-m3 embeddings."""

    def __init__(
        self,
        model_name: Optional[str] = None,
        cache_dir: Optional[Path] = None,
        device: Optional[str] = None,
        local_files_only: Optional[bool] = None,
    ) -> None:
        self._load_env()
        configured_model = (
            model_name.strip()
            if model_name is not None
            else os.getenv("EMBEDDING_MODEL", "").strip()
        )
        self.model_name = configured_model or DEFAULT_EMBEDDING_MODEL

        env_cache = os.getenv("EMBEDDING_CACHE_DIR", "").strip()
        resolved_cache = cache_dir or (Path(env_cache) if env_cache else DEFAULT_CACHE_DIR)
        self.cache_dir = Path(resolved_cache)

        configured_device = (
            device.strip() if device is not None else os.getenv("EMBEDDING_DEVICE", "").strip()
        )
        self.device = configured_device or None

        if local_files_only is not None:
            self.local_files_only = local_files_only
        else:
            self.local_files_only = (
                os.getenv("EMBEDDING_LOCAL_FILES_ONLY", "false").strip().lower() == "true"
            )

        self._model: Optional[Any] = None
        self._load_lock = Lock()

    @staticmethod
    def _load_env() -> None:
        """Load environment variables from backend/.env if present."""
        try:
            if ENV_FILE.is_file():
                load_dotenv(dotenv_path=ENV_FILE, override=False)
        except OSError as exc:
            logger.error("Failed to read .env file: %s", exc)

    def _get_model(self) -> Any:
        """Lazily load the local SentenceTransformer model once in a thread-safe manner."""
        if self._model is not None:
            return self._model

        with self._load_lock:
            if self._model is not None:
                return self._model

            model_key = (
                self.model_name,
                str(self.cache_dir.resolve()),
                self.device,
                self.local_files_only,
            )
            with _MODEL_LOAD_LOCK:
                if model_key in _SHARED_MODELS:
                    self._model = _SHARED_MODELS[model_key]
                    return self._model

                try:
                    self.cache_dir.mkdir(parents=True, exist_ok=True)
                    from sentence_transformers import SentenceTransformer

                    logger.info("Loading local embedding model '%s'...", self.model_name)
                    init_kwargs: dict[str, Any] = {
                        "cache_folder": str(self.cache_dir),
                        "local_files_only": self.local_files_only,
                    }
                    if self.device:
                        init_kwargs["device"] = self.device

                    loaded_model = SentenceTransformer(self.model_name, **init_kwargs)
                    _SHARED_MODELS[model_key] = loaded_model
                    self._model = loaded_model
                    logger.info("Local embedding model '%s' loaded successfully.", self.model_name)
                    return self._model
                except Exception as exc:
                    logger.exception("Failed to load embedding model '%s'.", self.model_name)
                    raise EmbeddingModelLoadError(
                        f"Unable to load local embedding model '{self.model_name}'."
                    ) from exc

    def is_loaded(self) -> bool:
        """Return whether the embedding model is currently loaded in memory."""
        return self._model is not None

    def get_embedding_dimension(self) -> int:
        """Return the embedding vector dimensionality of the loaded model."""
        model = self._get_model()
        if hasattr(model, "get_embedding_dimension"):
            dim = model.get_embedding_dimension()
        else:
            dim = model.get_sentence_embedding_dimension()
        if not isinstance(dim, int) or dim <= 0:
            raise EmbeddingServiceError("Unable to determine valid embedding dimension.")
        return dim

    def embed_text(self, text: str) -> list[float]:
        """Generate a normalized embedding vector for a single non-empty text."""
        if not isinstance(text, str):
            raise EmbeddingInputError("Input text must be a string.")
        cleaned = text.strip()
        if not cleaned:
            raise EmbeddingInputError("Input text must not be empty.")

        vectors = self.embed_texts([cleaned], batch_size=1)
        return vectors[0]

    def embed_texts(
        self,
        texts: Sequence[str],
        *,
        batch_size: int = 32,
    ) -> list[list[float]]:
        """Generate normalized embedding vectors for a non-empty sequence of texts."""
        if isinstance(texts, (str, bytes)) or not isinstance(texts, Sequence):
            raise EmbeddingInputError("Texts input must be a sequence of strings.")
        if len(texts) == 0:
            raise EmbeddingInputError("Texts sequence must not be empty.")
        if batch_size <= 0:
            raise EmbeddingInputError("batch_size must be a positive integer.")

        cleaned_texts: list[str] = []
        for idx, item in enumerate(texts):
            if not isinstance(item, str):
                raise EmbeddingInputError(f"Item at index {idx} must be a string.")
            stripped = item.strip()
            if not stripped:
                raise EmbeddingInputError(f"Item at index {idx} must not be empty.")
            cleaned_texts.append(stripped)

        model = self._get_model()
        try:
            raw_embeddings = model.encode(
                cleaned_texts,
                batch_size=batch_size,
                normalize_embeddings=True,
                convert_to_numpy=True,
                show_progress_bar=False,
            )
        except Exception as exc:
            logger.exception("Embedding generation failed.")
            raise EmbeddingServiceError("Failed to generate text embeddings.") from exc

        validated = [_normalize_and_validate_vector(vec) for vec in raw_embeddings]
        if len(validated) != len(cleaned_texts):
            raise EmbeddingServiceError("Embedding count does not match input text count.")
        return validated


def get_embedding_service() -> EmbeddingService:
    """Return a thread-safe singleton local EmbeddingService instance."""
    global _embedding_service_instance
    if _embedding_service_instance is not None:
        return _embedding_service_instance

    with _EMBEDDING_SINGLETON_LOCK:
        if _embedding_service_instance is None:
            _embedding_service_instance = EmbeddingService()
        return _embedding_service_instance
