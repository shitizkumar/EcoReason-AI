from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from pydantic import Field, field_validator, model_validator

from ecoreason_api.farms import FarmContract, Season

class Evidence(FarmContract):
    title: str
    url: str
    publisher: str | None = None
    publication_year: int | None = None
    section: str | None = None


SOIL_REFERENCE = Evidence(
    title="TNAU soil fertility ratings, table 2",
    url="https://agritech.tnau.ac.in/pdf/2.pdf#page=3",
)
SOIL_REACTION = Evidence(
    title="TNAU soil test rating chart, pH section",
    url="https://agritech.tnau.ac.in/agriculture/agri_soil_rating.html",
)
SALINITY = Evidence(
    title="ICARDA soil analysis manual, salinity of saturation extracts",
    url="https://www.agritech.tnau.ac.in/agriculture/pdf/Soil%2C%20Plant%20and%20Water%20Analysis%20-%20ICARDA%202013.pdf#page=68",
)
ORGANIC_MATTER = Evidence(
    title="TNAU sustainable agriculture guidance",
    url="https://agritech.tnau.ac.in/sustainable_agri/susagri%20_%20Steps%20to%20a%20SA.html",
)
WATER_NEEDS = Evidence(
    title="FAO indicative crop water needs, table 14",
    url="https://www.fao.org/4/s2022e/s2022e07.htm",
)
@dataclass(frozen=True)
class CropGuide:
    name: str
    temperature_c: tuple[float, float, float, float]
    ph: tuple[float, float, float, float]
    preferred_textures: tuple[str, ...]
    water_mm: tuple[int, int]
    ecology_evidence: Evidence


MAIZE = CropGuide(
    name="Maize",
    temperature_c=(10, 18, 33, 47),
    ph=(4.5, 5, 7, 8.5),
    preferred_textures=("loam", "sandy loam", "silt loam", "organic"),
    water_mm=(500, 800),
    ecology_evidence=Evidence(
        title="FAO Ecocrop maize environmental descriptors",
        url="https://ecocrop.apps.fao.org/ecocrop/srv/en/dataSheet?id=238663",
    ),
)
GROUNDNUT = CropGuide(
    name="Groundnut",
    temperature_c=(10, 22, 32, 45),
    ph=(4.5, 5.5, 6.5, 8.5),
    preferred_textures=("loam", "sandy loam", "silt loam"),
    water_mm=(500, 700),
    ecology_evidence=Evidence(
        title="FAO Ecocrop groundnut environmental descriptors",
        url="https://ecocrop.apps.fao.org/ecocrop/srv/en/dataSheet?id=2199",
    ),
)
CROP_GUIDES = (MAIZE, GROUNDNUT)

class RegionalSource(Evidence):
    @field_validator("url")
    @classmethod
    def verified_origin(cls, value: str) -> str:
        url = urlsplit(value)
        host = url.hostname or ""
        domains = ("icar-crida.res.in", "agritech.tnau.ac.in", "pau.edu", "gov.in", "nic.in")
        if url.scheme != "https" or url.netloc != host or not any(
            host == domain or host.endswith("." + domain) for domain in domains
        ):
            raise ValueError("Regional evidence requires an approved HTTPS source.")
        return value


class RegionalWindow(FarmContract):
    season: Season
    months: str = Field(min_length=1, max_length=180)
    irrigation_required: bool | None
    source: RegionalSource | None = None


class RegionalCropGuide(FarmContract):
    name: str = Field(min_length=1, max_length=64)
    windows: list[RegionalWindow] = Field(min_length=1)
    source: RegionalSource
    rotation: str | None = None
    intercrop: str | None = None
    rotation_source: RegionalSource | None = None
    intercrop_source: RegionalSource | None = None
    soil_compatibility: str | None = None
    climate_suitability: str | None = None
    suitability_source: RegionalSource | None = None

    @model_validator(mode="after")
    def validate_windows_and_practices(self):
        keys = {(window.season, window.irrigation_required) for window in self.windows}
        if len(keys) != len(self.windows):
            raise ValueError("Duplicate crop window for the same season and water regime.")
        if bool(self.rotation) != bool(self.rotation_source) or bool(self.intercrop) != bool(self.intercrop_source):
            raise ValueError("Rotation and intercropping examples require their own evidence.")
        if bool(self.soil_compatibility or self.climate_suitability) != bool(self.suitability_source):
            raise ValueError("Qualitative soil and climate guidance requires evidence.")
        return self


class DistrictGuide(FarmContract):
    state: str = Field(min_length=1, max_length=80)
    district: str = Field(min_length=1, max_length=80)
    crops: list[RegionalCropGuide] = Field(min_length=1)
    constraints: list[str] = Field(default_factory=list)
    context_source: RegionalSource | None = None

    @model_validator(mode="after")
    def validate_crops(self):
        if len({crop.name.casefold() for crop in self.crops}) != len(self.crops):
            raise ValueError("Duplicate crop in district.")
        if self.constraints and self.context_source is None:
            raise ValueError("District constraints require evidence.")
        return self


def region_key(state: str, district: str) -> tuple[str, str]:
    return state.strip().casefold(), district.strip().casefold()


class RegionalRegistry(FarmContract):
    version: str = Field(min_length=1, max_length=80)
    districts: list[DistrictGuide] = Field(min_length=1)
    organic_carbon_bands: dict[str, "OrganicCarbonBand"] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_districts(self):
        if len({region_key(item.state, item.district) for item in self.districts}) != len(self.districts):
            raise ValueError("Duplicate state and district in regional registry.")
        return self


class OrganicCarbonBand(FarmContract):
    medium_min_percent: float = Field(ge=0, le=100)
    medium_max_percent: float = Field(ge=0, le=100)
    source: RegionalSource

    @model_validator(mode="after")
    def validate_bounds(self):
        if self.medium_min_percent >= self.medium_max_percent:
            raise ValueError("Organic carbon bounds must be ordered.")
        return self


REGISTRY = RegionalRegistry.model_validate_json(
    (Path(__file__).resolve().parents[1] / "knowledge" / "regional_agriculture.json").read_bytes(),
)
CATALOG_VERSION = REGISTRY.version
DISTRICT_GUIDES = {region_key(item.state, item.district): item for item in REGISTRY.districts}
REGIONAL_CROP_GUIDES = {key: item.crops for key, item in DISTRICT_GUIDES.items()}
CROP_PROFILES = {crop.name.casefold(): crop for crop in CROP_GUIDES}
