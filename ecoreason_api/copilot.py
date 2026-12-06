import asyncio
import secrets
import time
from dataclasses import dataclass
from urllib.parse import urlsplit

from fastapi import HTTPException

from ecoreason_api.copilot_contracts import ChatRequest, ChatResult, CopilotCitation, Language, ToolName, ToolRun
from ecoreason_api.copilot_routing import FOLLOWUP, HostedRouter, language_for, route_intent
from ecoreason_api.copilot_tools import PROVENANCE, CopilotTools
from ecoreason_api.knowledge import TRUSTED_SUFFIXES, tokenize
from ecoreason_api.providers import LocalTTLCache
from ecoreason_api.settings import Settings
from ecoreason_api.upstream import UpstreamFailure

EVIDENCE_DOMAINS = (*TRUSTED_SUFFIXES, "open-meteo.com", "nasa.gov", "planetarycomputer.microsoft.com")
LABELS = {
    "crop": ("Crop suitability", "फसल उपयुक्तता"),
    "soil": ("Soil health", "मिट्टी की स्थिति"),
    "climate": ("Climate screening", "जलवायु जांच"),
    "disease": ("Image screening", "फोटो से रोग जांच"),
    "market": ("Market analysis", "मंडी विश्लेषण"),
    "satellite": ("Satellite analysis", "उपग्रह विश्लेषण"),
    "twin": ("Farm history", "खेत का इतिहास"),
    "simulate": ("Scenario comparison", "परिदृश्य तुलना"),
    "optimize": ("Crop optimization", "फसल विकल्पों की रैंकिंग"),
    "ecoscore": ("EcoScore", "इकोस्कोर"),
    "knowledge": ("Knowledge search", "कृषि संदर्भ खोज"),
}
STATUS_TEXT = {
    "completed": ("Result available.", "परिणाम उपलब्ध है।"),
    "unavailable": ("The service or source was unavailable.", "सेवा या स्रोत उपलब्ध नहीं था।"),
    "insufficient_evidence": ("There is insufficient evidence for a result.", "पर्याप्त प्रमाण उपलब्ध नहीं हैं।"),
    "needs_input": ("Supply the required structured inputs to run this tool.", "इस जांच के लिए आवश्यक जानकारी दें।"),
    "consent_required": ("External access requires consent.", "बाहरी सेवा के लिए सहमति ज़रूरी है।"),
    "timeout": ("The tool exceeded its time limit.", "जांच तय समय के भीतर पूरी नहीं हुई।"),
    "failed": ("The tool could not complete the request.", "जांच पूरी नहीं हो सकी।"),
}


@dataclass(frozen=True)
class SessionState:
    turn: int
    language: Language
    tools: tuple[ToolName, ...]


def _approved_citation(candidate: dict, tool: ToolName) -> CopilotCitation | None:
    try:
        url = candidate.get("url")
        title = candidate.get("title")
        if not isinstance(url, str) or not isinstance(title, str) or len(url) > 500 or len(title) > 180:
            return None
        href = urlsplit(url)
        host = href.hostname or ""
        if (href.scheme != "https" or href.netloc != host or href.query
                or not any(host == domain or host.endswith("." + domain) for domain in EVIDENCE_DOMAINS)):
            return None
        return CopilotCitation(
            tool=tool, title=title, url=url, document_id=candidate.get("document_id"), chunk_id=candidate.get("chunk_id"),
        )
    except (TypeError, ValueError):
        return None


def collect_citations(runs: list[ToolRun]) -> list[CopilotCitation]:
    citations = {}
    for run in runs:
        data = run.data or {}
        candidates = []
        for field in ("evidence", "passages"):
            value = data.get(field)
            if isinstance(value, list):
                candidates.extend(value[:10])
            elif isinstance(value, dict):
                candidates.append(value)
        if run.tool == "crop":
            for item in data.get("recommendations", [])[:5]:
                candidates.extend(item.get("evidence", [])[:8])
        if run.tool == "satellite" and isinstance(data.get("source_url"), str):
            candidates.append({"url": data["source_url"], "title": "Sentinel-2 scene catalog"})
        for item in candidates:
            if isinstance(item, dict):
                citation = _approved_citation(item, run.tool)
                if citation:
                    citations.setdefault((citation.url, citation.chunk_id), citation)
    return list(citations.values())[:15]


