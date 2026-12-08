"""Feedback Agent for validating, evaluating, and persisting post-interaction feedback."""

import logging
from typing import Optional

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.database.models import Conversation, Employee, Feedback
from app.schemas.feedback import (
    FeedbackRequest,
    FeedbackResponse,
    FeedbackSummary,
    ResolutionStatus,
)

logger = logging.getLogger("intellidesk.agents.feedback")


class FeedbackError(Exception):
    """Base error raised during feedback processing."""

    def __init__(self, message: str, status_code: int = 500) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


class FeedbackNotFoundError(FeedbackError):
    """Raised when a referenced conversation or employee record does not exist."""

    def __init__(self, message: str) -> None:
        super().__init__(message=message, status_code=404)


class FeedbackAssociationError(FeedbackError):
    """Raised when employee_id does not belong to the specified conversation."""

    def __init__(self, message: str) -> None:
        super().__init__(message=message, status_code=422)


class FeedbackDatabaseError(FeedbackError):
    """Raised when persisting feedback to SQLite fails."""

    def __init__(self, message: str = "Failed to store feedback in the database.") -> None:
        super().__init__(message=message, status_code=500)


def evaluate_escalation_need(
    resolution_status: ResolutionStatus,
    rating: int,
) -> tuple[bool, Optional[str]]:
    """Determine whether feedback indicates a need for escalation follow-up."""
    if resolution_status == "unresolved":
        return True, "Issue reported as unresolved by employee."
    if resolution_status == "partially_resolved" and rating <= 2:
        return True, "Issue reported as partially resolved with a low satisfaction rating."
    return False, None


class FeedbackAgent:
    """Agent that records employee feedback accurately without altering submissions."""

    @staticmethod
    def _resolve_associations(
        db: Session,
        conversation_id: Optional[int],
        employee_id: Optional[int],
    ) -> tuple[Optional[int], Optional[int]]:
        """Validate conversation/employee references and derive employee_id when omitted."""
        resolved_conversation_id = conversation_id
        resolved_employee_id = employee_id

        if conversation_id is not None:
            conversation = db.get(Conversation, conversation_id)
            if conversation is None:
                raise FeedbackNotFoundError(
                    f"Conversation with id {conversation_id} was not found."
                )

            if employee_id is not None:
                employee = db.get(Employee, employee_id)
                if employee is None:
                    raise FeedbackNotFoundError(
                        f"Employee with id {employee_id} was not found."
                    )
                if conversation.employee_id != employee_id:
                    raise FeedbackAssociationError(
                        "Provided employee_id does not match the employee associated with this conversation."
                    )
            else:
                resolved_employee_id = conversation.employee_id

        elif employee_id is not None:
            employee = db.get(Employee, employee_id)
            if employee is None:
                raise FeedbackNotFoundError(
                    f"Employee with id {employee_id} was not found."
                )

        return resolved_conversation_id, resolved_employee_id

    def submit_feedback(
        self,
        db: Session,
        payload: FeedbackRequest,
        *,
        commit: bool = True,
    ) -> FeedbackResponse:
        """Validate associations, evaluate escalation flag, and store feedback in SQLite."""
        try:
            resolved_conversation_id, resolved_employee_id = self._resolve_associations(
                db,
                payload.conversation_id,
                payload.employee_id,
            )

            escalation_needed, escalation_reason = evaluate_escalation_need(
                payload.resolution_status,
                payload.rating,
            )

            record = Feedback(
                conversation_id=resolved_conversation_id,
                employee_id=resolved_employee_id,
                resolution_status=payload.resolution_status,
                rating=payload.rating,
                comment=payload.comment,
                escalation_needed=escalation_needed,
                escalation_reason=escalation_reason,
            )
            db.add(record)
            if commit:
                db.commit()
            else:
                db.flush()
            db.refresh(record)
        except FeedbackError:
            db.rollback()
            raise
        except SQLAlchemyError as exc:
            db.rollback()
            logger.exception("Database error while saving feedback.")
            raise FeedbackDatabaseError() from exc

        summary = FeedbackSummary.model_validate(record)

        if escalation_needed:
            confirmation_message = (
                "Thank you for your feedback. Your response has been recorded, and this "
                "interaction has been flagged for recommended escalation follow-up."
            )
            follow_up_action = (
                "Recommended for escalation follow-up (no support ticket has been created automatically)."
            )
        else:
            confirmation_message = (
                "Thank you for your feedback. Your response has been recorded."
            )
            follow_up_action = "No escalation needed; feedback recorded for quality review."

        return FeedbackResponse(
            status="recorded",
            confirmation_message=confirmation_message,
            escalation_needed=escalation_needed,
            follow_up_action=follow_up_action,
            feedback=summary,
        )


def get_feedback_agent() -> FeedbackAgent:
    """FastAPI dependency returning a FeedbackAgent instance."""
    return FeedbackAgent()
