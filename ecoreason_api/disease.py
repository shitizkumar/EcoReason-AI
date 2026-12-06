import asyncio
import time
from collections import deque
from datetime import UTC, datetime
from typing import Literal, get_args
from uuid import uuid4

from ecoreason_api.climate import WeatherSeries, screen_weather_window
from ecoreason_api.disease_contracts import (
    ContextSummary, Crop, DiseaseAnalysis, DiseaseCandidate, DiseaseCapabilities,
    DiseaseContext, Failure, VisionFinding,
)
from ecoreason_api.disease_images import IMAGE_TYPES, PreparedImage
from ecoreason_api.disease_knowledge import CATALOG, IPM, DiseaseKnowledge
from ecoreason_api.farms import FarmRecord
from ecoreason_api.settings import Settings
from ecoreason_api.soil import SoilAssessmentInput, SoilThresholds, assess_soil
from ecoreason_api.vision_provider import VisionClassifier, VisionFailure

HostedStatus = Literal["disabled", "missing_configuration", "configured_unverified"]


def configuration(settings: Settings) -> HostedStatus:
    if settings.vision_provider == "disabled":
        return "disabled"
    if not settings.vision_model or not settings.vision_api_key or not settings.vision_api_key.get_secret_value().strip():
        return "missing_configuration"
    return "configured_unverified"


def capabilities(settings: Settings) -> DiseaseCapabilities:
    conditions: dict[str, list[str]] = {}
    for entry in CATALOG.values():
        conditions.setdefault(entry.crop, []).append(entry.name)
    status = configuration(settings)
    methods = ["local_image_quality_screening", "curated_agricultural_guidance"]
    if status == "configured_unverified":
        methods.append("hosted_vision_screening_with_consent")
    return DiseaseCapabilities(
        provider=settings.vision_provider, model=settings.vision_model or None,
        hosted_configuration=status, methods=methods, crop_context_labels=list(get_args(Crop)),
        documented_conditions=conditions, image_types=list(IMAGE_TYPES.values()),
        max_image_bytes=settings.vision_max_image_bytes, max_pixels=settings.vision_max_pixels,
        max_edge=settings.vision_max_edge,
    )


def summarize_context(
    context: DiseaseContext, farm: FarmRecord | None, settings: Settings, soil_thresholds: SoilThresholds,
) -> ContextSummary:
    state = context.state or (farm.state if farm else None)
    district = context.district or (farm.district if farm and (not context.state or context.state == farm.state) else None)
    season = context.season or (farm.season if farm else None)
    irrigation = context.irrigation_available
    if irrigation is None and farm:
        irrigation = farm.irrigation_available
    sample = context.soil or (farm.soil if farm else None)
    notes = []
    if sample and state:
        assessment = assess_soil(
            SoilAssessmentInput(state=state, district=district, crop=context.crop, soil=sample),
            soil_thresholds,
        )
        if assessment.deficiency_indicators:
            nutrients = ", ".join(assessment.deficiency_indicators)
            notes.append(f"Soil screening flagged low available {nutrients}. Confirm before attributing visible symptoms.")
        else:
            notes.append("Review soil test coverage and crop-specific needs when evaluating nutrient stress.")
    if context.recent_weather:
        observations = WeatherSeries(
            kind="user_observations", source=context.weather_source or "User",
            timezone="Asia/Kolkata", days=sorted(context.recent_weather, key=lambda day: day.day),
        )
        climate = screen_weather_window(observations, settings, context.crop)
        if any(item.status == "flagged" for item in climate.indicators):
            notes.append("Supplied weather flagged possible environmental stress. Compare symptoms with field conditions.")
        else:
            notes.append("Supplied weather was screened locally. Check window coverage before interpreting it.")
    if context.reported_symptoms:
        notes.append("Compare the reported symptoms and their progression with the visible image findings.")
    if context.growth_stage or season:
        notes.append("Use the stated growth stage and season when checking affected plant parts with an adviser.")
    if irrigation is not None:
        notes.append("Review irrigation history and root-zone moisture when evaluating water stress.")
    return ContextSummary(
        state=state, district=district, season=season, growth_stage=context.growth_stage,
        irrigation_available=irrigation, considerations=notes,
    )


