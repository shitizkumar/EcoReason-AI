from datetime import date as Date, datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, Field, model_validator

from ecoreason_api.climate import WeatherDay, india_today
from ecoreason_api.farms import Coordinates, FarmContract, Label, Season, SoilSample
from ecoreason_api.geometries import Boundary, BoundaryMetrics

IndexName = Literal["NDVI", "NDMI", "EVI"]
Band = Literal["blue", "red", "nir", "swir", "scl"]
SPECTRAL_BANDS = ("blue", "red", "nir", "swir")
SENTINEL_BANDS = {"blue": ("B02", 10), "red": ("B04", 10), "nir": ("B08", 10), "swir": ("B11", 20), "scl": ("SCL", 20)}
Box = Annotated[list[float], Field(min_length=4, max_length=4)]


def valid_bbox(values: list[float]) -> bool:
    west, south, east, north = values
    return (
        -180 <= west < east <= 180 and -90 <= south < north <= 90
        and east - west <= 3 and north - south <= 3
    )


class SceneRequest(FarmContract):
    bbox: Box | None = None
    coordinates: Coordinates | None = None
    boundary: Boundary | None = None
    farm_id: UUID | None = None
    start: Date = Field(strict=False)
    end: Date = Field(strict=False)
    max_cloud_percent: float = Field(default=30, ge=0, le=100)
    limit: int = Field(default=10, ge=1, le=20)
    consent_to_catalog: bool = False

    @model_validator(mode="after")
    def validate_search(self) -> "SceneRequest":
        if sum(value is not None for value in (self.bbox, self.coordinates, self.boundary, self.farm_id)) != 1:
            raise ValueError("Provide exactly one search region.")
        if self.bbox is not None and not valid_bbox(self.bbox):
            raise ValueError("Search bounds must be ordered, valid and no wider than three degrees.")
        if not Date(2015, 6, 23) <= self.start <= self.end <= india_today() or (self.end - self.start).days > 365:
            raise ValueError("Search requires a valid Sentinel acquisition window no longer than 366 days.")
        return self


class SceneQuery(FarmContract):
    bbox: Box
    start: Date = Field(strict=False)
    end: Date = Field(strict=False)
    max_cloud_percent: float
    limit: int


class Scene(FarmContract):
    id: str
    acquired_at: AwareDatetime = Field(strict=False)
    bbox: Box
    cloud_percent: float = Field(ge=0, le=100)
    processing_level: Literal["L2A"] = "L2A"
    platform: str | None = None
    available_bands: dict[str, int]


class SceneResult(FarmContract):
    status: Literal["available", "no_data", "unavailable", "consent_required", "disabled", "rate_limited", "access_restricted"]
    provider: str
    source_url: str | None = None
    retrieved_at: datetime | None = None
    scenes: list[Scene] = Field(default_factory=list)
    limitation: str = "Metadata from a bounded catalog page. Cloud percentage is scene-wide."


class Calibration(FarmContract):
    scale: float = Field(gt=0, le=1)
    offset: float = Field(ge=-5, le=5)
    nodata: float | None = None


class SpectralCalibration(FarmContract):
    blue: Calibration
    red: Calibration
    nir: Calibration
    swir: Calibration


class Observation(FarmContract):
    date: Date = Field(strict=False)
    scene_id: Label
    source: Label
    radiometry: Label
    sensor: Literal["Sentinel-2 MSI"] = "Sentinel-2 MSI"
    processing_level: Literal["L2A"] = "L2A"
    calibration: SpectralCalibration


class GeoContext(FarmContract):
    farm_id: UUID | None = None
    boundary: Boundary | None = None
    crop: Label | None = None
    state: Label | None = None
    district: Label | None = None
    season: Season | None = None
    irrigation_available: bool | None = None
    soil: SoilSample | None = None
    annual_rainfall_mm: float | None = Field(default=None, ge=0)
    recent_weather: list[WeatherDay] = Field(default_factory=list, max_length=7)
    weather_source: Label | None = None

    @model_validator(mode="after")
    def validate_context(self) -> "GeoContext":
        if self.boundary is None and self.farm_id is None:
            raise ValueError("Provide a boundary or farm ID.")
        dates = {day.day for day in self.recent_weather}
        if dates and (not self.weather_source or len(dates) != len(self.recent_weather) or max(dates) >= india_today()):
            raise ValueError("Recent weather requires a source and distinct completed dates.")
        return self


