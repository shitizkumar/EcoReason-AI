from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import Field, model_validator

from ecoreason_api.agronomy import Evidence
from ecoreason_api.climate import WeatherDay, india_today
from ecoreason_api.disease_images import ImageQuality
from ecoreason_api.farms import FarmContract, Label, Season, SoilSample

Crop = Literal[
    "wheat", "rice", "maize", "potato", "tomato", "sugarcane",
    "cotton", "mustard", "groundnut", "soybean", "chickpea", "millets",
]
Symptom = Literal["spots", "blight_like_patches", "pustules", "yellowing", "mottling",
                  "powdery_growth", "wilting", "necrosis", "stunting", "discoloration"]
DiseaseCode = Literal[
    "wheat_leaf_rust", "rice_blast", "rice_bacterial_leaf_blight", "potato_late_blight",
    "potato_early_blight", "tomato_late_blight", "tomato_early_blight", "sugarcane_red_rot",
]
Severity = Literal["unknown", "mild_visible", "moderate_visible", "extensive_visible"]
Region = Literal["leaf", "stem", "fruit", "root", "panicle", "tuber", "whole_plant", "unknown"]
Failure = Literal["disabled", "missing_configuration", "consent_required", "rate_limited",
                  "timeout", "auth_rejected", "invalid_output", "upstream_unavailable"]


class DiseaseContext(FarmContract):
    crop: Crop | None = None
    farm_id: UUID | None = None
    state: Label | None = None
    district: Label | None = None
    season: Season | None = None
    growth_stage: Literal["sowing", "vegetative", "flowering", "yield_formation", "maturity"] | None = None
    soil: SoilSample | None = None
    recent_weather: list[WeatherDay] = Field(default_factory=list, max_length=7)
    weather_source: Label | None = None
    irrigation_available: bool | None = None
    reported_symptoms: str | None = Field(default=None, min_length=1, max_length=800)
    consent_to_hosted: bool = False

    @model_validator(mode="after")
    def validate_weather(self) -> "DiseaseContext":
        dates = {day.day for day in self.recent_weather}
        if dates and (not self.weather_source or len(dates) != len(self.recent_weather) or max(dates) >= india_today()):
            raise ValueError("Recent weather needs a source and unique completed local dates.")
        return self


class VisionFinding(FarmContract):
    """Closed vocabulary prevents model-authored links, actions and chemical schedules."""

    usable: bool
    detected_crop: Crop | None
    symptoms: list[Symptom] = Field(max_length=8)
    region: Region
    candidates: list[DiseaseCode] = Field(max_length=3)
    alternatives: list[Literal["nutrient_stress", "water_stress", "environmental_injury", "pest_damage",
                               "physical_damage", "insufficient_detail"]] = Field(max_length=6)
    possible_nutrients: list[Literal["nitrogen", "phosphorus", "potassium", "magnesium", "iron", "zinc"]] = Field(max_length=4)
    severity: Severity


class DiseaseCandidate(FarmContract):
    condition: str
    evidence: Evidence


class ContextSummary(FarmContract):
    state: str | None
    district: str | None
    season: Season | None
    growth_stage: str | None
    irrigation_available: bool | None
    considerations: list[str]


class DiseaseAnalysis(FarmContract):
    analysis_id: UUID
    status: Literal["screened", "insufficient_image", "provider_unavailable"]
    provider_status: Failure | Literal["completed", "not_called"]
    provider: str
    model: str | None
    declared_crop: Crop | None
    possible_detected_crop: Crop | None
    visible_symptoms: list[Symptom]
    affected_region: Region
    candidate_conditions: list[DiseaseCandidate]
    alternative_explanations: list[str]
    possible_nutrient_deficiencies: list[str]
    severity: Severity
    uncertainty: Literal["insufficient_evidence", "hypotheses_only"]
    image_quality: ImageQuality
    context: ContextSummary
    evidence: list[Evidence]
    next_steps: list[str]
    prevention: list[str]
    processing_latency_ms: float
    inference_latency_ms: float | None
    analyzed_at: datetime


class DiseaseCapabilities(FarmContract):
    provider: str
    model: str | None
    hosted_configuration: Literal["disabled", "missing_configuration", "configured_unverified"]
    methods: list[str]
    crop_context_labels: list[Crop]
    documented_conditions: dict[str, list[str]]
    image_types: list[str]
    max_image_bytes: int
    max_pixels: int
    max_edge: int