class DiseaseService:
    def __init__(
        self, settings: Settings, classifier: VisionClassifier, knowledge: DiseaseKnowledge,
        soil_thresholds: SoilThresholds,
    ):
        self.settings = settings
        self._classifier = classifier
        self._knowledge = knowledge
        self._soil_thresholds = soil_thresholds
        self._recent_calls: deque[float] = deque()

    def _take_rate_slot(self) -> bool:
        now = time.monotonic()
        while self._recent_calls and now - self._recent_calls[0] >= 60:
            self._recent_calls.popleft()
        if len(self._recent_calls) >= self.settings.vision_requests_per_minute:
            return False
        self._recent_calls.append(now)
        return True

    async def analyze(
        self, image: PreparedImage, context: DiseaseContext, farm: FarmRecord | None, started: float,
    ) -> DiseaseAnalysis:
        state: Failure | Literal["completed", "not_called"] = "not_called"
        finding = None
        inference_ms = None
        config = configuration(self.settings)
        if image.quality.suitable_for_screening:
            if config != "configured_unverified":
                state = config
            elif not context.consent_to_hosted:
                state = "consent_required"
            elif not self._take_rate_slot():
                state = "rate_limited"
            else:
                inference_start = time.perf_counter()
                try:
                    async with asyncio.timeout(self.settings.vision_timeout_seconds):
                        finding = await self._classifier.classify(image, context.crop, context.growth_stage)
                    state = "completed"
                except TimeoutError:
                    state = "timeout"
                except VisionFailure as exc:
                    state = exc.code
                inference_ms = round((time.perf_counter() - inference_start) * 1000, 2)

        summary = summarize_context(context, farm, self.settings, self._soil_thresholds)
        usable = bool(finding and finding.usable and finding.symptoms and finding.region != "unknown")
        detected = finding.detected_crop if usable and finding else None
        conflict = bool(context.crop and detected and context.crop != detected)
        crop = context.crop or detected
        candidates = self._candidates(finding, crop) if usable and crop and not conflict else []
        steps = [
            "Inspect several affected and unaffected plants and record when symptoms appeared.",
            "Ask a local agricultural extension adviser or plant diagnostic clinic to verify the cause before treatment.",
        ]
        if state in ("completed", "not_called") and not usable:
            steps.insert(0, "Take a sharp close-up and a whole-plant photo in even light, including both sides of affected leaves.")
        if conflict:
            summary.considerations.append("The declared crop and possible image crop differ. Confirm crop identity before evaluating conditions.")
        return DiseaseAnalysis(
            analysis_id=uuid4(),
            status=("screened" if usable else "insufficient_image"
                    if state in ("completed", "not_called") else "provider_unavailable"),
            provider_status=state, provider=self.settings.vision_provider, model=self.settings.vision_model or None,
            declared_crop=context.crop, possible_detected_crop=detected,
            visible_symptoms=finding.symptoms if usable and finding else [],
            affected_region=finding.region if usable and finding else "unknown",
            candidate_conditions=candidates,
            alternative_explanations=([value.replace("_", " ") for value in finding.alternatives]
                                      if usable and finding else []),
            possible_nutrient_deficiencies=(
                list(finding.possible_nutrients)
                if usable and finding and "nutrient_stress" in finding.alternatives else []
            ),
            severity=finding.severity if usable and finding else "unknown",
            uncertainty="hypotheses_only" if usable and not conflict else "insufficient_evidence",
            image_quality=image.quality, context=summary,
            evidence=[IPM, *[item.evidence for item in candidates]],
            next_steps=steps, prevention=[
                "Scout regularly and verify the cause before choosing an intervention.",
                "Use healthy planting material and locally appropriate preventive practices as part of integrated pest management.",
            ],
            processing_latency_ms=round((time.perf_counter() - started) * 1000, 2),
            inference_latency_ms=inference_ms, analyzed_at=datetime.now(UTC),
        )

    def _candidates(self, finding: VisionFinding | None, crop: Crop) -> list[DiseaseCandidate]:
        if finding is None:
            return []
        results = []
        for code in dict.fromkeys(finding.candidates):
            reference = self._knowledge.lookup(code, crop)
            if reference:
                results.append(DiseaseCandidate(condition=reference.name, evidence=reference.evidence))
        return results