def _describe(run: ToolRun, language: Language) -> str:
    i = int(language == "hi")
    name = LABELS[run.tool][i]
    data = run.data or {}
    if run.status == "completed" and run.tool == "knowledge":
        count = len(data.get("passages", []))
        return (f"{name}. {count} संदर्भ अनुच्छेद मिले।" if i else
                f"{name}. Retrieved {count} source passages.")
    if run.status == "completed" and run.tool in ("soil", "ecoscore") and isinstance(data.get("score"), (int, float)):
        score = data["score"]
        return (f"{name}. जांच स्कोर {score:g}/100 है।" if i else f"{name}. Screening score is {score:g}/100.")
    if run.status == "completed" and run.tool == "crop":
        count = len(data.get("recommendations", []))
        return (f"{name}. {count} स्थानीय फसल विकल्प मिले।" if i else f"{name}. Found {count} regional crop options.")
    if run.status == "completed" and run.tool in ("simulate", "optimize"):
        count = len(data.get("scenarios", data.get("alternatives", [])))
        return (f"{name}. {count} विकल्पों का आकलन किया गया।" if i else f"{name}. Evaluated {count} alternatives.")
    return f"{name}. {STATUS_TEXT[run.status][i]}"


class Copilot:
    def __init__(self, tools: CopilotTools, router: HostedRouter, settings: Settings):
        self._tools, self._router, self._settings = tools, router, settings
        cache_settings = settings.model_copy(update={
            "cache_max_entries": settings.copilot_max_sessions,
            "cache_ttl_seconds": settings.copilot_session_ttl_seconds,
        })
        self._sessions = LocalTTLCache[SessionState](cache_settings)
        self._busy: set[str] = set()

    async def chat(self, request: ChatRequest) -> ChatResult:
        session_id = request.session_id or secrets.token_urlsafe(32)
        prior = self._sessions.get(session_id) if request.session_id else None
        if request.session_id and prior is None:
            raise HTTPException(404, "Copilot session was not found or has expired.")
        if session_id in self._busy:
            raise HTTPException(409, "This copilot session is processing another turn.")
        self._busy.add(session_id)
        try:
            return await self._chat(request, session_id, prior)
        finally:
            self._busy.discard(session_id)

    async def _chat(self, request: ChatRequest, session_id: str, prior: SessionState | None) -> ChatResult:
        started = time.perf_counter()
        deadline = time.monotonic() + self._settings.copilot_timeout_seconds
        selected = list(dict.fromkeys(request.requested_tools)) or route_intent(request.message)
        routing = "explicit" if request.requested_tools else "deterministic"
        language = language_for(request.message, request.language)
        if not selected and prior and set(tokenize(request.message)) & FOLLOWUP:
            selected = list(prior.tools)
            routing = "session"
            language = request.language or prior.language
        availability = self._router.availability()
        provider_status = availability if availability != "configured_unverified" else "not_needed"
        if not selected and availability == "configured_unverified":
            if request.consent.hosted_routing:
                try:
                    async with asyncio.timeout(min(self._settings.provider_timeout_seconds, max(0, deadline - time.monotonic()))):
                        selected = [await self._router.choose(request.message)]
                    routing, provider_status = "hosted", "completed"
                except TimeoutError:
                    provider_status = "timeout"
                except UpstreamFailure as exc:
                    provider_status = exc.code if exc.code in ("rate_limited", "invalid_output", "timeout") else "unavailable"
            else:
                provider_status = "consent_required"
        selected = selected or ["knowledge"]
        limit = self._settings.copilot_max_tools
        skipped = selected[limit:]
        runs = []
        for index, tool in enumerate(selected[:limit]):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                skipped = selected[index:]
                break
            tool_start = time.perf_counter()
            try:
                async with asyncio.timeout(min(remaining, self._settings.copilot_tool_timeout_seconds)):
                    runs.append(await self._tools.execute(tool, request.arguments.get(tool, {}), request.consent, request.message))
            except TimeoutError:
                runs.append(ToolRun(
                    tool=tool, status="timeout", provenance=PROVENANCE[tool],
                    latency_ms=round((time.perf_counter() - tool_start) * 1000, 2),
                ))
        answer = "\n".join(_describe(run, language) for run in runs)
        if skipped:
            note = "समय या कार्य सीमा के कारण कुछ जांचें नहीं चलीं।" if language == "hi" else "Some tools were skipped because the run budget was reached."
            answer = "\n".join(filter(None, (answer, note)))
        completed = sum(run.status == "completed" for run in runs)
        turn = prior.turn + 1 if prior else 1
        self._sessions.put(session_id, SessionState(turn, language, tuple(selected[:limit])))
        return ChatResult(
            session_id=session_id, turn=turn, language=language, answer=answer,
            routing=routing, provider_status=provider_status, provider_model=self._settings.copilot_model or None,
            executed_tools=runs, skipped_tools=skipped, citations=collect_citations(runs),
            uncertainty="insufficient_evidence" if completed == 0 else "partial" if completed < len(runs) or skipped else "screening_only",
            processing_latency_ms=round((time.perf_counter() - started) * 1000, 2),
        )
