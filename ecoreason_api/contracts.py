from pydantic import BaseModel, ConfigDict, Field

from models import EnvironmentalState


class AssessmentInput(EnvironmentalState):
    """Validated measurements for the legacy environmental rules."""

    model_config = ConfigDict(
        extra="forbid",
        allow_inf_nan=False,
        str_strip_whitespace=True,
        str_max_length=100,
        strict=True,
    )

    ph: float | None = Field(default=None, ge=0, le=14)
    organic_carbon: float | None = Field(default=None, ge=0, le=100)
    rainfall_mm: float | None = Field(default=None, ge=0)
    temperature_c: float | None = Field(default=None, ge=-273.15)
    species_richness: int | None = Field(default=None, ge=0)


class Risk(BaseModel):
    id: str
    metrics: list[str]
    reason: str


class Intervention(BaseModel):
    risk: str
    action: str
    metrics: list[str]
    mechanism: str
    horizon: str


class AssessmentResult(BaseModel):
    method: str = "legacy_environmental_rules"
    risks: list[Risk]
    recommendations: list[Intervention]
    limitation: str = (
        "These rules flag patterns in supplied measurements. Missing measurements "
        "can prevent rules from firing. Local agronomic validation is unavailable."
    )
