"""Route for capturing and storing post-interaction employee feedback."""

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.agents.feedback_agent import (
    FeedbackAgent,
    FeedbackError,
    get_feedback_agent,
)
from app.database import get_db
from app.schemas.feedback import FeedbackRequest, FeedbackResponse

router = APIRouter(prefix="/api", tags=["Feedback"])


@router.post(
    "/feedback",
    response_model=FeedbackResponse,
    status_code=status.HTTP_201_CREATED,
)
def submit_feedback(
    payload: FeedbackRequest,
    db: Session = Depends(get_db),
    agent: FeedbackAgent = Depends(get_feedback_agent),
) -> FeedbackResponse:
    """Validate and persist employee feedback in SQLite."""
    try:
        return agent.submit_feedback(db, payload)
    except FeedbackError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
