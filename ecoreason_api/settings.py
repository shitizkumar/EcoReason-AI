import os
from pathlib import Path
from typing import Literal

from dotenv import dotenv_values
from pydantic import BaseModel, ConfigDict, Field, SecretStr, model_validator


ROOT_ENV_FILE = Path(__file__).resolve().parents[1] / ".env"


class Settings(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True)

    database_path: Path = Path(".ecoreason/farms.sqlite3")
    provider_timeout_seconds: float = Field(default=5, gt=0, le=60)
    provider_concurrency: int = Field(default=4, ge=1, le=32)
    cache_ttl_seconds: float = Field(default=300, gt=0, le=86400)
    cache_max_entries: int = Field(default=256, ge=1, le=4096)
    provider_attempts: int = Field(default=3, ge=1, le=4)
    open_meteo_enabled: bool = True
    nasa_power_enabled: bool = True
    data_gov_api_key: SecretStr | None = None
    climate_heat_c: float = Field(default=35, ge=25, le=55)
    climate_cold_c: float = Field(default=8, ge=-10, le=20)
    climate_low_weekly_rain_mm: float = Field(default=10, gt=0, le=50)
    climate_heavy_daily_rain_mm: float = Field(default=50, ge=25, le=200)
    vision_provider: Literal["disabled", "groq"] = "disabled"
    vision_api_key: SecretStr | None = None
    vision_model: str = Field(default="", max_length=100, pattern=r"^[a-zA-Z0-9._/-]*$")
    vision_timeout_seconds: float = Field(default=15, gt=0, le=60)
    vision_upload_timeout_seconds: float = Field(default=15, gt=0, le=60)
    vision_max_tokens: int = Field(default=512, ge=128, le=2048)
    vision_max_image_bytes: int = Field(default=4_194_304, ge=1024, le=8_388_608)
    vision_max_pixels: int = Field(default=12_000_000, ge=4096, le=16_000_000)
    vision_max_edge: int = Field(default=6000, ge=64, le=8192)
    vision_concurrency: int = Field(default=2, ge=1, le=4)
    vision_requests_per_minute: int = Field(default=6, ge=1, le=60)
    geo_provider: Literal["disabled", "planetary_computer", "copernicus"] = "planetary_computer"
    geo_copernicus_fallback: bool = False
    geo_catalog_searches_per_minute: int = Field(default=15, ge=1, le=15)
    geo_max_area_ha: float = Field(default=50_000, gt=0, le=100_000)
    geo_max_edge: int = Field(default=4096, ge=16, le=8192)
    geo_max_pixels: int = Field(default=4_194_304, ge=256, le=8_388_608)
    geo_max_upload_bytes: int = Field(default=33_554_432, ge=4096, le=67_108_864)
    geo_max_decoded_bytes: int = Field(default=134_217_728, ge=4096, le=268_435_456)
    geo_concurrency: int = Field(default=1, ge=1, le=3)
    geo_upload_timeout_seconds: float = Field(default=20, gt=0, le=90)
    geo_processing_timeout_seconds: float = Field(default=60, gt=0, le=90)
    geo_range_timeout_seconds: float = Field(default=12, gt=0, le=60)
    geo_min_common_coverage: float = Field(default=0.6, gt=0, le=1)
    geo_ndvi_sparse_cutoff: float = Field(default=0.2, ge=-1, lt=1)
    geo_ndvi_dense_cutoff: float = Field(default=0.6, gt=-1, le=1)
    twin_concurrency: int = Field(default=2, ge=1, le=8)
    twin_max_body_bytes: int = Field(default=1_048_576, ge=4096, le=2_097_152)
    twin_body_timeout_seconds: float = Field(default=10, gt=0, le=60)
    knowledge_database_path: Path | None = None
    knowledge_model_path: Path | None = None
    knowledge_model_revision: str = Field(default="local-v1", min_length=1, max_length=80)
    knowledge_chunk_words: int = Field(default=75, ge=8, le=200)
    knowledge_overlap_words: int = Field(default=15, ge=0, le=80)
    knowledge_semantic_minimum: float = Field(default=0.55, gt=0, le=1)
    knowledge_hybrid_enabled: bool = False
    copilot_provider: Literal["disabled", "groq"] = "disabled"
    copilot_api_key: SecretStr | None = None
    copilot_model: str = Field(default="", max_length=100, pattern=r"^[a-zA-Z0-9._/-]*$")
    copilot_timeout_seconds: float = Field(default=60, gt=0, le=90)
    copilot_tool_timeout_seconds: float = Field(default=45, gt=0, le=60)
    copilot_max_tools: int = Field(default=3, ge=1, le=5)
    copilot_concurrency: int = Field(default=2, ge=1, le=8)
    copilot_max_sessions: int = Field(default=128, ge=1, le=1024)
    copilot_session_ttl_seconds: float = Field(default=1800, gt=0, le=86400)
    copilot_hosted_requests_per_minute: int = Field(default=6, ge=1, le=30)
    cors_origins: str = Field(
        default="http://localhost:5173,http://127.0.0.1:5173", max_length=2048,
    )

    @model_validator(mode="after")
    def check_ndvi_ranges(self) -> "Settings":
        if self.geo_ndvi_sparse_cutoff >= self.geo_ndvi_dense_cutoff:
            raise ValueError("NDVI screening cutoffs must be in increasing order.")
        if self.knowledge_overlap_words >= self.knowledge_chunk_words:
            raise ValueError("Knowledge overlap must be smaller than the chunk size.")
        return self

    @classmethod
    def from_environment(cls) -> "Settings":
        file_values = dotenv_values(ROOT_ENV_FILE, interpolate=False)
        values = {}
        for name in cls.model_fields:
            variable = f"ECOREASON_{name.upper()}"
            value = os.environ.get(variable, file_values.get(variable))
            if value is not None and (value.strip() or not name.endswith(("_api_key", "_path"))):
                values[name] = value
        return cls.model_validate(values)