class AnalyzeRequest(GeoContext):
    observation: Observation
    overlay_index: IndexName | None = None


class SatelliteAnalysisRequest(GeoContext):
    scene_id: Label | None = None
    start: Date | None = Field(default=None, strict=False)
    end: Date | None = Field(default=None, strict=False)
    max_cloud_percent: float = Field(default=35, ge=0, le=100)
    consent_to_catalog: bool = False
    overlay_index: IndexName | None = None

    @model_validator(mode="after")
    def validate_dates(self) -> "SatelliteAnalysisRequest":
        if (self.start is None) != (self.end is None):
            raise ValueError("Supply both dates or neither.")
        if self.start and self.end and (
            not Date(2015, 6, 23) <= self.start <= self.end <= india_today()
            or (self.end - self.start).days > 365
        ):
            raise ValueError("Invalid Sentinel-2 date window.")
        return self


class CompareRequest(GeoContext):
    before: Observation
    after: Observation

    @model_validator(mode="after")
    def validate_order(self) -> "CompareRequest":
        if self.before.date >= self.after.date or self.before.scene_id == self.after.scene_id:
            raise ValueError("Comparison requires distinct scenes in chronological order.")
        return self


class SatelliteCompareRequest(GeoContext):
    before_scene_id: Label
    after_scene_id: Label
    consent_to_catalog: bool = False

    @model_validator(mode="after")
    def validate_scenes(self) -> "SatelliteCompareRequest":
        if self.before_scene_id == self.after_scene_id:
            raise ValueError("Comparison requires two different scenes.")
        return self


class RasterGrid(FarmContract):
    crs: str
    transform: list[float]
    bounds: Box
    width: int
    height: int


class IndexStats(FarmContract):
    minimum: float | None = None
    maximum: float | None = None
    mean: float | None = None
    median: float | None = None
    stddev: float | None = None
    p10: float | None = None
    p90: float | None = None
    valid_pixels: int
    invalid_pixels: int
    coverage_percent: float


class PixelMasks(FarmContract):
    valid_base64: str
    invalid_base64: str
    encoding: str = "base64 packbits, row-major, most significant bit first, final-byte zero padding"


class Overlay(FarmContract):
    index: IndexName
    png_base64: str
    grid: RasterGrid
    display_range: tuple[float, float] = (-1, 1)


class IndexAssessment(FarmContract):
    status: Literal["calculated", "no_valid_pixels"]
    observation: Observation
    data_basis: Literal["user_supplied_satellite_reflectance", "provider_satellite_reflectance"] = "user_supplied_satellite_reflectance"
    boundary: BoundaryMetrics
    grid: RasterGrid
    source_band_grids: dict[str, tuple[int, float, float]]
    farm_pixels: int
    cloud_mask: Literal["sentinel2_scl", "unavailable"]
    indices: dict[IndexName, IndexStats]
    masks: dict[IndexName, PixelMasks]
    screening_category: str | None
    overlay: Overlay | None = None
    context: list[str]
    limitations: list[str]


class SatelliteRun(FarmContract):
    status: Literal["processed", "unavailable", "consent_required", "no_data", "rate_limited", "access_restricted"]
    detail: str | None = None
    provider: str = "planetary_computer"
    retrieved_bytes: int = 0
    remote_object_bytes: int = 0
    cache_hits: int = 0
    elapsed_ms: float | None = None


class SatelliteAnalysis(SatelliteRun):
    result: IndexAssessment | None = None


class IndexComparison(FarmContract):
    status: Literal["compared", "partially_compared", "incompatible", "insufficient_coverage"]
    before: Observation
    after: Observation
    spatially_compatible: bool
    before_grid: RasterGrid
    after_grid: RasterGrid
    before_indices: dict[IndexName, IndexStats]
    after_indices: dict[IndexName, IndexStats]
    common_coverage_percent: dict[IndexName, float]
    mean_change_on_common_pixels: dict[IndexName, float]
    absolute_mean_change_on_common_pixels: dict[IndexName, float]
    context: list[str]
    limitations: list[str]


class SatelliteComparison(SatelliteRun):
    result: IndexComparison | None = None
