"""Persistent local ChromaDB vector store service for IntelliDesk AI."""

from functools import lru_cache
import logging
import math
import os
from pathlib import Path
from threading import RLock
from typing import Any, Mapping, Optional, Sequence

from dotenv import load_dotenv

logger = logging.getLogger("intellidesk.services.chroma")

BASE_DIR = Path(__file__).resolve().parent.parent.parent
ENV_FILE = BASE_DIR / ".env"
DEFAULT_CHROMA_DIR = BASE_DIR / "data" / "chroma_db"
DEFAULT_COLLECTION_NAME = "intellidesk_knowledge"

# Serialize ChromaDB PersistentClient / SharedSystemClient initialization across worker threads
# to avoid a race in chromadb.api.shared_system_client where RustBindingsAPI lacks `.bindings`.
_CHROMA_INIT_LOCK = RLock()


class ChromaServiceError(Exception):
    """Base exception for ChromaDB vector store failures."""

    def __init__(self, message: str, status_code: int = 500) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


class ChromaInputError(ChromaServiceError):
    """Raised when invalid documents, IDs, metadata, or query vectors are passed."""

    def __init__(self, message: str) -> None:
        super().__init__(message=message, status_code=400)


def _validate_vector(vector: Sequence[float], label: str = "embedding") -> list[float]:
    """Validate that an embedding vector is a non-empty list of finite floats."""
    if not isinstance(vector, Sequence) or isinstance(vector, (str, bytes)) or len(vector) == 0:
        raise ChromaInputError(f"{label} must be a non-empty sequence of numbers.")

    floats: list[float] = []
    for val in vector:
        try:
            fval = float(val)
        except (TypeError, ValueError) as exc:
            raise ChromaInputError(f"{label} contains non-numeric values.") from exc
        if not math.isfinite(fval):
            raise ChromaInputError(f"{label} contains non-finite values.")
        floats.append(fval)
    return floats


def _validate_metadata(metadata: Mapping[str, Any], index: int) -> dict[str, Any]:
    """Validate ChromaDB-compatible scalar metadata values."""
    if not isinstance(metadata, Mapping):
        raise ChromaInputError(f"Metadata at index {index} must be a mapping.")

    cleaned: dict[str, Any] = {}
    for key, value in metadata.items():
        if not isinstance(key, str) or not key.strip():
            raise ChromaInputError(f"Metadata at index {index} has an empty or non-string key.")
        if value is None:
            continue
        if isinstance(value, (bool, int, float, str)):
            cleaned[key] = value
        else:
            raise ChromaInputError(
                f"Metadata key '{key}' at index {index} has unsupported type {type(value).__name__}."
            )
    return cleaned


