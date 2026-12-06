from datetime import date
from decimal import ROUND_HALF_UP, Decimal, localcontext
from statistics import mean
from typing import Literal

from pydantic import Field, model_validator
from uuid import UUID

from ecoreason_api.agronomy import CATALOG_VERSION, CROP_GUIDES, REGIONAL_CROP_GUIDES, WATER_NEEDS, Evidence, region_key
from ecoreason_api.climate import WeatherDay, WeatherSeries, india_today, screen_weather_window
from ecoreason_api.crops import CropAssessmentInput, assess_crops, score_reference_range
from ecoreason_api.farms import FarmContract, FarmRecord, Label, Season, SoilSample
from ecoreason_api.geo_contracts import IndexName
from ecoreason_api.market import (
    Number, Positive, ProductionTotals, ProfitInputs, ProfitResult, ProfitScenario,
    calculate_profit, normalize_production,
)
from ecoreason_api.settings import Settings
from ecoreason_api.soil import SoilAssessment, SoilAssessmentInput, SoilThresholds, assess_soil
from ecoreason_api.sustainability import EcoPolicy, EcoScore, SustainabilityInputs, assess_sustainability


class ScenarioEconomics(ProfitInputs):
    price: Number | None = None
    price_unit: Literal["kg", "quintal"] | None = None

    @model_validator(mode="after")
    def validate_price_unit(self) -> "ScenarioEconomics":
        if self.price is not None and self.price_unit is None:
            raise ValueError("A scenario price requires a mass unit.")
        return self


class WaterAssumption(FarmContract):
    minimum_mm: float = Field(ge=0.01, le=20_000)
    maximum_mm: float = Field(ge=0.01, le=20_000)
    basis: Label

    @model_validator(mode="after")
    def validate_range(self) -> "WaterAssumption":
        if self.minimum_mm > self.maximum_mm:
            raise ValueError("Minimum water need exceeds maximum water need.")
        return self


class FarmScenario(FarmContract):
    name: Label
    crop: Label
    economics: ScenarioEconomics
    outlook: Literal["optimistic", "pessimistic", "alternative"] = "alternative"
    area: Positive | None = None
    area_unit: Literal["acre", "ha"] | None = None
    soil: SoilSample | None = None
    soil_type: Label | None = None
    crop_water_need: WaterAssumption | None = None
    available_crop_water_mm: float | None = Field(default=None, ge=0, le=20_000)
    season: Season | None = None
    irrigation_available: bool | None = None
    growing_period_rainfall_mm: float | None = Field(default=None, ge=0, le=20_000)
    average_growing_temperature_c: float | None = Field(default=None, ge=-60, le=65)
    management: SustainabilityInputs | None = None

    @model_validator(mode="after")
    def validate_management(self) -> "FarmScenario":
        if self.management and self.management.provenance.kind == "measured":
            raise ValueError("Scenario management inputs must be labeled as assumptions.")
        if self.soil and self.soil.provenance.kind == "measured":
            raise ValueError("Scenario soil inputs must be labeled as assumptions.")
        if (self.area is None) != (self.area_unit is None):
            raise ValueError("Supply scenario area and area unit together.")
        return self


class VegetationContext(FarmContract):
    scene_id: Label
    observed_on: date = Field(strict=False)
    index: IndexName
    mean: float
    coverage_percent: float = Field(ge=0, le=100)


class DiseaseContextReference(FarmContract):
    analysis_id: UUID | None = Field(default=None, strict=False)
    observed_on: date = Field(strict=False)
    symptoms: list[Label] = Field(min_length=1, max_length=8)


MAX_SCENARIOS = 100


class TwinRequest(FarmContract):
    scenarios: list[FarmScenario] = Field(min_length=1, max_length=MAX_SCENARIOS)
    baseline_scenario: Label | None = None
    farm_management: SustainabilityInputs | None = None
    recent_weather: list[WeatherDay] = Field(default_factory=list, max_length=7)
    weather_source: Label | None = None
    vegetation_context: list[VegetationContext] = Field(default_factory=list, max_length=12)
    disease_context: list[DiseaseContextReference] = Field(default_factory=list, max_length=12)

    @model_validator(mode="after")
    def validate_context(self) -> "TwinRequest":
        names = {scenario.name.casefold() for scenario in self.scenarios}
        if len(names) != len(self.scenarios):
            raise ValueError("Give scenarios distinct names.")
        if self.baseline_scenario and self.baseline_scenario.casefold() not in names:
            raise ValueError("Baseline must match a supplied scenario name.")
        dates = {reading.day for reading in self.recent_weather}
        if dates and (not self.weather_source or len(dates) != len(self.recent_weather) or max(dates) >= india_today()):
            raise ValueError("Weather context requires sourced, distinct completed dates.")
        if any(item.observed_on > india_today() for item in (*self.vegetation_context, *self.disease_context)):
            raise ValueError("Observation reference dates must not be in the future.")
        return self


