import logging
import time
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query
from pydantic import Field
from starlette.concurrency import run_in_threadpool

from ecoreason_api.farms import FarmRecord
from ecoreason_api.optimization import OptimizationRequest, OptimizationResult, optimize
from ecoreason_api.persistence import FarmRepository
from ecoreason_api.settings import Settings
from ecoreason_api.snapshots import FarmSnapshot, SnapshotPage, SnapshotRequest, build_snapshot
from ecoreason_api.soil import SoilThresholds
from ecoreason_api.sustainability import EcoPolicy, EcoScore, SustainabilityInputs, assess_sustainability
from ecoreason_api.twin import MAX_SCENARIOS, TwinRequest, TwinResult, UnsupportedFarmArea, farm_soil, simulate_farm

TWIN_WRITE_PATHS = (
    "/api/v1/twin/snapshot", "/api/v1/twin/simulate", "/api/v1/optimization/crops",
    "/api/v1/sustainability/assess",
)
LOGGER = logging.getLogger(__name__)


class FarmSimulationRequest(TwinRequest):
    farm_id: UUID = Field(strict=False)


class FarmOptimizationRequest(OptimizationRequest):
    farm_id: UUID = Field(strict=False)


class FarmSustainabilityRequest(SustainabilityInputs):
    farm_id: UUID = Field(strict=False)


def create_twin_router(
    farms: FarmRepository, settings: Settings, soil_thresholds: SoilThresholds, eco_policy: EcoPolicy,
) -> APIRouter:
    router = APIRouter(prefix="/api/v1", tags=["farm simulation"])

    def load_farm(farm_id: UUID) -> FarmRecord:
        farm = farms.get(farm_id)
        if farm is None:
            raise HTTPException(404, "Farm not found.")
        return farm

    def simulate(farm_id: UUID, request: TwinRequest) -> TwinResult:
        try:
            return simulate_farm(load_farm(farm_id), request, settings, soil_thresholds, eco_policy)
        except UnsupportedFarmArea as exc:
            raise HTTPException(422, str(exc)) from None

    async def execute(operation, *args):
        started = time.perf_counter()
        status = "failed"
        try:
            result = await run_in_threadpool(operation, *args)
            status = "completed"
            return result
        finally:
            LOGGER.info("farm_analysis", extra={
                "operation": operation.__name__, "outcome": status,
                "duration_ms": round((time.perf_counter() - started) * 1000, 2),
            })

    @router.get("/twin/capabilities")
    def capabilities() -> dict:
        return {
            "maximum_scenarios": MAX_SCENARIOS,
            "concurrent_jobs": settings.twin_concurrency,
            "maximum_body_bytes": settings.twin_max_body_bytes,
            "snapshot_history": True,
            "scenario_persistence": False,
            "provider_requests": False,
            "eco_policy": eco_policy.model_dump(),
        }

    def capture(request: SnapshotRequest) -> FarmSnapshot:
        snapshot = build_snapshot(load_farm(request.farm_id), request, settings, soil_thresholds, eco_policy)
        farms.save_snapshot(snapshot)
        return snapshot

    @router.post("/twin/snapshot", status_code=201)
    async def capture_snapshot(request: SnapshotRequest) -> FarmSnapshot:
        return await execute(capture, request)

    @router.get("/twin/snapshots/{farm_id}")
    def snapshot_history(
        farm_id: UUID, offset: Annotated[int, Query(ge=0, le=1_000_000)] = 0,
        limit: Annotated[int, Query(ge=1, le=20)] = 10,
    ) -> SnapshotPage:
        load_farm(farm_id)
        return farms.list_snapshots(farm_id, offset, limit)

    @router.post("/sustainability/assess")
    def ecoscore(request: FarmSustainabilityRequest) -> EcoScore:
        return assess_sustainability(request, farm_soil(load_farm(request.farm_id), soil_thresholds), eco_policy)

    @router.post("/twin/simulate")
    async def simulate_scenarios(request: FarmSimulationRequest) -> TwinResult:
        return await execute(simulate, request.farm_id, request)

    def optimize_farm(request: FarmOptimizationRequest) -> OptimizationResult:
        return optimize(simulate(request.farm_id, request), request)

    @router.post("/optimization/crops")
    async def optimize_scenarios(request: FarmOptimizationRequest) -> OptimizationResult:
        return await execute(optimize_farm, request)

    return router
