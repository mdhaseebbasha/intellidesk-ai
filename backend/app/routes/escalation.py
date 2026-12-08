"""Route for evaluating IT escalation criteria and creating support tickets."""

import logging
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.orm import Session

from app.agents.escalation_agent import (
    EscalationAgent,
    EscalationError,
    get_escalation_agent,
)
from app.database import get_db
from app.schemas.escalation import EscalationRequest, EscalationResponse
from app.services import EmailService, get_email_service, notify_it_team_for_ticket
from app.services.chroma_service import ChromaServiceError
from app.services.embedding_service import EmbeddingServiceError

router = APIRouter(prefix="/api", tags=["Escalation"])
logger = logging.getLogger("intellidesk.routes.escalation")


@router.post("/escalate", response_model=EscalationResponse)
def escalate_issue(
    payload: EscalationRequest,
    response: Response,
    db: Session = Depends(get_db),
    agent: EscalationAgent = Depends(get_escalation_agent),
    email_service: Optional[EmailService] = Depends(get_email_service),
) -> EscalationResponse:
    """Evaluate policy-based escalation criteria and persist an escalation ticket if needed."""
    try:
        result = agent.evaluate_and_escalate(db, payload)
        response.status_code = (
            status.HTTP_201_CREATED
            if result.ticket.ticket_status == "created"
            else status.HTTP_200_OK
        )
    except (EscalationError, ChromaServiceError, EmbeddingServiceError) as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc

    if result.ticket.ticket_status == "created" and result.ticket.database_id is not None:
        resolved_email_service = (
            email_service if isinstance(email_service, EmailService) else get_email_service()
        )
        try:
            notify_it_team_for_ticket(
                db,
                ticket_id=result.ticket.database_id,
                email_service=resolved_email_service,
                extra_attempted_steps=payload.attempted_steps,
            )
        except Exception as exc:
            logger.error(
                "Post-commit IT notification failed unexpectedly for ticket '%s' (%s).",
                result.ticket.ticket_id,
                type(exc).__name__,
            )

    return result