class ScenarioResult(FarmContract):
    assumptions: FarmScenario
    effective_season: Season | None
    effective_irrigation_available: bool | None
    regional_status: Literal["eligible", "ineligible", "unsupported_region", "missing_season", "missing_profile"]
    regional_detail: str
    production: ProductionTotals
    economics: ProfitResult | None
    financial_status: Literal["calculated", "missing_price"]
    downside_profit_inr_at_20_percent_lower_price: Decimal | None
    loss_inr_at_20_percent_lower_price: Decimal | None
    net_profit_change_from_baseline_inr: Decimal | None = None
    soil_assessment: SoilAssessment | None
    soil_suitability: float | None
    soil_components: dict[str, float]
    indicative_crop_water_need_mm: tuple[float, float] | None
    water_need_basis: Literal["reference", "scenario_assumption", "unavailable"]
    water_shortfall_at_upper_need_mm: float | None
    midpoint_crop_water_need_m3: float | None
    expected_output_kg_per_m3: float | None
    rainfall_coverage_of_minimum: float | None
    climate_resilience_screen: float | None
    climate_considerations: list[str]
    sustainability: EcoScore | None
    evidence: list[Evidence]


class TwinResult(FarmContract):
    farm: FarmRecord
    soil: SoilAssessment | None
    supplied_management: EcoScore | None
    supplied_weather: WeatherSeries | None
    observed_weather_flags: list[str]
    vegetation_context: list[VegetationContext]
    disease_context: list[DiseaseContextReference]
    scenarios: list[ScenarioResult]
    baseline_scenario: str
    catalog_version: str = CATALOG_VERSION
    limitations: list[str]


class UnsupportedFarmArea(ValueError):
    pass


def farm_soil(farm: FarmRecord, thresholds: SoilThresholds) -> SoilAssessment | None:
    if farm.soil is None:
        return None
    return assess_soil(
        SoilAssessmentInput(state=farm.state, district=farm.district, soil_type=farm.soil_type, soil=farm.soil),
        thresholds,
    )


def simulate_farm(
    farm: FarmRecord, request: TwinRequest, settings: Settings,
    thresholds: SoilThresholds, eco_policy: EcoPolicy,
) -> TwinResult:
    if not 0.000001 <= farm.area <= 1_000_000 and any(item.area is None for item in request.scenarios):
        raise UnsupportedFarmArea("Scenario analysis supports farm areas from 0.000001 to 1,000,000 in the stored unit.")
    area = Decimal(str(farm.area))
    if any(item.area is None for item in request.scenarios):
        area = area.quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)
    soil = farm_soil(farm, thresholds)
    management = assess_sustainability(request.farm_management, soil, eco_policy) if request.farm_management else None
    observations = None
    observed_flags = []
    if request.recent_weather:
        observations = WeatherSeries(
            kind="user_observations", source=request.weather_source or "User supplied", timezone="Asia/Kolkata",
            days=sorted(request.recent_weather, key=lambda item: item.day),
        )
        screen = screen_weather_window(observations, settings, None)
        observed_flags = [indicator.indicator for indicator in screen.indicators if indicator.status == "flagged"]
    scenarios = [_simulate(farm, area, item, soil, thresholds, eco_policy) for item in request.scenarios]
    baseline_name = request.baseline_scenario or scenarios[0].assumptions.name
    baseline = next(item for item in scenarios if item.assumptions.name.casefold() == baseline_name.casefold())
    with localcontext(prec=50):
        for item in scenarios:
            if item.economics is not None and baseline.economics is not None:
                item.net_profit_change_from_baseline_inr = item.economics.net_profit_inr - baseline.economics.net_profit_inr
    return TwinResult(
        farm=farm, soil=soil, supplied_management=management,
        supplied_weather=observations, observed_weather_flags=observed_flags,
        vegetation_context=request.vegetation_context, disease_context=request.disease_context,
        scenarios=scenarios, baseline_scenario=baseline.assumptions.name,
        limitations=[
            "Scenario crop, weather and economics are user assumptions. Yield, prices and costs are held at the supplied values.",
            "Stored area is rounded to six decimal places in its reported unit and is used for scale. The boundary remains available for geospatial checks.",
            "Recent weather observations are screened separately from growing-period scenario assumptions.",
            "Water need is an indicative growing-period range. Gross rainfall excludes storage, runoff and timing, so it is not an irrigation estimate.",
            "Climate resilience uses a temperature screen and, for rainfed scenarios, a coarse rainfall coverage screen. This is not a prediction of crop loss.",
            "Disease and vegetation references are caller-supplied context and are only echoed for review. They do not change scenario scores or trigger external requests.",
        ],
    )


