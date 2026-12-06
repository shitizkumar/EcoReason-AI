import asyncio
import time
from dataclasses import dataclass
from datetime import UTC, timedelta
from xml.etree import ElementTree

from starlette.concurrency import run_in_threadpool

from ecoreason_api.climate import india_today
from ecoreason_api.geo_contracts import (
    SENTINEL_BANDS, AnalyzeRequest, Calibration, CompareRequest, Observation, SatelliteAnalysis,
    SatelliteAnalysisRequest, SatelliteCompareRequest, SatelliteComparison, Scene, SceneQuery,
    SpectralCalibration,
)
from ecoreason_api.geometries import BoundaryMetrics, GeoError
from ecoreason_api.providers import CachedProvider, ProviderUnavailable
from ecoreason_api.satellite import COLLECTION, SAFE_ID, _parse_scene
from ecoreason_api.satellite_assets import BLOCK_BYTES, AssetClient, RangeFile, TransferBudget, approved_asset
from ecoreason_api.settings import Settings
from ecoreason_api.upstream import UpstreamFailure, UpstreamJSON

ITEM_ROOT = f"https://planetarycomputer.microsoft.com/api/stac/v1/collections/{COLLECTION}/items"
BAND_IDS = {"blue": "1", "red": "3", "nir": "7", "swir": "11"}


@dataclass(frozen=True)
class SceneAssets:
    scene: Scene
    baseline: str
    metadata: str
    bands: dict[str, str]


class PlanetaryItemProvider:
    def __init__(self, http: UpstreamJSON):
        self._http = http

    async def fetch(self, key: str) -> SceneAssets:
        if not SAFE_ID.fullmatch(key):
            raise UpstreamFailure("invalid_output", "Invalid Planetary Computer scene ID.")
        item = await self._http.get(f"{ITEM_ROOT}/{key}", {})
        try:
            scene = _parse_scene(item)
            baseline = item["properties"]["s2:processing_baseline"]
            if scene.id != key or not SAFE_ID.fullmatch(baseline):
                raise ValueError("Scene identity mismatch.")
            assets = item["assets"]
            metadata = assets["product-metadata"]["href"]
            bands = {name: assets[code]["href"] for name, (code, _) in SENTINEL_BANDS.items()}
            if not approved_asset(metadata) or not metadata.endswith("/MTD_MSIL2A.xml"):
                raise ValueError("Invalid product metadata location.")
            for name, href in bands.items():
                code = SENTINEL_BANDS[name][0]
                if not approved_asset(href) or f"_{code}_" not in href.rsplit("/", 1)[-1] or not href.endswith(".tif"):
                    raise ValueError("Invalid band location.")
        except (AttributeError, KeyError, TypeError, ValueError):
            raise UpstreamFailure("invalid_output", "Scene is missing approved band or calibration assets.") from None
        return SceneAssets(scene, baseline, metadata, bands)


def parse_calibration(xml: bytes, baseline: str) -> SpectralCalibration:
    try:
        text = xml.decode("utf-8-sig")
        if "<!DOCTYPE" in text.upper() or "<!ENTITY" in text.upper():
            raise ValueError("Unsupported XML declarations.")
        root = ElementTree.fromstring(text)
        quantification, offsets = None, {}
        for node in root.iter():
            tag = node.tag.rsplit("}", 1)[-1]
            if tag == "BOA_QUANTIFICATION_VALUE":
                quantification = float(node.text)
            elif tag == "BOA_ADD_OFFSET":
                offsets[node.attrib["band_id"]] = float(node.text)
        if quantification is None or not 1 <= quantification <= 1_000_000:
            raise ValueError("Invalid BOA quantification value.")
        require_offsets = int(baseline.split(".")[0]) >= 4
        return SpectralCalibration(**{
            name: Calibration(
                scale=1 / quantification, offset=(offsets[band_id] if require_offsets else offsets.get(band_id, 0)) / quantification,
                nodata=0,
            )
            for name, band_id in BAND_IDS.items()
        })
    except (ElementTree.ParseError, KeyError, TypeError, ValueError, OverflowError):
        raise UpstreamFailure("invalid_output", "Sentinel-2 BOA calibration metadata could not be verified.") from None


