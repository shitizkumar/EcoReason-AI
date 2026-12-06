import base64
import binascii
import json
import time
from uuid import UUID

import httpx
from pydantic import ValidationError

from ecoreason_api.climate import ClimateRequest, assess_climate
from ecoreason_api.copilot_contracts import CopilotConsent, ToolName, ToolRun
from ecoreason_api.settings import Settings

ROUTES = {
    "crop": "/api/v1/crops/recommend",
    "soil": "/api/v1/soil/assess",
    "climate": "/api/v1/climate/assess",
    "disease": "/api/v1/disease/analyze",
    "market": "/api/v1/market/prices",
    "satellite": "/api/v1/geospatial/scenes/search",
    "simulate": "/api/v1/twin/simulate",
    "optimize": "/api/v1/optimization/crops",
    "ecoscore": "/api/v1/sustainability/assess",
    "knowledge": "/api/v1/knowledge/search",
}
PROVENANCE = {
    "crop": "Deterministic regional crop screening and catalog evidence.",
    "soil": "Submitted measurements and configured soil thresholds.",
    "climate": "Model/provider provenance or submitted observations, as reported by the climate service.",
    "disease": "Local image processing and optional hosted screening with curated sources.",
    "market": "Data.gov.in feed or explicitly supplied prices and assumptions.",
    "satellite": "Sentinel-2 L2A catalog or reported Planetary Computer imagery.",
    "twin": "Previously saved farm snapshots. Access is local-only.",
    "simulate": "Stored farm profile and user scenario assumptions.",
    "optimize": "Deterministic ranking of submitted scenarios.",
    "ecoscore": "Stored soil measurements and user management inputs.",
    "knowledge": "Indexed curated agricultural summaries and source-linked relationships.",
}
MEDIA_TYPES = {"image/jpeg", "image/png", "image/webp"}
OMIT_FIELDS = {"overlay", "masks"}


class MissingToolInput(ValueError):
    pass


def _without_rasters(data: dict) -> dict:
    clean = {key: value for key, value in data.items() if key not in OMIT_FIELDS}
    if isinstance(clean.get("result"), dict):
        clean["result"] = {key: value for key, value in clean["result"].items() if key not in OMIT_FIELDS}
    return clean


class CopilotTools:
    def __init__(self, client: httpx.AsyncClient, settings: Settings):
        self._client = client
        self._settings = settings

    async def execute(
        self, tool: ToolName, arguments: dict, consent: CopilotConsent, message: str,
    ) -> ToolRun:
        started = time.perf_counter()

        def finish(status, data=None):
            return ToolRun(
                tool=tool, status=status, data=data, provenance=PROVENANCE[tool],
                latency_ms=round((time.perf_counter() - started) * 1000, 2),
            )

        payload = arguments.copy()
        try:
            if tool == "knowledge":
                payload.setdefault("query", message)
                payload.setdefault("limit", 3)
            elif not payload:
                return finish("needs_input")
            if tool == "climate" and not consent.external_weather:
                request = ClimateRequest.model_validate(payload)
                result = assess_climate(request, None, self._settings, "External weather was not requested.")
                return finish("completed" if request.observations else "insufficient_evidence", result.model_dump(mode="json"))
            if tool == "twin":
                if payload.keys() - {"farm_id", "limit", "offset"}:
                    raise MissingToolInput("Unexpected farm history field.")
                farm_id = UUID(payload.pop("farm_id"))
                limit = payload.get("limit", 3)
                if type(limit) is not int or limit < 1:
                    raise MissingToolInput("Invalid farm history page size.")
                payload["limit"] = min(limit, 3)
                response = await self._client.get(f"/api/v1/twin/snapshots/{farm_id}", params=payload)
            elif tool == "disease":
                response = await self._disease(payload, consent)
            else:
                path = ROUTES[tool]
                if tool == "satellite":
                    if not (consent.satellite_catalog and payload.get("consent_to_catalog") is True):
                        return finish("consent_required")
                    operation = payload.pop("operation", "search")
                    if operation == "analyze":
                        path = "/api/v1/geospatial/indices/from-scene"
                    elif operation != "search":
                        raise MissingToolInput("Unknown satellite operation.")
                if tool == "market":
                    operation = payload.pop("operation", "prices")
                    if operation == "profitability":
                        path = "/api/v1/market/profitability"
                    elif operation != "prices":
                        raise MissingToolInput("Unknown market operation.")
                    elif not consent.external_market:
                        if not payload.get("supplied_prices"):
                            return finish("consent_required")
                        payload["source_mode"] = "user_provided"
                response = await self._client.post(path, json=payload)
        except (KeyError, TypeError, ValueError, ValidationError):
            return finish("needs_input")
        except httpx.HTTPError:
            return finish("failed")

        if response.status_code >= 500:
            return finish("unavailable")
        if response.status_code >= 400:
            return finish("needs_input" if response.status_code in (400, 404, 413, 415, 422) else "failed")
        try:
            data = response.json()
        except ValueError:
            return finish("failed")
        if not isinstance(data, dict):
            return finish("failed")
        if tool == "satellite":
            data = _without_rasters(data)
        if tool == "twin":
            # Bound response size while leaving the saved record unchanged.
            data = {"items": [
                {key: item.get(key) for key in ("id", "captured_at", "data_completeness", "missing_components")}
                for item in data.get("items", [])
            ], "next_offset": data.get("next_offset")}
            return finish("completed" if data["items"] else "insufficient_evidence", data)
        if data.get("status") == "consent_required" or data.get("provider_status") == "consent_required":
            return finish("consent_required", data)
        if data.get("status") in ("unavailable", "access_restricted", "rate_limited", "provider_unavailable", "disabled"):
            return finish("unavailable", data)
        if data.get("status") in ("no_data", "insufficient_data", "insufficient_evidence", "no_valid_pixels",
                                  "insufficient_image", "no_eligible_alternatives", "unsupported_region",
                                  "no_eligible_crops"):
            return finish("insufficient_evidence", data)
        if data.get("forecast_status") == "unavailable":
            return finish("insufficient_evidence" if data.get("windows") else "unavailable", data)
        return finish("completed", data)

    async def _disease(self, payload: dict, consent: CopilotConsent) -> httpx.Response:
        if payload.keys() - {"image_base64", "mime_type", "context"}:
            raise MissingToolInput("Unexpected disease input field.")
        encoded, mime = payload["image_base64"], payload["mime_type"]
        context = payload.get("context", {})
        if not isinstance(encoded, str) or not isinstance(context, dict) or mime not in MEDIA_TYPES:
            raise MissingToolInput("A typed image is required.")
        max_encoded = ((self._settings.vision_max_image_bytes + 2) // 3) * 4
        if len(encoded) > max_encoded:
            raise MissingToolInput("Encoded image exceeds the configured limit.")
        try:
            image = base64.b64decode(encoded, validate=True)
        except binascii.Error:
            raise MissingToolInput("Invalid image encoding.") from None
        if len(image) > self._settings.vision_max_image_bytes:
            raise MissingToolInput("Image exceeds the configured limit.")
        allowed = consent.hosted_image and context.get("consent_to_hosted") is True
        return await self._client.post(
            ROUTES["disease"], files={"image": ("crop-image", image, mime)},
            data={"context": json.dumps({**context, "consent_to_hosted": allowed})},
        )
