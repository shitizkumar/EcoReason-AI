import time

from fastapi import APIRouter, HTTPException, Request
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile
from starlette.exceptions import HTTPException as StarletteHTTPException

from ecoreason_api.disease import capabilities
from ecoreason_api.disease_contracts import DiseaseAnalysis, DiseaseCapabilities, DiseaseContext
from ecoreason_api.disease_images import ImageRejected, prepare_image
from ecoreason_api.persistence import FarmRepository
from ecoreason_api.settings import Settings

ANALYZE_PATH = "/api/v1/disease/analyze"
MAX_CONTEXT_BYTES = 12_288
MULTIPART_OVERHEAD = 16_384


def create_disease_router(settings: Settings, farms: FarmRepository) -> APIRouter:
    router = APIRouter(prefix="/api/v1/disease", tags=["crop disease"])

    @router.get("/capabilities")
    def get_capabilities() -> DiseaseCapabilities:
        return capabilities(settings)

    @router.post("/analyze", openapi_extra={"requestBody": {
        "required": True,
        "content": {"multipart/form-data": {"schema": {
            "type": "object", "required": ["image"],
            "properties": {
                "image": {"type": "string", "format": "binary"},
                "context": {
                    "type": "string",
                    "description": "Optional DiseaseContext JSON. Hosted screening requires consent_to_hosted=true.",
                    "example": '{"crop":"rice","growth_stage":"vegetative","consent_to_hosted":false}',
                },
            },
        }}},
    }})
    async def analyze(request: Request) -> DiseaseAnalysis:
        started = time.perf_counter()
        try:
            async with request.form(max_files=1, max_fields=1, max_part_size=MAX_CONTEXT_BYTES) as form:
                if set(form) - {"image", "context"}:
                    raise ImageRejected(422, "Only image and context fields are accepted.")
                upload = form.get("image")
                metadata = form.get("context", "{}")
                if not isinstance(upload, UploadFile) or not isinstance(metadata, str):
                    raise ImageRejected(422, "Provide one image and optional JSON context.")
                context = DiseaseContext.model_validate_json(metadata)
                content_type = (upload.content_type or "").split(";", 1)[0].strip().lower()
                raw = await upload.read(settings.vision_max_image_bytes + 1)
        except ValidationError:
            raise HTTPException(422, "Invalid disease context.") from None
        except ImageRejected as exc:
            raise HTTPException(exc.status_code, str(exc)) from None
        except (StarletteHTTPException, ValueError):
            raise HTTPException(400, "Malformed multipart upload.") from None
        try:
            image = await run_in_threadpool(prepare_image, raw, content_type, settings)
        except ImageRejected as exc:
            raise HTTPException(exc.status_code, str(exc)) from None
        del raw
        farm = await run_in_threadpool(farms.get, context.farm_id) if context.farm_id else None
        if context.farm_id and farm is None:
            raise HTTPException(404, "Farm not found.")
        return await request.app.state.disease.analyze(image, context, farm, started)

    return router
