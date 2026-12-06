from statistics import mean
from typing import Literal

from pydantic import Field

from ecoreason_api.agronomy import (
    CATALOG_VERSION,
    CROP_PROFILES,
    DISTRICT_GUIDES,
    WATER_NEEDS,
    Evidence,
    region_key,
)
from ecoreason_api.farms import (
    Coordinates,
    FarmContract,
    Label,
    NonNegative,
    Percent,
    Provenance,
    Season,
    SoilSample,
)
from ecoreason_api.soil import SoilAssessment, SoilAssessmentInput, SoilThresholds, assess_soil


class CropAssessmentInput(FarmContract):
    state: Label
    district: Label
    season: Season
    crop: Label | None = None
    coordinates: Coordinates | None = None
    soil_type: Label | None = None
    soil: SoilSample | None = None
    average_growing_temperature_c: float | None = Field(default=None, ge=-273.15, le=100)
    average_growing_humidity_percent: Percent | None = None
    growing_period_rainfall_mm: NonNegative | None = None
    climate_provenance: Provenance | None = None
    irrigation_available: bool | None = None
    area: float = Field(gt=0, le=1_000_000)
    area_unit: Literal["acre", "ha"]


class SuitabilityComponent(FarmContract):
    score: float | None
    explanation: str


class CropRecommendation(FarmContract):
    crop: str
    suitability_score: float | None
    data_completeness: float
    sowing_window: str
    irrigation_required_for_window: bool | None
    components: dict[str, SuitabilityComponent]
    indicative_water_need_mm: tuple[int, int] | None
    indicative_water_need_m3: tuple[float, float] | None
    rotation_example: str | None
    intercropping_example: str | None
    soil_compatibility: str | None = None
    climate_suitability: str | None = None
    evidence: list[Evidence]


class CropAssessment(FarmContract):
    status: Literal["ranked", "insufficient_data", "unsupported_region", "no_eligible_crops"]
    recommendations: list[CropRecommendation]
    excluded_crops: dict[str, str]
    soil_screening: SoilAssessment | None
    climate_provenance: Provenance | None
    uncertainty: Literal["screening_only"] = "screening_only"
    methodology: str = (
        "Filter by published district sowing windows and irrigation conditions. "
        "Average available temperature, pH, texture and rainfall scores with equal weights. "
        "At least two scored components are required. A supplied temperature or pH at or "
        "beyond the catalog tolerance boundary caps the score at zero."
    )
    catalog_version: str = CATALOG_VERSION
    regional_constraints: list[str] = Field(default_factory=list)
    regional_evidence: list[Evidence] = Field(default_factory=list)
    limitations: list[str]


def score_reference_range(value: float | None, bounds: tuple[float, float, float, float]) -> SuitabilityComponent:
    lower_limit, low, high, upper_limit = bounds
    if value is None:
        return SuitabilityComponent(score=None, explanation=f"No value supplied. Reference optimum: {low:g}–{high:g}.")
    if value < low:
        score = 100 * max(0, (value - lower_limit) / (low - lower_limit))
    elif value > high:
        score = 100 * max(0, (upper_limit - value) / (upper_limit - high))
    else:
        score = 100
    return SuitabilityComponent(
        score=round(score, 1),
        explanation=f"Input {value:g}. Reference optimum {low:g}–{high:g}, tapering to zero at {lower_limit:g} and {upper_limit:g}.",
    )