class PlanetaryImagery:
    def __init__(self, http: UpstreamJSON, assets: AssetClient, scenes, settings: Settings):
        self._assets = assets
        self._scenes = scenes
        self._settings = settings
        self._items = CachedProvider(PlanetaryItemProvider(http), settings)
        self._slots = asyncio.Semaphore(settings.geo_concurrency)

    async def analyze(
        self, request: SatelliteAnalysisRequest, boundary: BoundaryMetrics, notes: list[str],
    ) -> SatelliteAnalysis:
        if self._slots.locked():
            return SatelliteAnalysis(status="rate_limited", detail="Satellite raster processing is busy.")
        async with self._slots:
            return await self._analyze(request, boundary, notes)

    async def _analyze(
        self, request: SatelliteAnalysisRequest, boundary: BoundaryMetrics, notes: list[str],
    ) -> SatelliteAnalysis:
        started = time.monotonic()
        budget = TransferBudget(started + self._settings.geo_processing_timeout_seconds, 16_777_216)
        scene_id = request.scene_id
        try:
            if scene_id is None:
                end = request.end or india_today()
                query = SceneQuery(
                    bbox=boundary.bbox, start=request.start or end - timedelta(days=30), end=end,
                    max_cloud_percent=request.max_cloud_percent, limit=12,
                )
                result = await self._scenes.fetch(query.model_dump_json())
                scene_id = next((scene.id for scene in result.scenes if _covers(scene.bbox, boundary.bbox)
                                 and len(scene.available_bands) == len(SENTINEL_BANDS)), None)
                if scene_id is None:
                    return SatelliteAnalysis(status="no_data", detail="No complete single scene in the returned catalog page covers the farm.")
            scene = await self._items.fetch(scene_id)
            if not _covers(scene.scene.bbox, boundary.bbox):
                return SatelliteAnalysis(status="no_data", detail="The selected scene does not cover the farm.")
            acquisition = scene.scene.acquired_at.astimezone(UTC).date()
            if (scene.scene.cloud_percent > request.max_cloud_percent
                    or request.start and request.end and not request.start <= acquisition <= request.end):
                return SatelliteAnalysis(status="no_data", detail="The selected scene falls outside the date or cloud filter.")
            observation = await self._observation(scene, budget)
            analysis = AnalyzeRequest(
                **request.model_dump(include=set(AnalyzeRequest.model_fields) - {"observation"}),
                observation=observation,
            )
            result = await run_in_threadpool(self._build_analysis, analysis, scene, boundary, notes, budget)
        except ProviderUnavailable as exc:
            return SatelliteAnalysis(status=_failure_status(exc), detail=str(exc), **_transfer_metrics(budget, started))
        return SatelliteAnalysis(status="processed", result=result, **_transfer_metrics(budget, started))

    async def _observation(self, scene: SceneAssets, budget: TransferBudget) -> Observation:
        xml, size = await self._assets.fetch_range(scene.metadata, 0, budget)
        if size > 262_144:
            raise UpstreamFailure("invalid_output", "Satellite calibration metadata is too large.")
        if size > BLOCK_BYTES:
            remaining, _ = await self._assets.fetch_range(scene.metadata, BLOCK_BYTES, budget)
            xml += remaining
        return Observation(
            date=scene.scene.acquired_at.astimezone(UTC).date(), scene_id=scene.scene.id,
            source="Microsoft Planetary Computer, Sentinel-2 L2A", radiometry=f"Sentinel-2 BOA PB {scene.baseline}",
            calibration=parse_calibration(xml, scene.baseline),
        )

    async def compare(
        self, request: SatelliteCompareRequest, boundary: BoundaryMetrics, notes: list[str],
    ) -> SatelliteComparison:
        if self._slots.locked():
            return SatelliteComparison(status="rate_limited", detail="Satellite raster processing is busy.")
        async with self._slots:
            started = time.monotonic()
            budget = TransferBudget(started + self._settings.geo_processing_timeout_seconds, 16_777_216)
            try:
                before_scene = await self._items.fetch(request.before_scene_id)
                after_scene = await self._items.fetch(request.after_scene_id)
                if not all(_covers(item.scene.bbox, boundary.bbox) for item in (before_scene, after_scene)):
                    return SatelliteComparison(status="no_data", detail="Both scenes must cover the farm.")
                if before_scene.scene.acquired_at.astimezone(UTC).date() >= after_scene.scene.acquired_at.astimezone(UTC).date():
                    raise GeoError(422, "Scene acquisition dates must be in chronological order and on distinct UTC dates.")
                before = await self._observation(before_scene, budget)
                after = await self._observation(after_scene, budget)
                analysis = CompareRequest(
                    **request.model_dump(include=set(CompareRequest.model_fields) - {"before", "after"}),
                    before=before, after=after,
                )
                result = await run_in_threadpool(
                    self._build_comparison, analysis, before_scene, after_scene, boundary, notes, budget,
                )
            except ProviderUnavailable as exc:
                return SatelliteComparison(status=_failure_status(exc), detail=str(exc), **_transfer_metrics(budget, started))
            return SatelliteComparison(status="processed", result=result, **_transfer_metrics(budget, started))

    def _build_analysis(self, analysis, scene, boundary, notes, budget):
        from ecoreason_api.geo_analysis import build_assessment

        result = self._read_scene(analysis.observation, scene, boundary, budget)
        return build_assessment(
            analysis, result, boundary, notes, self._settings, budget.deadline, remote=True,
        )

    def _build_comparison(self, analysis, before_scene, after_scene, boundary, notes, budget):
        from ecoreason_api.geo_analysis import build_comparison

        before = self._read_scene(analysis.before, before_scene, boundary, budget)
        after = self._read_scene(analysis.after, after_scene, boundary, budget)
        return build_comparison(analysis, before, after, notes, self._settings, budget.deadline)

    def _read_scene(self, observation, scene, boundary, budget):
        import rasterio
        from rasterio.abc import FileContainer

        from ecoreason_api.geo_rasters import process_sources

        assets = self._assets

        class BandContainer(FileContainer):
            def __init__(self, name):
                self.filename = f"{name}.tif"
                self.url = scene.bands[name]

            def isfile(self, path):
                return str(path) == self.filename

            def isdir(self, path):
                return False

            def ls(self, path):
                return [self.filename]

            def rm(self, path):
                raise PermissionError("Satellite assets are read-only.")

            def mtime(self, path):
                return 0

            def size(self, path):
                with self.open(path) as handle:
                    return handle.seek(0, 2)

            def open(self, path, mode="r", **_):
                if not self.isfile(path) or mode not in ("r", "rb"):
                    raise FileNotFoundError("Only the selected scene band is available.")
                return RangeFile(self.url, assets, budget)

        def open_band(name, stack):
            container = BandContainer(name)
            return stack.enter_context(
                rasterio.open(container.filename, driver="GTiff", opener=container, sharing=False),
            )

        try:
            return process_sources(
                scene.bands, open_band, observation, boundary, self._settings, budget.deadline, remote=True,
            )
        except (GeoError, OSError):
            if budget.failure:
                raise budget.failure from None
            raise


def _covers(scene: list[float], farm: list[float]) -> bool:
    return scene[0] <= farm[0] < farm[2] <= scene[2] and scene[1] <= farm[1] < farm[3] <= scene[3]


def _failure_status(error: ProviderUnavailable) -> str:
    code = getattr(error, "code", None)
    if code == "rate_limited":
        return "rate_limited"
    if code in ("auth_rejected", "access_restricted"):
        return "access_restricted"
    return "unavailable"


def _transfer_metrics(budget: TransferBudget, started: float) -> dict:
    return {
        "retrieved_bytes": budget.transferred, "remote_object_bytes": sum(budget.objects.values()),
        "cache_hits": budget.hits, "elapsed_ms": round((time.monotonic() - started) * 1000, 2),
    }
