from dataclasses import dataclass
from statistics import mean
from typing import Literal

from ecoreason_api.agronomy import (
    CATALOG_VERSION,
    CROP_GUIDES,
    ORGANIC_MATTER,
    REGISTRY,
    SALINITY,
    SOIL_REACTION,
    SOIL_REFERENCE,
    Evidence,
)
from ecoreason_api.farms import FarmContract, Label, Provenance, SoilSample


@dataclass(frozen=True)
class SoilThresholds:
    """Tamil Nadu screening cutoffs with medium bands inclusive at both ends."""

    organic_carbon: tuple[float, float] = (0.5, 0.75)
    nitrogen: tuple[float, float] = (280, 450)
    olsen_phosphorus: tuple[float, float] = (11, 22)
    bray_phosphorus: tuple[float, float] = (24.2, 49.7)
    potassium: tuple[float, float] = (118, 280)
    ph: tuple[float, float] = (6, 8.5)
    conductivity_alert: float = 4


class SoilAssessmentInput(FarmContract):
    state: Label
    district: Label | None = None
    crop: Label | None = None
    soil_type: Label | None = None
    soil: SoilSample


class SoilIndicator(FarmContract):
    value: float
    unit: str
    status: Literal[
        "low", "medium", "high", "within_screening_range", "elevated",
        "outside_screening_range", "unclassified",
    ]
    score: int | None = None
    reason: str


class SoilAssessment(FarmContract):
    status: Literal["screened", "insufficient_data", "unsupported_region"]
    classification: Literal["constraints_flagged", "no_constraints_flagged", "undetermined"]
    score: float | None
    indicators: dict[str, SoilIndicator]
    deficiency_indicators: list[str]
    data_completeness: float
    sustainable_practice_indicators: dict[str, str]
    recommendations: list[str]
    irrigation_considerations: list[str]
    provenance: Provenance
    uncertainty: Literal["screening_only", "provisional"]
    methodology: str = "Mean of classified indicator scores, reported with at least four of six indicators."
    catalog_version: str = CATALOG_VERSION
    evidence: list[Evidence]
    limitations: list[str]


