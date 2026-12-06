from math import fsum
from typing import Literal

from pydantic import Field, model_validator

from ecoreason_api.farms import FarmContract, Percent
from ecoreason_api.market import Number
from ecoreason_api.twin import ScenarioResult, TwinRequest, TwinResult

Objective = Literal["profitability", "soil_suitability", "water_efficiency", "climate_resilience", "sustainability"]
RELATIVE_OBJECTIVES = {"profitability", "water_efficiency"}


class ObjectiveWeights(FarmContract):
    profitability: Percent = 1
    soil_suitability: Percent = 1
    water_efficiency: Percent = 1
    climate_resilience: Percent = 1
    sustainability: Percent = 1

    @model_validator(mode="after")
    def validate_total(self) -> "ObjectiveWeights":
        if not any(self.model_dump().values()):
            raise ValueError("At least one objective must have a positive weight.")
        return self


class OptimizationConstraints(FarmContract):
    require_regional_eligibility: bool = True
    maximum_crop_water_need_mm: float | None = Field(default=None, gt=0, le=20_000)
    minimum_soil_suitability: Percent | None = None
    maximum_cultivation_cost_inr: Number | None = None
    require_water_within_availability: bool = False
    season: Literal["Kharif", "Rabi", "Zaid"] | None = None
    maximum_area_ha: Number | None = None
    require_irrigation: bool = False


class OptimizationRequest(TwinRequest):
    weights: ObjectiveWeights = Field(default_factory=ObjectiveWeights)
    constraints: OptimizationConstraints = Field(default_factory=OptimizationConstraints)


class RankedAlternative(FarmContract):
    scenario: str
    crop: str
    score: float
    normalized_objectives: dict[Objective, float | None]
    weighted_contributions: dict[Objective, float]
    pareto_optimal: bool
    stronger_than_leader: list[Objective]
    weaker_than_leader: list[Objective]


class WeightSensitivity(FarmContract):
    objective: Objective
    multiplier: float
    normalized_weights: dict[Objective, float]
    winner: str
    winner_changed: bool


class OptimizationResult(FarmContract):
    status: Literal["ranked", "no_eligible_alternatives"]
    normalized_weights: dict[Objective, float]
    constraints: OptimizationConstraints
    alternatives: list[RankedAlternative]
    excluded: dict[str, list[str]]
    sensitivity: list[WeightSensitivity]
    simulation: TwinResult
    methodology: str = (
        "Normalize profit per hectare and expected kg per m³ against the eligible alternatives "
        "using min-max scaling, with equal values mapped to 50. Soil, climate and EcoScore already use "
        "0–100 screens. Multiply each available objective by its normalized weight. "
        "Pareto comparisons and sensitivity use active objectives."
    )
    limitations: list[str]


def _raw_scores(result: ScenarioResult) -> dict[Objective, float | None]:
    return {
        "profitability": float(result.economics.net_profit_inr_per_ha) if result.economics else None,
        "soil_suitability": result.soil_suitability,
        "water_efficiency": result.expected_output_kg_per_m3,
        "climate_resilience": result.climate_resilience_screen,
        "sustainability": result.sustainability.score if result.sustainability else None,
    }


def _constraint_failures(result: ScenarioResult, constraints: OptimizationConstraints) -> list[str]:
    issues = []
    if constraints.require_regional_eligibility and result.regional_status != "eligible":
        issues.append(f"Regional eligibility required. {result.regional_detail}")
    if constraints.maximum_crop_water_need_mm is not None:
        bounds = result.indicative_crop_water_need_mm
        if bounds is None or bounds[1] > constraints.maximum_crop_water_need_mm:
            issues.append("The upper crop water estimate exceeds the limit or is unavailable.")
    if constraints.minimum_soil_suitability is not None and (
        result.soil_suitability is None or result.soil_suitability < constraints.minimum_soil_suitability
    ):
        issues.append("Soil suitability is below the minimum or unavailable.")
    if constraints.maximum_cultivation_cost_inr is not None and (
        result.production.cultivation_cost_inr > constraints.maximum_cultivation_cost_inr
    ):
        issues.append("Cultivation cost exceeds the limit.")
    if constraints.season is not None and result.effective_season != constraints.season:
        issues.append("Scenario season does not meet the constraint.")
    if constraints.require_irrigation and result.effective_irrigation_available is not True:
        issues.append("Confirmed irrigation is required.")
    if constraints.maximum_area_ha is not None and result.production.area_ha > constraints.maximum_area_ha:
        issues.append("Scenario area exceeds the limit.")
    if constraints.require_water_within_availability and (
        result.water_shortfall_at_upper_need_mm is None or result.water_shortfall_at_upper_need_mm > 0
    ):
        issues.append("Upper crop water need exceeds available water or is unverified.")
    return issues


