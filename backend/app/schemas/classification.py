"""Pydantic schemas for the IntelliDesk AI Classification Agent."""

from typing import Literal

from pydantic import BaseModel, Field, field_validator

IntentType = Literal["technical_issue", "service_request", "other"]
CategoryType = Literal["network", "hardware", "software", "account_access", "other"]
PriorityType = Literal["low", "medium", "high"]
NextAgentType = Literal[
    "troubleshooting_agent",
    "service_request_agent",
    "general_support_agent",
]


class ClassificationRequest(BaseModel):
    """Request payload for POST /api/classify."""

    query: str = Field(
        ...,
        min_length=1,
        max_length=2000,
        description="Employee IT help desk query to classify.",
    )

    @field_validator("query")
    @classmethod
    def validate_non_empty_query(cls, value: str) -> str:
        """Ensure the query contains non-whitespace characters."""
        stripped = value.strip()
        if not stripped:
            raise ValueError("Query must not be empty or whitespace only.")
        return stripped


class ClassificationResponse(BaseModel):
    """Validated structured output returned by the Classification Agent."""

    intent: IntentType
    category: CategoryType
    priority: PriorityType
    next_agent: NextAgentType
    reason: str = Field(..., min_length=1, max_length=500)

    @field_validator("reason")
    @classmethod
    def validate_reason(cls, value: str) -> str:
        """Normalize whitespace and enforce non-empty concise reason text."""
        cleaned = " ".join(value.split()).strip()
        if not cleaned:
            raise ValueError("Reason must not be empty.")
        return cleaned[:500]
