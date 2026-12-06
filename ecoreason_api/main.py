from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated
from uuid import UUID

import httpx
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request

from ecoreason_api.climate import (
    ClimateAssessment, ClimateHistory, ClimateRequest, ForecastKey, HistoryRequest,
    assess_climate, india_today, summarize_history,
)
from ecoreason_api.agronomy import REGISTRY
from ecoreason_api.contracts import AssessmentInput, AssessmentResult
from ecoreason_api.copilot import Copilot
from ecoreason_api.copilot_api import router as copilot_router
from ecoreason_api.copilot_routing import HostedRouter
from ecoreason_api.copilot_tools import CopilotTools
from ecoreason_api.crops import CropAssessment, CropAssessmentInput, assess_crops
from ecoreason_api.disease import DiseaseService
from ecoreason_api.disease_api import (
    ANALYZE_PATH as DISEASE_PATH,
    MAX_CONTEXT_BYTES as DISEASE_CONTEXT_BYTES,
    MULTIPART_OVERHEAD as DISEASE_MULTIPART_OVERHEAD,
    create_disease_router,
)
from ecoreason_api.disease_knowledge import CatalogKnowledge
from ecoreason_api.farms import FarmPage, FarmProfile, FarmRecord
from ecoreason_api.geo_api import (
    ANALYZE_PATH as GEO_ANALYZE_PATH,
    COMPARE_PATH as GEO_COMPARE_PATH,
    METADATA_LIMIT as GEO_METADATA_LIMIT,
    MULTIPART_OVERHEAD as GEO_MULTIPART_OVERHEAD,
    create_geo_router,
)
from ecoreason_api.geometries import GeoError, boundary_metrics
from ecoreason_api.knowledge import KnowledgeUnavailable, create_knowledge
from ecoreason_api.market import (
    MarketFilter, MarketRequest, MarketResult, ProfitComparison, ProfitRequest,
    build_market_result, compare_profit,
)
from ecoreason_api.market_adapter import DataGovMarketProvider
from ecoreason_api.persistence import (
    FarmRepository,
    RepositoryUnavailable,
    SQLiteFarmRepository,
)
from ecoreason_api.planetary_imagery import PlanetaryImagery
from ecoreason_api.settings import Settings
from ecoreason_api.satellite import StacSceneProvider
from ecoreason_api.satellite_assets import AssetClient, AssetTokenTransport
from ecoreason_api.soil import SoilAssessment, SoilAssessmentInput, SoilThresholds, assess_soil
from ecoreason_api.sustainability import EcoPolicy
from ecoreason_api.providers import CachedProvider, ProviderUnavailable
from ecoreason_api.upstream import MarketKeyTransport, UpstreamJSON
from ecoreason_api.uploads import BoundedRequestBody
from ecoreason_api.twin_api import TWIN_WRITE_PATHS, create_twin_router
from ecoreason_api.weather_adapters import NasaPowerProvider, OpenMeteoProvider
from ecoreason_api.vision_provider import GroqVisionClassifier
from reasoning import assess
from recommender import recommend


