"""Route for generating grounded step-by-step IT troubleshooting guidance."""

from fastapi import APIRouter, Depends, HTTPException

from app.agents.retrieval_agent import (
    RetrievalAgent,
    RetrievalError,
    get_retrieval_agent,
)
from app.agents.troubleshooting_agent import (
    TroubleshootingAgent,
    TroubleshootingError,
    get_troubleshooting_agent,
)
from app.schemas.troubleshooting import TroubleshootRequest, TroubleshootResponse
from app.services.chroma_service import ChromaServiceError
from app.services.embedding_service import EmbeddingServiceError
from app.services.groq_service import GroqServiceError

router = APIRouter(prefix="/api", tags=["Troubleshooting"])


@router.post("/troubleshoot", response_model=TroubleshootResponse)
def troubleshoot_issue(
    payload: TroubleshootRequest,
    retrieval_agent: RetrievalAgent = Depends(get_retrieval_agent),
    troubleshooting_agent: TroubleshootingAgent = Depends(get_troubleshooting_agent),
) -> TroubleshootResponse:
    """Retrieve relevant IT documentation and generate clear troubleshooting steps."""
    try:
        retrieval_response = retrieval_agent.retrieve(
            payload.query,
            top_k=payload.top_k,
            relevance_threshold=payload.relevance_threshold,
            generate_answer=False,
        )
        return troubleshooting_agent.generate_troubleshooting_guide(
            payload.query,
            retrieval_response,
        )
    except (
        TroubleshootingError,
        RetrievalError,
        EmbeddingServiceError,
        ChromaServiceError,
        GroqServiceError,
    ) as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
