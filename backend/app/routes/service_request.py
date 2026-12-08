"""Route for processing grounded IT service requests."""

from fastapi import APIRouter, Depends, HTTPException

from app.agents.retrieval_agent import (
    RetrievalAgent,
    RetrievalError,
    get_retrieval_agent,
)
from app.agents.service_request_agent import (
    ServiceRequestAgent,
    ServiceRequestError,
    get_service_request_agent,
)
from app.schemas.service_request import ServiceRequestPayload, ServiceRequestResponse
from app.services.chroma_service import ChromaServiceError
from app.services.embedding_service import EmbeddingServiceError
from app.services.groq_service import GroqServiceError

router = APIRouter(prefix="/api", tags=["Service Request"])


@router.post("/service-request", response_model=ServiceRequestResponse)
def handle_service_request(
    payload: ServiceRequestPayload,
    retrieval_agent: RetrievalAgent = Depends(get_retrieval_agent),
    service_request_agent: ServiceRequestAgent = Depends(get_service_request_agent),
) -> ServiceRequestResponse:
    """Retrieve company procedures and guide an employee through a service request."""
    try:
        retrieval_response = retrieval_agent.retrieve(
            payload.query,
            top_k=payload.top_k,
            relevance_threshold=payload.relevance_threshold,
            generate_answer=False,
        )
        return service_request_agent.process_service_request(
            payload.query,
            retrieval_response,
        )
    except (
        ServiceRequestError,
        RetrievalError,
        EmbeddingServiceError,
        ChromaServiceError,
        GroqServiceError,
    ) as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
