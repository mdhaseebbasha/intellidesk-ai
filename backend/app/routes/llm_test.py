"""Temporary route for verifying Groq LLM connectivity."""

from fastapi import APIRouter, Depends, HTTPException

from app.schemas.llm import LLMTestRequest, LLMTestResponse
from app.services.groq_service import GroqService, GroqServiceError, get_groq_service

router = APIRouter(prefix="/api", tags=["LLM Test"])


@router.post("/test-llm", response_model=LLMTestResponse)
def test_llm(
    payload: LLMTestRequest,
    groq_service: GroqService = Depends(get_groq_service),
) -> LLMTestResponse:
    """Send a short test prompt to Groq and return the model response."""
    try:
        result = groq_service.generate_response(payload.prompt)
        return LLMTestResponse(model=result.model, response=result.content)
    except GroqServiceError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
