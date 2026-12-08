"""Route for classifying employee IT help desk queries."""

from fastapi import APIRouter, Depends, HTTPException

from app.agents.classification_agent import (
    ClassificationAgent,
    ClassificationError,
    get_classification_agent,
)
from app.schemas.classification import ClassificationRequest, ClassificationResponse
from app.services.groq_service import GroqServiceError

router = APIRouter(prefix="/api", tags=["Classification"])


@router.post("/classify", response_model=ClassificationResponse)
def classify_query(
    payload: ClassificationRequest,
    agent: ClassificationAgent = Depends(get_classification_agent),
) -> ClassificationResponse:
    """Classify an employee query into intent, category, priority, and next agent."""
    try:
        return agent.classify(payload.query)
    except (ClassificationError, GroqServiceError) as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
