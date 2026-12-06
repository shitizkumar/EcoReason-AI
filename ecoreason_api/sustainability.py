from datetime import date
from math import fsum
from statistics import mean
from typing import Literal

from pydantic import ConfigDict, Field, model_validator

from ecoreason_api.farms import FarmContract, Label, Percent, Provenance
from ecoreason_api.soil import SoilAssessment


class CropHistoryEntry(FarmContract):
    crop: Label
    family: Label | None = None
    planted_on: date = Field(strict=False)


class SustainabilityInputs(FarmContract):
    provenance: Provenance
    irrigation_m3_per_ha: float | None = Field(default=None, ge=0, le=100_000)
    irrigation_reference_m3_per_ha: float | None = Field(default=None, gt=0, le=100_000)
    synthetic_n_kg_per_ha: float | None = Field(default=None, ge=0, le=2000)
    synthetic_n_reference_kg_per_ha: float | None = Field(default=None, gt=0, le=2000)
    protective_cover_percent: Percent | None = None
    habitat_area_percent: Percent | None = None
    crop_history: list[CropHistoryEntry] = Field(default_factory=list, max_length=24)

    @model_validator(mode="after")
    def validate_references(self) -> "SustainabilityInputs":
        if (self.irrigation_m3_per_ha is None) != (self.irrigation_reference_m3_per_ha is None):
            raise ValueError("Supply irrigation use and its reference together.")
        if (self.synthetic_n_kg_per_ha is None) != (self.synthetic_n_reference_kg_per_ha is None):
            raise ValueError("Supply synthetic nitrogen use and its reference together.")
        if len({item.planted_on for item in self.crop_history}) != len(self.crop_history):
            raise ValueError("Use distinct sowing dates for the crop sequence.")
        return self


class EcoWeights(FarmContract):
    model_config = ConfigDict(frozen=True)

    organic_carbon: Percent = 1
    soil_health: Percent = 1
    water_efficiency: Percent = 1
    crop_diversity: Percent = 1
    crop_rotation: Percent = 1
    fertilizer_dependency: Percent = 1
    land_cover: Percent = 1
    biodiversity_proxy: Percent = 1

    @model_validator(mode="after")
    def validate_total(self) -> "EcoWeights":
        if not any(self.model_dump().values()):
            raise ValueError("At least one EcoScore weight must be positive.")
        return self


class EcoPolicy(FarmContract):
    model_config = ConfigDict(frozen=True)

    weights: EcoWeights = EcoWeights()
    minimum_completeness: float = Field(default=0.5, gt=0, le=1)
    organic_carbon_target_percent: float = Field(default=0.75, gt=0, le=100)
    diversity_target_crops: int = Field(default=3, ge=2, le=24)
    habitat_target_percent: float = Field(default=10, gt=0, le=100)


class EcoComponent(FarmContract):
    score: float | None
    weight: float
    method: str
    improvement: str


class EcoScore(FarmContract):
    score: float | None
    status: Literal["scored", "insufficient_data"]
    methodology_version: Literal["ecoscore-v1"] = "ecoscore-v1"
    data_completeness: float
    components: dict[str, EcoComponent]
    methodology: str = "Weighted mean of available components. Completeness is available weight divided by configured weight."
    policy: EcoPolicy
    management_provenance: Provenance
    soil_provenance: Provenance | None
    limitations: list[str]


