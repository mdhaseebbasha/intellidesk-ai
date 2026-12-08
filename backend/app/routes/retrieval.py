"""Route for retrieving IT knowledge base guidance and generating grounded answers."""

from fastapi import APIRouter, Depends, HTTPException

from app.agents.retrieval_agent import (
    RetrievalAgent,
    RetrievalError,
    get_retrieval_agent,
)
from app.schemas.retrieval import RetrievalRequest, RetrievalResponse
from app.services.chroma_service import ChromaServiceError
from app.services.embedding_service import EmbeddingServiceError
from app.services.groq_service import GroqServiceError

router = APIRouter(prefix="/api", tags=["Retrieval"])


@router.post("/retrieve", response_model=RetrievalResponse)
def retrieve_knowledge(
    payload: RetrievalRequest,
    agent: RetrievalAgent = Depends(get_retrieval_agent),
) -> RetrievalResponse:
    """Retrieve relevant knowledge-base chunks and generate a grounded IT support answer."""
    try:
        return agent.retrieve(
            payload.query,
            classification=payload.classification,
            top_k=payload.top_k,
            relevance_threshold=payload.relevance_threshold,
        )
    except (
        RetrievalError,
        EmbeddingServiceError,
        ChromaServiceError,
        GroqServiceError,
    ) as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
