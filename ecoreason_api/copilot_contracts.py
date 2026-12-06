from typing import Any, Literal

from pydantic import Field

from ecoreason_api.farms import FarmContract

ToolName = Literal[
    "crop", "soil", "climate", "disease", "market", "satellite",
    "twin", "simulate", "optimize", "ecoscore", "knowledge",
]
Language = Literal["en", "hi"]


class CopilotConsent(FarmContract):
    external_weather: bool = False
    external_market: bool = False
    satellite_catalog: bool = False
    hosted_image: bool = False
    hosted_routing: bool = False


class ChatRequest(FarmContract):
    message: str = Field(min_length=1, max_length=1000)
    session_id: str | None = Field(default=None, min_length=43, max_length=43, pattern=r"^[A-Za-z0-9_-]+$")
    language: Language | None = None
    requested_tools: list[ToolName] = Field(default_factory=list, max_length=11)
    arguments: dict[ToolName, dict[str, Any]] = Field(default_factory=dict, max_length=11)
    consent: CopilotConsent = Field(default_factory=CopilotConsent)


class ToolRun(FarmContract):
    tool: ToolName
    status: Literal["completed", "unavailable", "insufficient_evidence", "needs_input", "consent_required", "timeout", "failed"]
    data: dict[str, Any] | None = None
    provenance: str
    latency_ms: float


class CopilotCitation(FarmContract):
    tool: ToolName
    title: str
    url: str
    document_id: str | None = None
    chunk_id: str | None = None


class ChatResult(FarmContract):
    session_id: str
    turn: int
    language: Language
    answer: str
    routing: Literal["explicit", "deterministic", "hosted", "session"]
    synthesis: Literal["deterministic"] = "deterministic"
    provider_status: Literal[
        "disabled", "missing_configuration", "not_needed", "consent_required",
        "completed", "unavailable", "invalid_output", "rate_limited", "timeout",
    ]
    provider_model: str | None = None
    executed_tools: list[ToolRun]
    skipped_tools: list[ToolName]
    citations: list[CopilotCitation]
    uncertainty: Literal["screening_only", "partial", "insufficient_evidence"]
    processing_latency_ms: float