def _simulate(
    farm: FarmRecord, area: Decimal, scenario: FarmScenario, soil: SoilAssessment | None,
    thresholds: SoilThresholds, eco_policy: EcoPolicy,
) -> ScenarioResult:
    season = scenario.season or farm.season
    irrigation = scenario.irrigation_available if scenario.irrigation_available is not None else farm.irrigation_available
    effective_area = scenario.area or area
    area_unit = scenario.area_unit or farm.area_unit
    production = normalize_production(scenario.economics, effective_area, area_unit)
    economics = None
    if scenario.economics.price is not None:
        economics = calculate_profit(
            ProfitScenario(crop=scenario.crop, area=effective_area, area_unit=area_unit, **scenario.economics.model_dump()),
            [-20, -10, 10, 20],
        )
    sample = scenario.soil or farm.soil
    soil_type = scenario.soil_type or farm.soil_type
    soil_result = assess_soil(
        SoilAssessmentInput(state=farm.state, district=farm.district, crop=scenario.crop, soil_type=soil_type, soil=sample),
        thresholds,
    ) if sample and (scenario.soil or scenario.soil_type) else soil
    guide = next((item for item in CROP_GUIDES if item.name.casefold() == scenario.crop.casefold()), None)
    regional_status = "missing_profile"
    regional_detail = "No species profile is available for this crop."
    regional_evidence = []
    district_crops = REGIONAL_CROP_GUIDES.get(region_key(farm.state, farm.district), ())
    if guide or any(item.name.casefold() == scenario.crop.casefold() for item in district_crops):
        if season is None:
            regional_status, regional_detail = "missing_season", "Supply a scenario or farm season."
        else:
            regional = assess_crops(CropAssessmentInput(
                state=farm.state, district=farm.district, season=season, area=float(effective_area),
                area_unit=area_unit, irrigation_available=irrigation,
            ), thresholds)
            option = next((item for item in regional.recommendations if item.crop.casefold() == scenario.crop.casefold()), None)
            if regional.status == "unsupported_region":
                regional_status, regional_detail = "unsupported_region", "The catalog has no district screening for this farm."
            elif option:
                regional_status, regional_detail = "eligible", f"Catalog sowing window: {option.sowing_window}."
                regional_evidence = option.evidence
            else:
                regional_status = "ineligible"
                regional_detail = next((reason for name, reason in regional.excluded_crops.items()
                                        if name.casefold() == scenario.crop.casefold()),
                                       "The crop has no listed district window.")

    components: dict[str, float] = {}
    midpoint = coverage = climate = None
    climate_notes = []
    evidence = regional_evidence
    water = guide.water_mm if guide else None
    if scenario.crop_water_need:
        water = (scenario.crop_water_need.minimum_mm, scenario.crop_water_need.maximum_mm)
    if water:
        midpoint = mean(water) * float(production.area_ha) * 10
        if scenario.growing_period_rainfall_mm is not None:
            coverage = min(1, scenario.growing_period_rainfall_mm / water[0])
    if guide:
        ph = sample.ph if sample else None
        ph_score = score_reference_range(ph, guide.ph).score
        if ph_score is not None:
            components["ph"] = ph_score
        if (soil_type or "").casefold() in guide.preferred_textures:
            components["mapped_texture"] = 100
        temperature = score_reference_range(scenario.average_growing_temperature_c, guide.temperature_c)
        climate = temperature.score
        climate_notes.append(temperature.explanation)
        if irrigation is False:
            climate = min(climate, 100 * coverage) if coverage is not None and climate is not None else None
            climate_notes.append("The rainfed screen is limited by gross rainfall relative to minimum crop demand.")
        elif irrigation is None:
            climate = None
            climate_notes.append("Confirm irrigation availability before scoring climate resilience.")
        else:
            climate_notes.append("Irrigation is reported available. Delivery volume and timing are unknown.")
        if not evidence:
            evidence = [guide.ecology_evidence, WATER_NEEDS]
    elif not evidence:
        climate_notes.append("A crop-specific ecology or water reference is unavailable.")
    sustainability = assess_sustainability(scenario.management, soil_result, eco_policy) if scenario.management else None
    soil_suitability = 0.0 if components.get("ph") == 0 else mean(components.values()) if components else None
    downside = economics.price_sensitivity[0].net_profit_inr if economics else None
    return ScenarioResult(
        assumptions=scenario, effective_season=season, effective_irrigation_available=irrigation,
        regional_status=regional_status, regional_detail=regional_detail, production=production, economics=economics,
        financial_status="calculated" if economics is not None else "missing_price",
        downside_profit_inr_at_20_percent_lower_price=downside,
        loss_inr_at_20_percent_lower_price=max(Decimal(0), downside.copy_negate()) if downside is not None else None,
        soil_assessment=soil_result,
        soil_suitability=soil_suitability, soil_components=components,
        indicative_crop_water_need_mm=water,
        water_need_basis="scenario_assumption" if scenario.crop_water_need else "reference" if water else "unavailable",
        water_shortfall_at_upper_need_mm=(
            max(0, water[1] - scenario.available_crop_water_mm)
            if water and scenario.available_crop_water_mm is not None else None
        ),
        midpoint_crop_water_need_m3=round(midpoint, 2) if midpoint is not None else None,
        expected_output_kg_per_m3=(float(production.expected_yield_kg) / midpoint if midpoint else None),
        rainfall_coverage_of_minimum=coverage, climate_resilience_screen=climate,
        climate_considerations=climate_notes, sustainability=sustainability, evidence=evidence,
    )
