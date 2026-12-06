from importlib.util import find_spec
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile
from starlette.exceptions import HTTPException as StarletteHTTPException

from ecoreason_api.farms import FarmRecord
from ecoreason_api.geo_contracts import (
    SENTINEL_BANDS, SPECTRAL_BANDS, AnalyzeRequest, CompareRequest, GeoContext,
    IndexAssessment, IndexComparison, SatelliteAnalysis, SatelliteAnalysisRequest,
    SatelliteCompareRequest, SatelliteComparison,
    SceneQuery, SceneRequest, SceneResult, valid_bbox,
)
from ecoreason_api.geometries import Boundary, BoundaryMetrics, GeoError, boundary_metrics
from ecoreason_api.persistence import FarmRepository
from ecoreason_api.providers import ProviderUnavailable
from ecoreason_api.satellite import STAC_ENDPOINTS
from ecoreason_api.settings import Settings
from ecoreason_api.soil import SoilThresholds
from ecoreason_api.upstream import UpstreamFailure

ANALYZE_PATH = "/api/v1/geospatial/indices/analyze"
COMPARE_PATH = "/api/v1/geospatial/indices/compare"
METADATA_LIMIT = 131_072
MULTIPART_OVERHEAD = 32_768


def _raster_form(prefixes: tuple[str, ...]) -> dict:
    bands = tuple(prefix + name for prefix in prefixes for name in (*SPECTRAL_BANDS, "scl"))
    return {"requestBody": {
        "required": True,
        "content": {"multipart/form-data": {"schema": {
            "type": "object",
            "required": ["metadata", *[prefix + name for prefix in prefixes for name in SPECTRAL_BANDS]],
            "properties": {
                "metadata": {
                    "type": "string",
                    "description": (
                        "JSON AnalyzeRequest with observation, or CompareRequest with before and after. "
                        "Provide farm_id or a GeoJSON boundary. Each observation requires date, scene_id, "
                        "source, radiometry, and blue/red/nir/swir calibration objects with scale and offset."
                    ),
                },
                **{band: {"type": "string", "format": "binary"} for band in bands},
            },
        }}},
    }}


async def _read_raster_form(
    request: Request, model: type[AnalyzeRequest] | type[CompareRequest],
    prefixes: tuple[str, ...], max_bytes: int,
) -> tuple[AnalyzeRequest | CompareRequest, dict[str, bytes]]:
    required = {prefix + name for prefix in prefixes for name in SPECTRAL_BANDS}
    allowed = required | {prefix + "scl" for prefix in prefixes} | {"metadata"}
    try:
        async with request.form(
            max_files=len(allowed) - 1, max_fields=1, max_part_size=METADATA_LIMIT,
        ) as form:
            names = [name for name, _ in form.multi_items()]
            if len(set(names)) != len(names) or set(names) - allowed:
                raise GeoError(422, "Unexpected or duplicate multipart field.")
            if not required <= set(names):
                raise GeoError(422, "Missing a required BLUE, RED, NIR or SWIR GeoTIFF.")
            raw_metadata = form.get("metadata")
            if not isinstance(raw_metadata, str):
                raise GeoError(422, "Provide raster metadata as JSON text.")
            metadata = model.model_validate_json(raw_metadata)
            files, total = {}, 0
            for field in set(names) - {"metadata"}:
                upload = form[field]
                if not isinstance(upload, UploadFile):
                    raise GeoError(422, "Provide raster bands as uploaded GeoTIFF files.")
                content_type = (upload.content_type or "").split(";", 1)[0].lower().strip()
                if content_type not in ("image/tiff", "image/geotiff", "application/geotiff", "application/octet-stream"):
                    raise GeoError(415, "Unsupported raster MIME type.")
                content = await upload.read(max_bytes - total + 1)
                total += len(content)
                if total > max_bytes:
                    raise GeoError(413, "Raster uploads exceed the combined size limit.")
                files[field] = content
            return metadata, files
    except ValidationError:
        raise GeoError(422, "Invalid raster metadata.") from None
    except GeoError:
        raise
    except (StarletteHTTPException, ValueError):
        raise GeoError(400, "Malformed raster multipart upload.") from None


