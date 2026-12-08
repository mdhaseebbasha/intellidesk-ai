"""Pydantic schemas for the IntelliDesk AI Service Request Agent."""

from typing import Optional

from pydantic import BaseModel, Field, field_validator

from app.schemas.retrieval import RetrievedSource


class ServiceRequestPayload(BaseModel):
    """Request payload for POST /api/service-request."""

    query: str = Field(
        ...,
        min_length=1,
        max_length=2000,
        description="Employee IT service request or inquiry.",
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


class ServiceRequestLLMOutput(BaseModel):
    """Validated JSON structure expected from the Service Request Agent LLM call."""

    request_category: str = Field(..., min_length=1, max_length=100)
    summary: str = Field(..., min_length=1, max_length=600)
    required_information: list[str] = Field(default_factory=list)
    approval_requirements: list[str] = Field(default_factory=list)
    next_steps: list[str] = Field(default_factory=list)
    sufficient_knowledge_found: bool = Field(default=True)
    escalation_recommended: bool = Field(default=False)
    escalation_guidance: Optional[str] = Field(default=None, max_length=500)


class ServiceRequestResponse(BaseModel):
    """Structured response returned by ServiceRequestAgent and POST /api/service-request."""

    query: str
    request_category: str
    summary: str
    required_information: list[str]
    approval_requirements: list[str]
    next_steps: list[str]
    sufficient_knowledge_found: bool
    escalation_recommended: bool
    escalation_guidance: Optional[str] = None
    citations: list[str]
    sources: list[RetrievedSource]