class ChromaService:
    """Reusable wrapper around a persistent local ChromaDB collection."""

    def __init__(
        self,
        persist_directory: Optional[Path] = None,
        collection_name: Optional[str] = None,
    ) -> None:
        self._load_env()
        env_dir = os.getenv("CHROMA_DB_DIR", "").strip()
        resolved_dir = persist_directory or (Path(env_dir) if env_dir else DEFAULT_CHROMA_DIR)
        self.persist_directory = Path(resolved_dir).resolve()

        configured_collection = (
            collection_name.strip()
            if collection_name is not None
            else os.getenv("CHROMA_COLLECTION_NAME", "").strip()
        )
        self.collection_name = configured_collection or DEFAULT_COLLECTION_NAME

        self._client: Optional[Any] = None
        self._collection: Optional[Any] = None

    @staticmethod
    def _load_env() -> None:
        """Load environment variables from backend/.env if present."""
        try:
            if ENV_FILE.is_file():
                load_dotenv(dotenv_path=ENV_FILE, override=False)
        except OSError as exc:
            logger.error("Failed to read .env file: %s", exc)

    @staticmethod
    def _evict_broken_shared_system(persist_path: str) -> bool:
        """Remove an unstarted/stopped SharedSystemClient entry lacking Rust bindings."""
        try:
            from chromadb.api.shared_system_client import SharedSystemClient

            system = SharedSystemClient._identifier_to_system.get(persist_path)
            if system is None:
                return False
            for inst in system._instances.values():
                if type(inst).__name__ == "RustBindingsAPI" and not hasattr(inst, "bindings"):
                    SharedSystemClient._identifier_to_system.pop(persist_path, None)
                    SharedSystemClient._identifier_to_refcount.pop(persist_path, None)
                    logger.warning(
                        "Cleared broken unstarted ChromaDB SharedSystemClient entry for '%s'.",
                        persist_path,
                    )
                    return True
        except Exception:
            return False
        return False

    def _invalidate_handles(self) -> None:
        """Clear cached client/collection handles after a runtime storage error."""
        with _CHROMA_INIT_LOCK:
            self._client = None
            self._collection = None
            self._evict_broken_shared_system(str(self.persist_directory))

    def _get_client(self) -> Any:
        """Lazily initialize the persistent local ChromaDB client in a thread-safe manner."""
        if self._client is not None:
            return self._client

        with _CHROMA_INIT_LOCK:
            if self._client is not None:
                return self._client

            persist_path = str(self.persist_directory)
            try:
                self.persist_directory.mkdir(parents=True, exist_ok=True)
                import chromadb
                from chromadb.config import Settings

                self._evict_broken_shared_system(persist_path)
                try:
                    client = chromadb.PersistentClient(
                        path=persist_path,
                        settings=Settings(anonymized_telemetry=False),
                    )
                except Exception as first_exc:
                    if self._evict_broken_shared_system(persist_path):
                        client = chromadb.PersistentClient(
                            path=persist_path,
                            settings=Settings(anonymized_telemetry=False),
                        )
                    else:
                        raise first_exc

                self._client = client
                return self._client
            except Exception as exc:
                self._client = None
                self._collection = None
                self._evict_broken_shared_system(persist_path)
                logger.exception("Failed to initialize ChromaDB PersistentClient.")
                raise ChromaServiceError(
                    "Failed to initialize local ChromaDB storage.",
                    status_code=500,
                ) from exc

    def get_collection(self) -> Any:
        """Return (or create) the persistent ChromaDB collection configured for BGE-M3 vectors."""
        if self._collection is not None:
            return self._collection

        with _CHROMA_INIT_LOCK:
            if self._collection is not None:
                return self._collection

            client = self._get_client()
            try:
                self._collection = client.get_or_create_collection(
                    name=self.collection_name,
                    embedding_function=None,
                    metadata={"hnsw:space": "cosine", "embedding_model": "BAAI/bge-m3"},
                )
                return self._collection
            except Exception as exc:
                self._collection = None
                logger.exception("Failed to open ChromaDB collection '%s'.", self.collection_name)
                raise ChromaServiceError(
                    f"Failed to access ChromaDB collection '{self.collection_name}'.",
                    status_code=500,
                ) from exc

    def add_documents(
        self,
        *,
        ids: Sequence[str],
        documents: Sequence[str],
        embeddings: Sequence[Sequence[float]],
        metadatas: Optional[Sequence[Mapping[str, Any]]] = None,
        upsert: bool = True,
    ) -> int:
        """Add or upsert documents, precomputed BGE-M3 embeddings, metadata, and IDs."""
        if len(ids) == 0:
            raise ChromaInputError("ids must not be empty.")
        if not (len(ids) == len(documents) == len(embeddings)):
            raise ChromaInputError("ids, documents, and embeddings must have equal length.")
        if metadatas is not None and len(metadatas) != len(ids):
            raise ChromaInputError("metadatas length must match ids length.")

        cleaned_ids: list[str] = []
        cleaned_docs: list[str] = []
        cleaned_embeddings: list[list[float]] = []
        expected_dim: Optional[int] = None

        for idx, (doc_id, doc_text, vector) in enumerate(zip(ids, documents, embeddings)):
            if not isinstance(doc_id, str) or not doc_id.strip():
                raise ChromaInputError(f"ID at index {idx} must be a non-empty string.")
            if not isinstance(doc_text, str) or not doc_text.strip():
                raise ChromaInputError(f"Document at index {idx} must be a non-empty string.")

            valid_vec = _validate_vector(vector, label=f"embedding[{idx}]")
            if expected_dim is None:
                expected_dim = len(valid_vec)
            elif len(valid_vec) != expected_dim:
                raise ChromaInputError(
                    f"Embedding dimension mismatch at index {idx}: expected {expected_dim}, got {len(valid_vec)}."
                )

            cleaned_ids.append(doc_id.strip())
            cleaned_docs.append(doc_text)
            cleaned_embeddings.append(valid_vec)

        cleaned_metadatas: Optional[list[dict[str, Any]]] = None
        if metadatas is not None:
            cleaned_metadatas = [
                _validate_metadata(meta, idx) for idx, meta in enumerate(metadatas)
            ]

        collection = self.get_collection()
        try:
            payload: dict[str, Any] = {
                "ids": cleaned_ids,
                "documents": cleaned_docs,
                "embeddings": cleaned_embeddings,
            }
            if cleaned_metadatas is not None:
                payload["metadatas"] = cleaned_metadatas

            if upsert:
                collection.upsert(**payload)
            else:
                collection.add(**payload)
            return len(cleaned_ids)
        except Exception as exc:
            logger.exception("Failed to write documents to ChromaDB collection.")
            raise ChromaServiceError("Failed to store documents in ChromaDB.") from exc

    def similarity_search(
        self,
        query_embedding: Sequence[float],
        *,
        top_k: int = 5,
        where: Optional[dict[str, Any]] = None,
    ) -> list[dict[str, Any]]:
        """Run a cosine similarity search using a precomputed BGE-M3 query embedding."""
        if top_k <= 0:
            raise ChromaInputError("top_k must be a positive integer.")

        valid_query = _validate_vector(query_embedding, label="query_embedding")
        collection = self.get_collection()
        total = self.count()
        if total == 0:
            return []

        effective_k = min(top_k, total)
        try:
            query_kwargs: dict[str, Any] = {
                "query_embeddings": [valid_query],
                "n_results": effective_k,
                "include": ["documents", "metadatas", "distances"],
            }
            if where:
                query_kwargs["where"] = where

            raw = collection.query(**query_kwargs)
        except Exception as exc:
            self._invalidate_handles()
            logger.exception("ChromaDB similarity search failed.")
            raise ChromaServiceError("Failed to query ChromaDB collection.", status_code=500) from exc

        ids_list = (raw.get("ids") or [[]])[0]
        docs_list = (raw.get("documents") or [[]])[0]
        metas_list = (raw.get("metadatas") or [[]])[0]
        dists_list = (raw.get("distances") or [[]])[0]

        results: list[dict[str, Any]] = []
        for idx, doc_id in enumerate(ids_list):
            distance = float(dists_list[idx]) if idx < len(dists_list) else 0.0
            similarity_score = 1.0 - distance
            results.append(
                {
                    "id": doc_id,
                    "document": docs_list[idx] if idx < len(docs_list) else None,
                    "metadata": metas_list[idx] if idx < len(metas_list) else {},
                    "distance": distance,
                    "similarity_score": similarity_score,
                }
            )
        return results

    def count(self) -> int:
        """Return the number of stored records in the collection."""
        collection = self.get_collection()
        try:
            return int(collection.count())
        except Exception as exc:
            self._invalidate_handles()
            logger.exception("Failed to read ChromaDB collection count.")
            raise ChromaServiceError("Failed to count documents in ChromaDB.", status_code=500) from exc

    def get_contents(
        self,
        *,
        ids: Optional[Sequence[str]] = None,
        limit: int = 100,
        offset: int = 0,
        where: Optional[dict[str, Any]] = None,
        include_embeddings: bool = False,
    ) -> dict[str, Any]:
        """Inspect records stored in the ChromaDB collection."""
        if limit <= 0 or offset < 0:
            raise ChromaInputError("limit must be > 0 and offset must be >= 0.")

        collection = self.get_collection()
        include = ["documents", "metadatas"]
        if include_embeddings:
            include.append("embeddings")

        try:
            get_kwargs: dict[str, Any] = {
                "limit": limit,
                "offset": offset,
                "include": include,
            }
            if ids is not None:
                get_kwargs["ids"] = list(ids)
            if where:
                get_kwargs["where"] = where

            return collection.get(**get_kwargs)
        except Exception as exc:
            logger.exception("Failed to retrieve ChromaDB collection contents.")
            raise ChromaServiceError("Failed to inspect ChromaDB contents.") from exc

    def delete_documents(self, ids: Sequence[str]) -> None:
        """Delete documents by ID from the ChromaDB collection."""
        if not ids:
            raise ChromaInputError("ids must not be empty.")

        collection = self.get_collection()
        try:
            collection.delete(ids=list(ids))
        except Exception as exc:
            logger.exception("Failed to delete documents from ChromaDB.")
            raise ChromaServiceError("Failed to delete documents from ChromaDB.") from exc


@lru_cache(maxsize=1)
def get_chroma_service() -> ChromaService:
    """Return a singleton local ChromaService instance."""
    return ChromaService()