def assess_crops(
    request: CropAssessmentInput, thresholds: SoilThresholds = SoilThresholds()
) -> CropAssessment:
    recommendations: list[CropRecommendation] = []
    excluded: dict[str, str] = {}
    district = DISTRICT_GUIDES.get(region_key(request.state, request.district))
    supported = district is not None
    filter_name = request.crop.casefold() if request.crop else None
    area_ha = request.area * (0.40468564224 if request.area_unit == "acre" else 1)
    if district is not None:
        if request.crop and filter_name not in {entry.name.casefold() for entry in district.crops}:
            excluded[request.crop] = "This crop has no verified entry for the district."
        for regional in district.crops:
            if filter_name and regional.name.casefold() != filter_name:
                continue
            guide = CROP_PROFILES.get(regional.name.casefold())
            windows = [item for item in regional.windows if item.season == request.season]
            if not windows:
                excluded[regional.name] = "No verified sowing window for this district and season."
                continue
            allowed = [item for item in windows if item.irrigation_required is not True or request.irrigation_available is True]
            if not allowed:
                excluded[regional.name] = "This catalog window requires confirmed irrigation."
                continue
            window = next((item for item in allowed if item.irrigation_required is request.irrigation_available), allowed[0])
            evidence = [regional.source] if window.source is None else [window.source, regional.source]
            practices = list({item.url: item for item in
                              (regional.rotation_source, regional.intercrop_source, regional.suitability_source) if item}.values())
            if guide is None:
                recommendations.append(CropRecommendation(
                    crop=regional.name, suitability_score=None, data_completeness=0,
                    sowing_window=window.months, irrigation_required_for_window=window.irrigation_required,
                    components={}, indicative_water_need_mm=None, indicative_water_need_m3=None,
                    rotation_example=regional.rotation, intercropping_example=regional.intercrop,
                    soil_compatibility=regional.soil_compatibility, climate_suitability=regional.climate_suitability,
                    evidence=[*evidence, *practices],
                ))
                continue

            texture = (request.soil_type or "").casefold()
            preferred = texture in guide.preferred_textures
            texture_score = 100.0 if preferred else None
            rainfall = request.growing_period_rainfall_mm
            water_score = None if rainfall is None else 100 * min(1, rainfall / guide.water_mm[0])
            components = {
                "temperature": score_reference_range(request.average_growing_temperature_c, guide.temperature_c),
                "soil_ph": score_reference_range(request.soil.ph if request.soil else None, guide.ph),
                "soil_texture": SuitabilityComponent(
                    score=texture_score,
                    explanation=(
                        "Matches a catalog example of the preferred texture group."
                        if preferred else "Texture is missing or has no scored mapping in the catalog."
                    ),
                ),
                "rainfall_coverage": SuitabilityComponent(
                    score=round(water_score, 1) if water_score is not None else None,
                    explanation="Growing-period rainfall divided by the minimum indicative crop water need, capped at 100%. Effective rainfall and irrigation deliveries are unknown.",
                ),
            }
            scores = [item.score for item in components.values() if item.score is not None]
            suitability = None
            if len(scores) >= 2:
                outside_tolerance = any(
                    value is not None and (value <= bounds[0] or value >= bounds[-1])
                    for value, bounds in (
                        (request.average_growing_temperature_c, guide.temperature_c),
                        (request.soil.ph if request.soil else None, guide.ph),
                    )
                )
                suitability = 0.0 if outside_tolerance else round(mean(scores), 1)
            recommendations.append(
                CropRecommendation(
                    crop=guide.name,
                    suitability_score=suitability,
                    data_completeness=len(scores) / len(components),
                    sowing_window=window.months,
                    irrigation_required_for_window=window.irrigation_required,
                    components=components,
                    indicative_water_need_mm=guide.water_mm,
                    indicative_water_need_m3=(
                        round(guide.water_mm[0] * area_ha * 10, 2),
                        round(guide.water_mm[1] * area_ha * 10, 2),
                    ),
                    rotation_example=regional.rotation,
                    intercropping_example=regional.intercrop,
                    soil_compatibility=regional.soil_compatibility,
                    climate_suitability=regional.climate_suitability,
                    evidence=[*evidence, guide.ecology_evidence, WATER_NEEDS, *practices],
                )
            )

    recommendations.sort(key=lambda item: (
        item.suitability_score is None,
        -(item.suitability_score or 0),
        -item.data_completeness,
        item.crop,
    ))
    status = "unsupported_region"
    if supported:
        if not recommendations:
            status = "no_eligible_crops"
        elif any(item.suitability_score is not None for item in recommendations):
            status = "ranked"
        else:
            status = "insufficient_data"
    soil_screening = None
    if request.soil:
        soil_screening = assess_soil(
            SoilAssessmentInput(state=request.state, district=request.district, soil=request.soil),
            thresholds,
        )
    return CropAssessment(
        status=status,
        recommendations=recommendations,
        excluded_crops=excluded,
        soil_screening=soil_screening,
        climate_provenance=request.climate_provenance,
        regional_constraints=district.constraints if district else [],
        regional_evidence=[district.context_source] if district and district.context_source else [],
        limitations=[
            "District windows are source-specific planning references. Calendar-only entries have no numeric suitability or water score.",
            "This score is a screening heuristic and has no farm-level outcome validation or yield prediction.",
            "Coordinates and humidity are contextual. NPK is screened separately without crop-specific calibration.",
            "Water volumes are indicative total crop needs over the growing period. Effective rainfall, irrigation efficiency and drainage require local assessment.",
            "Rotation and intercropping are reference examples. Confirm variety, timing and field conditions locally.",
        ],
    )
