"""Pydantic schemas for temporary LLM connectivity testing."""

from pydantic import BaseModel, Field, field_validator


class LLMTestRequest(BaseModel):
    """Request payload for the temporary POST /api/test-llm endpoint."""

    prompt: str = Field(
        ...,
        min_length=1,
        max_length=1000,
        description="Short prompt to test Groq LLM connectivity.",
    )

    @field_validator("prompt")
    @classmethod
    def validate_non_empty_prompt(cls, value: str) -> str:
        """Ensure the prompt contains non-whitespace characters."""
        stripped = value.strip()
        if not stripped:
            raise ValueError("Prompt must not be empty or whitespace only.")
        return stripped


class LLMTestResponse(BaseModel):
    """Response payload returned by POST /api/test-llm."""

    model: str
    response: str
