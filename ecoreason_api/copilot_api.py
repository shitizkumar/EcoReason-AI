from fastapi import APIRouter, HTTPException, Request

from ecoreason_api.copilot_contracts import ChatRequest, ChatResult
from ecoreason_api.copilot_routing import TOOL_NAMES
from ecoreason_api.knowledge import KnowledgeQuery, KnowledgeResult, KnowledgeUnavailable

router = APIRouter(prefix="/api/v1", tags=["agricultural copilot"])


@router.get("/copilot/capabilities")
def capabilities(request: Request) -> dict:
    settings = request.app.state.settings
    return {
        "languages": ["en", "hi"],
        "tools": list(TOOL_NAMES),
        "maximum_tools_per_turn": settings.copilot_max_tools,
        "turn_timeout_seconds": settings.copilot_timeout_seconds,
        "session_ttl_seconds": settings.copilot_session_ttl_seconds,
        "session_storage": "ephemeral_local_turn_metadata",
        "hosted_provider": settings.copilot_provider,
        "hosted_configuration": request.app.state.hosted_router.availability(),
        "synthesis": "deterministic",
        "knowledge_available": request.app.state.knowledge is not None,
        "semantic_model_configured": bool(settings.knowledge_model_path),
    }


@router.post("/copilot/chat")
async def chat(request: Request, payload: ChatRequest) -> ChatResult:
    return await request.app.state.copilot.chat(payload)


@router.post("/knowledge/search")
def knowledge(request: Request, payload: KnowledgeQuery) -> KnowledgeResult:
    service = request.app.state.knowledge
    if service is not None:
        try:
            return service.search(payload)
        except KnowledgeUnavailable:
            pass
    raise HTTPException(503, "Local knowledge retrieval is unavailable.")