def assess_soil(
    request: SoilAssessmentInput, thresholds: SoilThresholds = SoilThresholds()
) -> SoilAssessment:
    sample = request.soil
    state = request.state.casefold()
    tamil_nadu = state == "tamil nadu"
    carbon_band = next((band for name, band in REGISTRY.organic_carbon_bands.items()
                        if name.casefold() == state), None)
    supported = tamil_nadu or carbon_band is not None
    indicator: dict[str, SoilIndicator] = {}

    nutrient_checks = (
        ("nitrogen", sample.nitrogen, sample.nitrogen_method == "alkaline_permanganate", thresholds.nitrogen),
        ("phosphorus", sample.phosphorus, sample.phosphorus_method in ("olsen", "bray"),
         thresholds.bray_phosphorus if sample.phosphorus_method == "bray" else thresholds.olsen_phosphorus),
        ("potassium", sample.potassium, sample.potassium_method == "ammonium_acetate", thresholds.potassium),
        ("organic_carbon", sample.organic_carbon_percent, True,
         (carbon_band.medium_min_percent, carbon_band.medium_max_percent) if carbon_band else thresholds.organic_carbon),
    )
    for name, value, method_matches, bounds in nutrient_checks:
        if value is None:
            continue
        unit = "%" if name == "organic_carbon" else sample.nutrient_unit or "unspecified"
        has_local_band = tamil_nadu or (name == "organic_carbon" and carbon_band is not None)
        if not has_local_band or not method_matches or unit not in ("kg/ha", "%"):
            indicator[name] = SoilIndicator(
                value=value, unit=unit, status="unclassified",
                reason="No regional reference matches this indicator, unit and laboratory method.",
            )
            continue
        lower, upper = bounds
        status = "low" if value < lower else "high" if value > upper else "medium"
        score = {"low": 40, "medium": 100, "high": 100 if name == "organic_carbon" else 75}[status]
        indicator[name] = SoilIndicator(
            value=value, unit=unit, status=status, score=score,
            reason=f"Compared with the reference medium band of {lower:g}–{upper:g} {unit}.",
        )

    crop_guide = next(
        (guide for guide in CROP_GUIDES if guide.name.casefold() == (request.crop or "").casefold()),
        None,
    )
    if sample.ph is not None:
        low, high = crop_guide.ph[1:3] if crop_guide else thresholds.ph
        in_range = low <= sample.ph <= high
        has_ph_reference = tamil_nadu or crop_guide is not None
        indicator["ph"] = SoilIndicator(
            value=sample.ph, unit="pH",
            status=("within_screening_range" if in_range else "outside_screening_range") if has_ph_reference else "unclassified",
            score=(100 if in_range else 40) if has_ph_reference else None,
            reason=(f"Compared with the {crop_guide.name if crop_guide else 'regional'} screening band {low:g}–{high:g}."
                    if has_ph_reference else "No matching regional or crop-specific pH reference is available."),
        )
    if sample.electrical_conductivity_ds_m is not None:
        ec = sample.electrical_conductivity_ds_m
        compatible = sample.conductivity_method == "saturation_extract"
        elevated = ec > thresholds.conductivity_alert
        indicator["conductivity"] = SoilIndicator(
            value=ec, unit="dS/m",
            status=("elevated" if elevated else "within_screening_range") if compatible else "unclassified",
            score=(40 if elevated else 100) if compatible else None,
            reason=(
                f"Compared with the saturation extract alert threshold of {thresholds.conductivity_alert:g} dS/m."
                if compatible else "A saturation extract result is required for this comparison."
            ),
        )
    if sample.moisture_percent is not None:
        indicator["moisture"] = SoilIndicator(
            value=sample.moisture_percent, unit=f"% ({sample.moisture_basis})",
            status="unclassified", reason="Interpret with crop stage, field capacity and wilting point.",
        )

    deficiencies = [
        name for name in ("nitrogen", "phosphorus", "potassium")
        if name in indicator and indicator[name].status == "low"
    ]
    scores = [reading.score for reading in indicator.values() if reading.score is not None]
    score = round(mean(scores), 1) if tamil_nadu and len(scores) >= 4 else None
    classification = "undetermined"
    if score is not None:
        flagged = any(
            reading.status in ("low", "high", "outside_screening_range", "elevated")
            and not (name == "organic_carbon" and reading.status == "high")
            for name, reading in indicator.items()
        )
        classification = "constraints_flagged" if flagged else "no_constraints_flagged"

    recommendations = ["Use a local soil laboratory and crop-specific extension advice before selecting amendments."]
    if deficiencies:
        recommendations.append("Confirm low available nutrients with a representative sample before planning inputs.")
    organic_carbon = indicator.get("organic_carbon")
    if organic_carbon and organic_carbon.status == "low":
        recommendations.append("Consider retaining crop residues, using mature compost, or adding a suitable cover crop.")
    if any(indicator.get(name) and indicator[name].status == "high" for name in ("nitrogen", "phosphorus", "potassium")):
        recommendations.append("Review high nutrient readings before adding further fertilizer.")
    irrigation = ["Schedule irrigation using field water-holding capacity, root depth and growth stage."]
    if indicator.get("conductivity") and indicator["conductivity"].status == "elevated":
        irrigation.append("Check soil drainage and irrigation-water salinity with a local adviser.")

    evidence = [SOIL_REFERENCE, SOIL_REACTION] if tamil_nadu else []
    if carbon_band:
        evidence.append(carbon_band.source)
    evidence.append(ORGANIC_MATTER)
    if tamil_nadu or sample.electrical_conductivity_ds_m is not None:
        evidence.append(SALINITY)
    if crop_guide:
        evidence.append(crop_guide.ecology_evidence)
    return SoilAssessment(
        status=("unsupported_region" if not supported else "screened" if score is not None else "insufficient_data"),
        classification=classification,
        score=score,
        indicators=indicator,
        deficiency_indicators=deficiencies,
        data_completeness=round(len(scores) / 6, 3),
        sustainable_practice_indicators={
            "organic_carbon_status": organic_carbon.status if organic_carbon else "unavailable",
            "nutrient_monitoring": "review" if deficiencies else "check_individual_results",
        },
        recommendations=recommendations,
        irrigation_considerations=irrigation,
        provenance=sample.provenance,
        uncertainty="screening_only" if sample.provenance.kind == "measured" else "provisional",
        evidence=evidence,
        limitations=[
            "The score is an engineering screening heuristic. It excludes biological indicators and moisture.",
            "Low available nutrients signal a possible deficiency and need crop-specific confirmation.",
            "Nutrient cutoffs apply to elemental available N, P and K in compatible laboratory reports.",
            "Soil type and district are contextual. Thresholds do not prescribe fertilizer doses.",
        ],
    )