def create_geo_router(settings: Settings, farms: FarmRepository, thresholds: SoilThresholds) -> APIRouter:
    router = APIRouter(prefix="/api/v1/geospatial", tags=["geospatial"])

    def lookup(farm_id: UUID | None) -> FarmRecord | None:
        if farm_id is None:
            return None
        record = farms.get(farm_id)
        if record is None:
            raise HTTPException(404, "Farm not found.")
        return record

    def resolve(context: GeoContext) -> tuple[BoundaryMetrics, list[str]]:
        from ecoreason_api.geo_analysis import contextual_notes

        farm = lookup(context.farm_id)
        boundary = context.boundary or (farm.boundary if farm else None)
        if boundary is None:
            raise GeoError(422, "Provide a boundary or attach one to the farm.")
        metrics = boundary_metrics(boundary, settings.geo_max_area_ha)
        return metrics, contextual_notes(context, farm, settings, thresholds)

    def ensure_raster_support() -> None:
        if any(find_spec(name) is None for name in ("rasterio", "numpy", "shapely", "pyproj")):
            raise GeoError(503, "Install the optional geospatial dependencies.")

    @router.get("/capabilities")
    def capabilities() -> dict:
        return {
            "geometry_available": all(find_spec(name) is not None for name in ("shapely", "pyproj")),
            "raster_available": all(find_spec(name) is not None for name in ("numpy", "rasterio", "shapely", "pyproj")),
            "catalog_provider": settings.geo_provider,
            "catalog_requires_credentials": False,
            "supported_catalogs": list(STAC_ENDPOINTS),
            "windowed_imagery_provider": "planetary_computer" if settings.geo_provider != "disabled" else None,
            "indices": ["NDVI", "NDMI", "EVI"],
            "sentinel2_bands": SENTINEL_BANDS,
            "max_upload_bytes": settings.geo_max_upload_bytes,
            "max_decoded_bytes_per_observation": settings.geo_max_decoded_bytes,
            "max_edge": settings.geo_max_edge,
            "max_pixels_per_file": settings.geo_max_pixels,
            "max_farm_area_ha": settings.geo_max_area_ha,
            "min_temporal_common_coverage_percent": settings.geo_min_common_coverage * 100,
        }

    @router.post("/boundary/validate")
    def validate_boundary(boundary: Boundary) -> BoundaryMetrics:
        return boundary_metrics(boundary, settings.geo_max_area_ha)

    @router.put("/farms/{farm_id}/boundary")
    def attach_boundary(farm_id: UUID, boundary: Boundary) -> BoundaryMetrics:
        metrics = boundary_metrics(boundary, settings.geo_max_area_ha)
        if farms.set_boundary(farm_id, boundary) is None:
            raise HTTPException(404, "Farm not found.")
        return metrics

    def search_box(request: SceneRequest) -> list[float]:
        if request.bbox is not None:
            return request.bbox
        farm = lookup(request.farm_id)
        boundary = request.boundary or (farm.boundary if farm else None)
        if boundary is not None:
            return boundary_metrics(boundary, settings.geo_max_area_ha).bbox
        point = request.coordinates or (farm.coordinates if farm else None)
        if point is None:
            raise GeoError(422, "The farm has no coordinates or boundary.")
        box = [point.longitude - .005, point.latitude - .005, point.longitude + .005, point.latitude + .005]
        if not valid_bbox(box):
            raise GeoError(422, "Provide an explicit valid search bounding box.")
        return box

    @router.post("/scenes/search")
    async def search_scenes(query: SceneRequest, request: Request) -> SceneResult:
        provider = settings.geo_provider
        source = STAC_ENDPOINTS.get(provider)
        if not query.consent_to_catalog:
            return SceneResult(status="consent_required", provider=provider, source_url=source)
        if source is None:
            return SceneResult(status="disabled", provider=provider)
        bbox = await run_in_threadpool(search_box, query)
        key = SceneQuery(
            bbox=bbox, start=query.start, end=query.end, max_cloud_percent=query.max_cloud_percent, limit=query.limit,
        )
        try:
            return await request.app.state.satellite.fetch(key.model_dump_json())
        except UpstreamFailure as exc:
            if exc.code == "auth_rejected":
                status = "access_restricted"
            elif exc.code == "rate_limited":
                status = "rate_limited"
            else:
                status = "unavailable"
        except ProviderUnavailable:
            status = "unavailable"
        fallback = getattr(request.app.state, "satellite_fallback", None)
        if fallback is not None:
            try:
                return await fallback.fetch(key.model_dump_json())
            except ProviderUnavailable:
                pass
        return SceneResult(status=status, provider=provider, source_url=source)

    @router.post("/indices/analyze", openapi_extra=_raster_form(("",)))
    async def analyze(request: Request) -> IndexAssessment:
        ensure_raster_support()
        from ecoreason_api.geo_analysis import analyze_indices

        metadata, files = await _read_raster_form(request, AnalyzeRequest, ("",), settings.geo_max_upload_bytes)
        boundary, notes = await run_in_threadpool(resolve, metadata)
        return await run_in_threadpool(analyze_indices, metadata, files, boundary, notes, settings)

    @router.post("/indices/from-scene")
    async def analyze_satellite(query: SatelliteAnalysisRequest, request: Request) -> SatelliteAnalysis:
        if not query.consent_to_catalog:
            return SatelliteAnalysis(status="consent_required")
        if settings.geo_provider == "disabled":
            return SatelliteAnalysis(status="unavailable", detail="Satellite providers are disabled.")
        ensure_raster_support()
        boundary, notes = await run_in_threadpool(resolve, query)
        return await request.app.state.imagery.analyze(query, boundary, notes)

    @router.post("/indices/compare-scenes")
    async def compare_satellite(query: SatelliteCompareRequest, request: Request) -> SatelliteComparison:
        if not query.consent_to_catalog:
            return SatelliteComparison(status="consent_required")
        if settings.geo_provider == "disabled":
            return SatelliteComparison(status="unavailable", detail="Satellite providers are disabled.")
        ensure_raster_support()
        boundary, notes = await run_in_threadpool(resolve, query)
        return await request.app.state.imagery.compare(query, boundary, notes)

    @router.post("/indices/compare", openapi_extra=_raster_form(("before_", "after_")))
    async def compare(request: Request) -> IndexComparison:
        ensure_raster_support()
        from ecoreason_api.geo_analysis import compare_indices

        metadata, files = await _read_raster_form(
            request, CompareRequest, ("before_", "after_"), settings.geo_max_upload_bytes,
        )
        boundary, notes = await run_in_threadpool(resolve, metadata)
        before = {name.removeprefix("before_"): data for name, data in files.items() if name.startswith("before_")}
        after = {name.removeprefix("after_"): data for name, data in files.items() if name.startswith("after_")}
        return await run_in_threadpool(compare_indices, metadata, before, after, boundary, notes, settings)

    return router
