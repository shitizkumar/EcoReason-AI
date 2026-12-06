from datetime import UTC, date, datetime
from typing import Literal
from uuid import UUID, uuid4

from pydantic import Field, model_validator

from ecoreason_api.climate import WeatherDay, WeatherSeries, india_today, screen_weather_window
from ecoreason_api.contracts import AssessmentResult
from ecoreason_api.crops import CropAssessmentInput, assess_crops
from ecoreason_api.farms import FarmContract, FarmRecord, Label, Provenance
from ecoreason_api.market import MarketPrice, Number
from ecoreason_api.settings import Settings
from ecoreason_api.soil import SoilAssessment, SoilThresholds
from ecoreason_api.sustainability import EcoPolicy, EcoScore, SustainabilityInputs, assess_sustainability
from ecoreason_api.twin import DiseaseContextReference, VegetationContext, farm_soil
from models import EnvironmentalState
from reasoning import assess
from recommender import recommend


class SourcedCrop(FarmContract):
    crop: Label
    provenance: Provenance


class SourcedWeather(FarmContract):
    days: list[WeatherDay] = Field(min_length=1, max_length=14)
    provenance: Provenance

    @model_validator(mode="after")
    def distinct_dates(self) -> "SourcedWeather":
        if len({item.day for item in self.days}) != len(self.days):
            raise ValueError("Weather dates must be distinct.")
        return self


class SourcedDisease(DiseaseContextReference):
    provenance: Provenance


class SourcedVegetation(VegetationContext):
    provenance: Provenance


class SourcedPrice(FarmContract):
    price: MarketPrice
    provenance: Provenance


class SourcedCost(FarmContract):
    cost_inr: Number
    basis: Literal["total", "per_acre", "per_ha"]
    provenance: Provenance


class AnnualRainfall(FarmContract):
    mm: float = Field(ge=0, le=20_000)
    provenance: Provenance


class SnapshotRequest(FarmContract):
    farm_id: UUID = Field(strict=False)
    current_crop: SourcedCrop | None = None
    weather_observations: SourcedWeather | None = None
    weather_forecast: SourcedWeather | None = None
    disease_observations: list[SourcedDisease] = Field(default_factory=list, max_length=12)
    vegetation_observations: list[SourcedVegetation] = Field(default_factory=list, max_length=12)
    market_prices: list[SourcedPrice] = Field(default_factory=list, max_length=12)
    cultivation_cost: SourcedCost | None = None
    annual_rainfall: AnnualRainfall | None = None
    management: SustainabilityInputs | None = None

    @model_validator(mode="after")
    def validate_observation_times(self) -> "SnapshotRequest":
        today = india_today()
        if self.weather_observations and any(day.day >= today for day in self.weather_observations.days):
            raise ValueError("Weather observations must describe completed days.")
        if self.weather_forecast and self.weather_forecast.provenance.kind not in ("estimated", "demonstration"):
            raise ValueError("Forecasts require estimated or demonstration provenance.")
        if any(item.observed_on > today for item in (*self.disease_observations, *self.vegetation_observations)):
            raise ValueError("Observation dates must not be in the future.")
        if any(entry.price.arrival_date > today for entry in self.market_prices):
            raise ValueError("Market arrivals must not be dated in the future.")
        return self


class SnapshotCoverage(FarmContract):
    present: bool
    source: str | None
    measurement_date: date | None = None
    measured_at: datetime | None = None
    age_days: int | None = None
    freshness: Literal["missing", "unknown", "current", "stale", "profile_only"]


class FarmSnapshot(FarmContract):
    id: UUID
    captured_at: datetime
    farm: FarmRecord
    supplied_context: SnapshotRequest
    soil: SoilAssessment | None
    crop_catalog_status: str | None
    climate_flags: dict[str, list[str]]
    eco_score: EcoScore | None
    environmental: AssessmentResult
    coverage: dict[str, SnapshotCoverage]
    data_completeness: float
    missing_components: list[str]
    limitations: list[str]


class SnapshotPage(FarmContract):
    items: list[FarmSnapshot]
    next_offset: int | None = None


