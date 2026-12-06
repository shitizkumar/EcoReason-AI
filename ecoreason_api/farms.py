from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from ecoreason_api.geometries import Boundary


class FarmContract(BaseModel):
    model_config = ConfigDict(
        extra="forbid", strict=True, allow_inf_nan=False, str_strip_whitespace=True
    )


Label = Annotated[str, Field(min_length=1, max_length=120)]
NonNegative = Annotated[float, Field(ge=0)]
Percent = Annotated[float, Field(ge=0, le=100)]
Season = Literal["Kharif", "Rabi", "Zaid"]


class Provenance(FarmContract):
    kind: Literal["measured", "estimated", "user_reported", "demonstration"]
    source: Label
    observed_at: AwareDatetime | None = Field(default=None, strict=False)


class SoilSample(FarmContract):
    provenance: Provenance
    ph: float | None = Field(default=None, ge=0, le=14)
    nitrogen: NonNegative | None = None
    phosphorus: NonNegative | None = None
    potassium: NonNegative | None = None
    nutrient_unit: Literal["mg/kg", "kg/ha"] | None = None
    nitrogen_method: Literal["alkaline_permanganate", "other"] | None = None
    phosphorus_method: Literal["olsen", "bray", "other"] | None = None
    potassium_method: Literal["ammonium_acetate", "other"] | None = None
    organic_carbon_percent: Percent | None = None
    moisture_percent: Percent | None = None
    moisture_basis: Literal["volumetric", "gravimetric"] | None = None
    electrical_conductivity_ds_m: NonNegative | None = None
    conductivity_method: Literal["saturation_extract", "other"] | None = None

    @model_validator(mode="after")
    def validate_units(self) -> "SoilSample":
        nutrients_present = any(
            value is not None for value in (self.nitrogen, self.phosphorus, self.potassium)
        )
        if nutrients_present != (self.nutrient_unit is not None):
            raise ValueError("Provide a nutrient unit with N, P or K measurements.")
        if (self.moisture_percent is None) != (self.moisture_basis is None):
            raise ValueError("Provide the moisture basis with a moisture percentage.")
        for measurement, method in (
            (self.nitrogen, self.nitrogen_method),
            (self.phosphorus, self.phosphorus_method),
            (self.potassium, self.potassium_method),
            (self.electrical_conductivity_ds_m, self.conductivity_method),
        ):
            if measurement is None and method is not None:
                raise ValueError("A test method requires a corresponding measurement.")
        return self


class Coordinates(FarmContract):
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)


class FarmProfile(FarmContract):
    name: Label
    state: Label
    district: Label
    coordinates: Coordinates | None = None
    area: float = Field(gt=0)
    area_unit: Literal["acre", "ha"]
    irrigation_available: bool | None = None
    season: Season | None = None
    soil_type: Label | None = None
    soil: SoilSample | None = None
    boundary: Boundary | None = None


class FarmRecord(FarmProfile):
    id: UUID


class FarmPage(FarmContract):
    items: list[FarmRecord]
    next_offset: int | None = None