def create_app(
    settings: Settings | None = None,
    repository: FarmRepository | None = None,
    *,
    soil_thresholds: SoilThresholds = SoilThresholds(),
    eco_policy: EcoPolicy = EcoPolicy(),
    outbound_transport: httpx.AsyncBaseTransport | None = None,
) -> FastAPI:
    settings = settings if settings is not None else Settings.from_environment()
    farms = repository if repository is not None else SQLiteFarmRepository(settings.database_path)

    @asynccontextmanager
    async def lifespan(instance: FastAPI) -> AsyncIterator[None]:
        await run_in_threadpool(farms.initialize)
        transport = outbound_transport if outbound_transport is not None else httpx.AsyncHTTPTransport(
            trust_env=False,
            limits=httpx.Limits(
                max_connections=3 * settings.provider_concurrency,
                max_keepalive_connections=3 * settings.provider_concurrency,
            ),
        )
        async with httpx.AsyncClient(
            transport=AssetTokenTransport(MarketKeyTransport(transport, settings.data_gov_api_key)),
            timeout=settings.provider_timeout_seconds,
            trust_env=False,
            follow_redirects=False,
        ) as client:
            upstream = UpstreamJSON(client, settings.provider_attempts)
            instance.state.weather = CachedProvider(OpenMeteoProvider(upstream), settings)
            instance.state.weather_history = CachedProvider(NasaPowerProvider(upstream), settings)
            instance.state.market = CachedProvider(DataGovMarketProvider(upstream), settings)
            if settings.geo_provider != "disabled":
                instance.state.satellite = CachedProvider(
                    StacSceneProvider(upstream, settings.geo_provider, settings.geo_catalog_searches_per_minute), settings,
                )
                primary_scenes = (
                    instance.state.satellite if settings.geo_provider == "planetary_computer"
                    else CachedProvider(
                        StacSceneProvider(upstream, "planetary_computer", settings.geo_catalog_searches_per_minute),
                        settings,
                    )
                )
                instance.state.imagery = PlanetaryImagery(
                    upstream, AssetClient(client, upstream, settings), primary_scenes, settings,
                )
                if settings.geo_provider == "planetary_computer" and settings.geo_copernicus_fallback:
                    instance.state.satellite_fallback = CachedProvider(
                        StacSceneProvider(upstream, "copernicus", settings.geo_catalog_searches_per_minute), settings,
                    )
            instance.state.disease = DiseaseService(
                settings, GroqVisionClassifier(upstream, settings), CatalogKnowledge(), soil_thresholds
            )
            instance.state.settings = settings
            try:
                instance.state.knowledge = await run_in_threadpool(
                    create_knowledge, settings, hybrid=settings.knowledge_hybrid_enabled,
                )
            except (KnowledgeUnavailable, OSError, ValueError):
                instance.state.knowledge = None
            instance.state.hosted_router = HostedRouter(upstream, settings)
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=instance, raise_app_exceptions=False),
                base_url="http://ecoreason.internal",
            ) as internal:
                instance.state.copilot = Copilot(
                    CopilotTools(internal, settings), instance.state.hosted_router, settings,
                )
                yield

    app = FastAPI(title="EcoReason AI", version="0.8.0", lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[origin.strip() for origin in settings.cors_origins.split(",") if origin.strip()],
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT"],
        allow_headers=["Content-Type", "Accept"],
        max_age=600,
    )
    app.add_middleware(
        BoundedRequestBody, paths=(DISEASE_PATH,),
        max_body=settings.vision_max_image_bytes + DISEASE_CONTEXT_BYTES + DISEASE_MULTIPART_OVERHEAD,
        timeout=settings.vision_upload_timeout_seconds, concurrency=settings.vision_concurrency,
    )
    app.add_middleware(
        BoundedRequestBody, paths=(GEO_ANALYZE_PATH, GEO_COMPARE_PATH),
        max_body=settings.geo_max_upload_bytes + GEO_METADATA_LIMIT + GEO_MULTIPART_OVERHEAD,
        timeout=settings.geo_upload_timeout_seconds, concurrency=settings.geo_concurrency,
    )
    app.add_middleware(
        BoundedRequestBody, paths=TWIN_WRITE_PATHS, media_type="application/json",
        max_body=settings.twin_max_body_bytes, timeout=settings.twin_body_timeout_seconds,
        concurrency=settings.twin_concurrency,
    )
    app.include_router(create_disease_router(settings, farms))
    app.include_router(create_geo_router(settings, farms, soil_thresholds))
    app.include_router(create_twin_router(farms, settings, soil_thresholds, eco_policy))
    app.add_middleware(
        BoundedRequestBody, paths=("/api/v1/copilot/chat",), media_type="application/json",
        max_body=((settings.vision_max_image_bytes + 2) // 3) * 4 + 1_048_576,
        timeout=settings.vision_upload_timeout_seconds, concurrency=settings.copilot_concurrency,
    )
    app.add_middleware(
        BoundedRequestBody, paths=("/api/v1/knowledge/search",), media_type="application/json",
        max_body=16_384, timeout=5, concurrency=4,
    )
    app.include_router(copilot_router)

    @app.exception_handler(RequestValidationError)
    async def validation_error(
        _request: Request, error: RequestValidationError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content={"detail": "Invalid request.", "error_count": len(error.errors())},
        )

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/api/v1/crops/coverage")
    def crop_coverage() -> dict:
        return {
            "catalog_version": REGISTRY.version,
            "districts": [
                {"state": entry.state, "district": entry.district, "crops": [
                    {"name": crop.name, "seasons": sorted({window.season for window in crop.windows})}
                    for crop in entry.crops
                ]}
                for entry in REGISTRY.districts
            ],
            "soil_threshold_states": ["Tamil Nadu", *REGISTRY.organic_carbon_bands],
        }

    @app.get("/ready")
    def ready() -> dict[str, str]:
        if not farms.ready():
            raise HTTPException(status_code=503, detail="Farm storage is unavailable.")
        return {"status": "ready"}

    @app.exception_handler(RepositoryUnavailable)
    async def storage_error(_request: Request, _error: RepositoryUnavailable) -> JSONResponse:
        return JSONResponse(status_code=503, content={"detail": "Farm storage is unavailable."})

    @app.exception_handler(GeoError)
    async def geospatial_error(_request: Request, error: GeoError) -> JSONResponse:
        return JSONResponse(status_code=error.status, content={"detail": str(error)})

    @app.post("/api/v1/farms", status_code=201)
    def create_farm(profile: FarmProfile) -> FarmRecord:
        if profile.boundary is not None:
            boundary_metrics(profile.boundary, settings.geo_max_area_ha)
        return farms.create(profile)

    @app.get("/api/v1/farms")
    def list_farms(
        offset: Annotated[int, Query(ge=0, le=2**63 - 1)] = 0,
        limit: Annotated[int, Query(ge=1, le=100)] = 20,
    ) -> FarmPage:
        return farms.list(offset, limit)

    @app.get("/api/v1/farms/{farm_id}")
    def get_farm(farm_id: UUID) -> FarmRecord:
        record = farms.get(farm_id)
        if record is None:
            raise HTTPException(status_code=404, detail="Farm not found.")
        return record

    @app.post("/api/v1/crops/recommend")
    def crop_recommendations(request: CropAssessmentInput) -> CropAssessment:
        return assess_crops(request, soil_thresholds)

    @app.post("/api/v1/soil/assess")
    def soil_assessment(request: SoilAssessmentInput) -> SoilAssessment:
        return assess_soil(request, soil_thresholds)

    @app.post("/api/v1/climate/assess")
    async def climate_assessment(request: ClimateRequest) -> ClimateAssessment:
        forecast = None
        detail = "Open-Meteo is disabled."
        if settings.open_meteo_enabled:
            key = ForecastKey(coordinates=request.coordinates, issued_for_day=india_today())
            try:
                forecast = await app.state.weather.fetch(key.model_dump_json())
                detail = None
            except ProviderUnavailable:
                detail = "Open-Meteo forecast is unavailable."
        return assess_climate(request, forecast, settings, detail)

    @app.post("/api/v1/climate/history")
    async def climate_history(request: HistoryRequest) -> ClimateHistory:
        series = None
        detail = "NASA POWER is disabled."
        if settings.nasa_power_enabled:
            try:
                series = await app.state.weather_history.fetch(request.model_dump_json())
                detail = None
            except ProviderUnavailable:
                detail = "NASA POWER historical data is unavailable."
        return summarize_history(request, series, detail)

    @app.post("/api/v1/market/prices")
    async def market_prices(request: MarketRequest) -> MarketResult:
        page = None
        detail = None
        if request.source_mode == "prefer_live":
            if not settings.data_gov_api_key or not settings.data_gov_api_key.get_secret_value().strip():
                detail = "Data.gov.in API credentials are not configured."
            else:
                query = MarketFilter.model_validate(request.model_dump(include=set(MarketFilter.model_fields)))
                try:
                    page = await app.state.market.fetch(query.model_dump_json())
                    if not page.prices and page.next_offset is None and request.supplied_prices:
                        page = None
                        detail = "Data.gov.in returned no matching market records."
                except ProviderUnavailable:
                    detail = "Data.gov.in market prices are unavailable."
        return build_market_result(request, page, detail)

    @app.post("/api/v1/market/profitability")
    def market_profitability(request: ProfitRequest) -> ProfitComparison:
        return compare_profit(request)

    @app.post("/api/v1/environmental/assess", response_model=AssessmentResult)
    def environmental_assessment(state: AssessmentInput) -> AssessmentResult:
        risks = assess(state)
        return AssessmentResult(
            risks=risks,
            recommendations=recommend(risks),
        )

    return app


app = create_app()