def build_snapshot(
    farm: FarmRecord, inputs: SnapshotRequest, settings: Settings,
    thresholds: SoilThresholds, policy: EcoPolicy,
) -> FarmSnapshot:
    captured = datetime.now(UTC)
    today = india_today()
    soil = farm_soil(farm, thresholds)
    eco = assess_sustainability(inputs.management, soil, policy) if inputs.management else None
    status = None
    if inputs.current_crop and farm.season and farm.area <= 1_000_000:
        region = assess_crops(CropAssessmentInput(
            state=farm.state, district=farm.district, season=farm.season, area=farm.area,
            area_unit=farm.area_unit, irrigation_available=farm.irrigation_available,
        ), thresholds)
        crop = inputs.current_crop.crop.casefold()
        status = (
            "eligible" if any(item.crop.casefold() == crop for item in region.recommendations)
            else "unsupported_region" if region.status == "unsupported_region" else "no_eligible_window"
        )
    climate_flags = {}
    for kind, weather in (("observations", inputs.weather_observations), ("forecast", inputs.weather_forecast)):
        if weather:
            series = WeatherSeries(
                kind="forecast" if kind == "forecast" else "user_observations",
                source=weather.provenance.source, timezone="Asia/Kolkata",
                days=sorted(weather.days, key=lambda item: item.day),
            )
            window = screen_weather_window(series, settings, inputs.current_crop.crop if inputs.current_crop else None)
            climate_flags[kind] = [item.indicator for item in window.indicators if item.status == "flagged"]

    risks = assess(EnvironmentalState(
        organic_carbon=farm.soil.organic_carbon_percent if farm.soil else None,
        rainfall_mm=inputs.annual_rainfall.mm if inputs.annual_rainfall else None,
    ))

    def coverage(
        present: bool, provenance: Provenance | None, freshest_days: int,
        day: date | None = None, profile: bool = False,
    ) -> SnapshotCoverage:
        if not present:
            return SnapshotCoverage(present=False, source=None, freshness="missing")
        timestamp = provenance.observed_at if provenance else None
        measured = day or (timestamp.date() if timestamp else None)
        age = (today - measured).days if measured else None
        freshness = (
            "profile_only" if profile else "unknown" if age is None or age < 0
            else "current" if age <= freshest_days else "stale"
        )
        return SnapshotCoverage(
            present=True, source=provenance.source if provenance else "Stored farm profile",
            measurement_date=measured, measured_at=timestamp, age_days=age, freshness=freshness,
        )

    disease = max(inputs.disease_observations, key=lambda item: item.observed_on, default=None)
    vegetation = max(inputs.vegetation_observations, key=lambda item: item.observed_on, default=None)
    market = max(inputs.market_prices, key=lambda item: item.price.arrival_date, default=None)
    sections = {
        "location": coverage(farm.coordinates is not None, None, 0, profile=True),
        "boundary": coverage(farm.boundary is not None, None, 0, profile=True),
        "irrigation": coverage(farm.irrigation_available is not None, None, 0, profile=True),
        "soil": coverage(farm.soil is not None, farm.soil.provenance if farm.soil else None, 365),
        "current_crop": coverage(inputs.current_crop is not None, inputs.current_crop.provenance if inputs.current_crop else None, 120),
        "weather_observations": coverage(
            inputs.weather_observations is not None, inputs.weather_observations.provenance if inputs.weather_observations else None,
            2, max((day.day for day in inputs.weather_observations.days), default=None) if inputs.weather_observations else None,
        ),
        "weather_forecast": coverage(inputs.weather_forecast is not None, inputs.weather_forecast.provenance if inputs.weather_forecast else None, 2),
        "disease": coverage(disease is not None, disease.provenance if disease else None, 14, disease.observed_on if disease else None),
        "vegetation": coverage(vegetation is not None, vegetation.provenance if vegetation else None, 30, vegetation.observed_on if vegetation else None),
        "market": coverage(market is not None, market.provenance if market else None, 7, market.price.arrival_date if market else None),
        "cultivation_cost": coverage(inputs.cultivation_cost is not None, inputs.cultivation_cost.provenance if inputs.cultivation_cost else None, 365),
        "annual_rainfall": coverage(inputs.annual_rainfall is not None, inputs.annual_rainfall.provenance if inputs.annual_rainfall else None, 365),
        "management": coverage(inputs.management is not None, inputs.management.provenance if inputs.management else None, 365),
    }
    missing = [name for name, value in sections.items() if not value.present]
    return FarmSnapshot(
        id=uuid4(), captured_at=captured, farm=farm, supplied_context=inputs,
        soil=soil, crop_catalog_status=status, climate_flags=climate_flags, eco_score=eco,
        environmental=AssessmentResult(risks=risks, recommendations=recommend(risks)),
        coverage=sections, data_completeness=round(1 - len(missing) / len(sections), 4), missing_components=missing,
        limitations=[
            "Coverage measures section presence. Partial measurements and unknown timestamps can remain.",
            "Freshness uses screening cutoffs at capture time. Forecast freshness uses its source timestamp, not its valid date.",
            "Snapshot inputs are attributed to the caller. Capturing a snapshot makes no external provider calls and stores no images.",
        ],
    )