def assess_sustainability(
    inputs: SustainabilityInputs, soil: SoilAssessment | None, policy: EcoPolicy = EcoPolicy(),
) -> EcoScore:
    carbon = soil.indicators.get("organic_carbon") if soil else None
    soil_scores = [
        item.score for name, item in soil.indicators.items()
        if name != "organic_carbon" and item.score is not None
    ] if soil and soil.status == "screened" else []
    history = sorted(inputs.crop_history, key=lambda item: item.planted_on)
    rotations = [
        previous.family.casefold() != following.family.casefold()
        for previous, following in zip(history, history[1:])
        if previous.family and following.family
    ]

    weights = policy.weights.model_dump()
    components = {}

    def record(name: str, score: float | None, method: str, improvement: str) -> None:
        components[name] = EcoComponent(score=score, weight=weights[name], method=method, improvement=improvement)

    record(
        "organic_carbon",
        min(100, carbon.value / policy.organic_carbon_target_percent * 100) if carbon else None,
        "Reported soil organic carbon divided by the configured benchmark, capped at 100.",
        "Track organic carbon with comparable sampling and consider appropriate residue or cover management.",
    )
    record(
        "soil_health", mean(soil_scores) if soil_scores else None,
        "Mean of classified soil indicators other than organic carbon when the regional soil screen is complete enough.",
        "Complete the local soil screen and confirm flagged indicators with a laboratory.",
    )
    record(
        "water_efficiency",
        100 / (1 + inputs.irrigation_m3_per_ha / inputs.irrigation_reference_m3_per_ha)
        if inputs.irrigation_m3_per_ha is not None and inputs.irrigation_reference_m3_per_ha else None,
        "100 / (1 + irrigation used / supplied irrigation benchmark) for comparable growing periods.",
        "Check water use alongside crop demand and field moisture before changing irrigation.",
    )
    record(
        "crop_diversity",
        min(100, 100 * len({item.crop.casefold() for item in history}) / policy.diversity_target_crops)
        if len(history) >= 2 else None,
        "Distinct crops in the supplied sequence divided by the configured target, capped at 100.",
        "Record comparable seasons and consider locally compatible crops to diversify the sequence.",
    )
    record(
        "crop_rotation", 100 * mean(rotations) if rotations else None,
        f"Percentage of adjacent usable pairs with different reported crop families ({len(rotations)} of {max(0, len(history) - 1)} pairs usable).",
        "Record missing crop families and review repeated families with local extension advice.",
    )
    record(
        "fertilizer_dependency",
        100 / (1 + inputs.synthetic_n_kg_per_ha / inputs.synthetic_n_reference_kg_per_ha)
        if inputs.synthetic_n_kg_per_ha is not None and inputs.synthetic_n_reference_kg_per_ha else None,
        "100 / (1 + synthetic nitrogen use / supplied benchmark), using kg elemental N per hectare.",
        "Review nutrient inputs against a locally applicable soil test and crop plan.",
    )
    record(
        "land_cover", inputs.protective_cover_percent,
        "Reported percentage of farm area managed with protective soil cover.",
        "Track protective cover during erosion-prone periods.",
    )
    record(
        "biodiversity_proxy",
        min(100, inputs.habitat_area_percent / policy.habitat_target_percent * 100)
        if inputs.habitat_area_percent is not None else None,
        "Reported habitat area divided by the configured goal, capped at 100. This measures area, not species richness.",
        "Verify field-margin or habitat area and collect direct biodiversity observations where feasible.",
    )
    available = [item for item in components.values() if item.score is not None and item.weight > 0]
    usable_weight = fsum(item.weight for item in available)
    completeness = usable_weight / fsum(weights.values())
    score = (
        round(fsum(item.score * item.weight for item in available) / usable_weight, 2)
        if completeness >= policy.minimum_completeness else None
    )
    return EcoScore(
        score=score, status="scored" if score is not None else "insufficient_data",
        data_completeness=round(completeness, 4), policy=policy, components=components,
        management_provenance=inputs.provenance, soil_provenance=soil.provenance if soil else None,
        limitations=[
            "This project-specific heuristic has no official certification, carbon-credit or biodiversity validation.",
            "Benchmarks are configurable or caller supplied. Compare scores only with compatible scope, benchmarks and input coverage.",
            "A low input rate can reflect inadequate inputs. Review crop needs alongside component scores.",
        ],
    )