def _weights(values: dict[Objective, float]) -> dict[Objective, float]:
    total = fsum(values.values())
    return {name: value / total for name, value in values.items()}


def _weighted(scores: dict[Objective, float | None], weights: dict[Objective, float]) -> float:
    return fsum(value * weights[name] for name, value in scores.items() if value is not None)


def _dominates(
    first: dict[Objective, float | None], second: dict[Objective, float | None], active: list[Objective],
) -> bool:
    # Alternatives enter the Pareto set only with every active objective present.
    differences = [first[name] - second[name] for name in active]
    return all(delta >= 0 for delta in differences) and any(delta > 0 for delta in differences)


def _eco_comparison_key(scenario: ScenarioResult) -> tuple:
    eco = scenario.sustainability
    management = scenario.assumptions.management
    present = tuple(name for name, component in eco.components.items() if component.score is not None and component.weight > 0)
    return (
        present,
        management.irrigation_reference_m3_per_ha if "water_efficiency" in present else None,
        management.synthetic_n_reference_kg_per_ha if "fertilizer_dependency" in present else None,
    )


def optimize(simulation: TwinResult, request: OptimizationRequest) -> OptimizationResult:
    given = request.weights.model_dump()
    weights = _weights(given)
    active = [name for name, weight in weights.items() if weight > 0]
    qualified = {}
    excluded = {}
    for scenario in simulation.scenarios:
        name = scenario.assumptions.name
        raw = _raw_scores(scenario)
        issues = _constraint_failures(scenario, request.constraints)
        issues.extend(f"Weighted objective unavailable: {objective}." for objective in active if raw[objective] is None)
        if issues:
            excluded[name] = issues
        else:
            qualified[name] = (scenario, raw)

    if "sustainability" in active and len({_eco_comparison_key(item) for item, _ in qualified.values()}) > 1:
        for name in qualified:
            excluded[name] = ["EcoScore comparisons require matching weighted component coverage and input benchmarks."]
        qualified.clear()

    ranges = {}
    for objective in RELATIVE_OBJECTIVES:
        values = [scores[objective] for _, scores in qualified.values() if scores[objective] is not None]
        if values:
            ranges[objective] = min(values), max(values)

    scaled = {}
    for name, (_, scores) in qualified.items():
        normalized = scores.copy()
        for objective, (low, high) in ranges.items():
            value = scores[objective]
            if value is not None:
                normalized[objective] = 50.0 if high == low else 100 * (value - low) / (high - low)
        scaled[name] = normalized

    def rank(weights_to_apply: dict[Objective, float]) -> list[str]:
        return sorted(scaled, key=lambda name: (-_weighted(scaled[name], weights_to_apply), name.casefold()))

    alternatives, sensitivity = [], []
    ordering = rank(weights)
    if ordering:
        leader = ordering[0]
        leader_scores = scaled[leader]
        for name in ordering:
            scores = scaled[name]
            alternatives.append(RankedAlternative(
                scenario=name, crop=qualified[name][0].assumptions.crop,
                score=round(_weighted(scores, weights), 2),
                normalized_objectives=scores,
                weighted_contributions={objective: scores[objective] * weights[objective] for objective in active},
                pareto_optimal=not any(_dominates(other, scores, active) for other in scaled.values()),
                stronger_than_leader=[objective for objective in active if scores[objective] > leader_scores[objective]],
                weaker_than_leader=[objective for objective in active if scores[objective] < leader_scores[objective]],
            ))
        for objective in active:
            for multiplier in (0.5, 2.0):
                changed = _weights({**weights, objective: weights[objective] * multiplier})
                winner = rank(changed)[0]
                sensitivity.append(WeightSensitivity(
                    objective=objective, multiplier=multiplier, normalized_weights=changed,
                    winner=winner, winner_changed=winner != leader,
                ))

    return OptimizationResult(
        status="ranked" if alternatives else "no_eligible_alternatives",
        normalized_weights=weights, constraints=request.constraints, alternatives=alternatives,
        excluded=excluded, sensitivity=sensitivity, simulation=simulation,
        limitations=[
            "Ranking is conditional on the candidate set, farm context and assumptions. Ties are ordered by scenario name.",
            "Water efficiency divides assumed output by the midpoint of indicative total crop water need.",
            "Sensitivity changes one active weight at a time. Each run keeps the same eligibility and normalization ranges.",
        ],
    )
