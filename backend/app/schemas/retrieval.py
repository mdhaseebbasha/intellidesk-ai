"""Pydantic schemas for the IntelliDesk AI Retrieval Agent."""

from typing import Optional

from pydantic import BaseModel, Field, field_validator


class RetrievalClassificationInput(BaseModel):
    """Optional classification metadata passed alongside an employee query."""

    intent: Optional[str] = None
    category: Optional[str] = None
    priority: Optional[str] = None
    next_agent: Optional[str] = None
    reason: Optional[str] = None


class RetrievalRequest(BaseModel):
    """Request payload for POST /api/retrieve."""

    query: str = Field(
        ...,
        min_length=1,
        max_length=2000,
        description="Employee's original IT help desk query.",
    )
    classification: Optional[RetrievalClassificationInput] = Field(
        default=None,
        description="Optional output from the Classification Agent.",
    )
    top_k: int = Field(
        default=5,
        ge=1,
        le=20,
        description="Maximum number of candidate chunks to retrieve from ChromaDB.",
    )
    relevance_threshold: float = Field(
        default=0.45,
        ge=0.0,
        le=1.0,
        description="Minimum cosine similarity score required to treat a chunk as relevant.",
    )

    @field_validator("query")
    @classmethod
    def validate_non_empty_query(cls, value: str) -> str:
        """Ensure the query contains non-whitespace characters."""
        stripped = value.strip()
        if not stripped:
            raise ValueError("Query must not be empty or whitespace only.")
        return stripped


class RetrievedSource(BaseModel):
    """Metadata and excerpt for a retrieved knowledge-base chunk."""

    chunk_id: str
    text: str
    source_filename: str
    page_number: int
    category: str
    chunk_index: int
    similarity_score: float


class RelevanceSummary(BaseModel):
    """Relevance metrics evaluated during retrieval."""

    threshold: float
    top_similarity_score: float
    candidates_checked: int
    relevant_count: int


class RetrievalResponse(BaseModel):
    """Structured response returned by the Retrieval Agent and POST /api/retrieve."""

    query: str
    answer: str
    sufficient_knowledge_found: bool
    escalation_recommended: bool
    relevance: RelevanceSummary
    sources: list[RetrievedSource]
