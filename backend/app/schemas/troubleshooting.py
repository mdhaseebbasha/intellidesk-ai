"""Pydantic schemas for the IntelliDesk AI Troubleshooting Agent."""

from typing import Optional

from pydantic import BaseModel, Field, field_validator

from app.schemas.retrieval import RetrievedSource


class TroubleshootRequest(BaseModel):
    """Request payload for POST /api/troubleshoot."""

    query: str = Field(
        ...,
        min_length=1,
        max_length=2000,
        description="Employee IT problem description to troubleshoot.",
    )
    top_k: int = Field(
        default=5,
        ge=1,
        le=20,
        description="Maximum number of knowledge-base chunks to retrieve.",
    )
    relevance_threshold: float = Field(
        default=0.45,
        ge=0.0,
        le=1.0,
        description="Minimum cosine similarity score required to use a chunk.",
    )

    @field_validator("query")
    @classmethod
    def validate_non_empty_query(cls, value: str) -> str:
        """Ensure the query contains non-whitespace characters."""
        stripped = value.strip()
        if not stripped:
            raise ValueError("Query must not be empty or whitespace only.")
        return stripped


class TroubleshootLLMOutput(BaseModel):
    """Validated JSON structure expected from the Troubleshooting Agent LLM call."""

    summary: str = Field(..., min_length=1, max_length=600)
    steps: list[str] = Field(default_factory=list)
    safety_warnings: list[str] = Field(default_factory=list)
    verification: Optional[str] = Field(default=None, max_length=400)
    escalation_recommended: bool = Field(default=False)
    escalation_guidance: Optional[str] = Field(default=None, max_length=500)


class TroubleshootResponse(BaseModel):
    """Structured response returned by TroubleshootingAgent and POST /api/troubleshoot."""

    query: str
    summary: str
    steps: list[str]
    safety_warnings: list[str]
    verification: Optional[str] = None
    sufficient_knowledge_found: bool
    escalation_recommended: bool
    escalation_guidance: Optional[str] = None
    citations: list[str]
    sources: list[RetrievedSource]
