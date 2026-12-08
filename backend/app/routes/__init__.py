"""API route exports for IntelliDesk AI."""

from app.routes.approvals import router as approvals_router
from app.routes.assistant import router as assistant_router
from app.routes.classification import router as classification_router
from app.routes.escalation import router as escalation_router
from app.routes.feedback import router as feedback_router
from app.routes.llm_test import router as llm_test_router
from app.routes.retrieval import router as retrieval_router
from app.routes.service_request import router as service_request_router
from app.routes.troubleshooting import router as troubleshooting_router

__all__ = [
    "approvals_router",
    "assistant_router",
    "classification_router",
    "escalation_router",
    "feedback_router",
    "llm_test_router",
    "retrieval_router",
    "service_request_router",
    "troubleshooting_router",
]
