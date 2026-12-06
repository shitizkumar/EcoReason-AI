from datetime import date, datetime, timedelta, timezone
from statistics import mean
from typing import Literal

from pydantic import Field, model_validator

from ecoreason_api.agronomy import CROP_GUIDES, WATER_NEEDS, Evidence
from ecoreason_api.farms import Coordinates, FarmContract, Label, Percent
from ecoreason_api.settings import Settings

INDIA_TIME = timezone(timedelta(hours=5, minutes=30), name="IST")
OPEN_METEO = Evidence(title="Open-Meteo Weather Forecast API", url="https://open-meteo.com/en/docs")
NASA_POWER = Evidence(
    title="NASA POWER Daily API",
    url="https://power.larc.nasa.gov/docs/services/api/temporal/daily/",
)
IRRIGATION = Evidence(
    title="FAO guidance on effective rainfall and irrigation",
    url="https://www.fao.org/4/s2022e/s2022e08.htm",
)
MAIZE_FLOWERING = Evidence(
    title="FAO maize crop compendium, flowering water stress",
    url="https://www.fao.org/fileadmin/user_upload/inpho/docs/Post_Harvest_Compendium_-_MAIZE.pdf#page=38",
)


def india_today() -> date:
    return datetime.now(INDIA_TIME).date()


class WeatherDay(FarmContract):
    day: date = Field(strict=False)
    min_c: float | None = Field(default=None, ge=-100, le=70)
    max_c: float | None = Field(default=None, ge=-100, le=70)
    rainfall_mm: float | None = Field(default=None, ge=0, le=3000)
    humidity_percent: Percent | None = None

    @model_validator(mode="after")
    def validate_temperature(self) -> "WeatherDay":
        if self.min_c is not None and self.max_c is not None and self.min_c > self.max_c:
            raise ValueError("Minimum temperature exceeds maximum temperature.")
        return self


class ForecastKey(FarmContract):
    coordinates: Coordinates
    issued_for_day: date = Field(strict=False)


class ClimateRequest(FarmContract):
    coordinates: Coordinates
    state: Label | None = None
    district: Label | None = None
    crop: Label | None = None
    growth_stage: Literal["sowing", "vegetative", "flowering", "yield_formation", "maturity"] | None = None
    observations: list[WeatherDay] = Field(default_factory=list, max_length=7)
    observation_source: Label | None = None

    @model_validator(mode="after")
    def validate_observations(self) -> "ClimateRequest":
        if self.observations:
            dates = {reading.day for reading in self.observations}
            if not self.observation_source or len(dates) != len(self.observations) or max(dates) >= india_today():
                raise ValueError("Observations need a source and unique completed local dates.")
        return self


class HistoryRequest(FarmContract):
    coordinates: Coordinates
    start: date = Field(strict=False)
    end: date = Field(strict=False)

    @model_validator(mode="after")
    def validate_history_window(self) -> "HistoryRequest":
        if not date(1981, 1, 1) <= self.start <= self.end < india_today():
            raise ValueError("Use historical dates from 1981 through yesterday.")
        if (self.end - self.start).days >= 366:
            raise ValueError("History is limited to 366 days per request.")
        return self


class WeatherSeries(FarmContract):
    kind: Literal["recent_model", "forecast", "user_observations", "historical_grid"]
    source: str
    timezone: str
    retrieved_at: datetime | None = None
    days: list[WeatherDay]


class ForecastData(FarmContract):
    recent: WeatherSeries
    forecast: WeatherSeries


class ClimateIndicator(FarmContract):
    indicator: str
    status: Literal["flagged", "below_threshold", "insufficient_data"]
    value: float | None
    unit: str
    rule: str
    threshold: float
    days_with_data: int


class ClimateWindow(FarmContract):
    series: WeatherSeries
    indicators: list[ClimateIndicator]
    mean_relative_humidity_percent: float | None
    humidity_days: int


class ClimateAssessment(FarmContract):
    forecast_status: Literal["available", "partial", "unavailable"]
    detail: str | None = None
    windows: list[ClimateWindow]
    crop_stage_considerations: list[str]
    irrigation_considerations: list[str]
    sowing_considerations: list[str]
    evidence: list[Evidence]
    limitations: list[str]


class ClimateHistory(FarmContract):
    status: Literal["available", "partial", "unavailable"]
    detail: str | None = None
    start: date
    end: date
    series: WeatherSeries | None
    mean_daily_max_c: float | None
    mean_daily_min_c: float | None
    mean_relative_humidity_percent: float | None
    rainfall_total_mm: float | None
    coverage_days: dict[str, int]
    evidence: Evidence = NASA_POWER
    limitation: str = "NASA POWER is gridded historical data. A requested window is not a climatological baseline."


def _indicator(
    name: str, values: list[float], threshold: float, unit: str, days: list[WeatherDay],
    *, low: bool = False, weekly: bool = False,
) -> ClimateIndicator:
    if weekly:
        complete = len(values) == len(days) == 7 and (days[-1].day - days[0].day).days == 6
        value = sum(values) if complete else None
    else:
        value = (min(values) if low else max(values)) if values else None
    flagged = value is not None and (value < threshold if low else value >= threshold)
    status = "flagged" if flagged else "insufficient_data"
    if value is not None and not flagged and len(values) == len(days):
        status = "below_threshold"
    return ClimateIndicator(
        indicator=name, status=status, value=value, unit=unit, threshold=threshold,
        rule=("7-day total <" if weekly else "Daily minimum <" if low else "Daily maximum ≥"),
        days_with_data=len(values),
    )


def _values(series: WeatherSeries, field: str) -> list[float]:
    return [getattr(day, field) for day in series.days if getattr(day, field) is not None]


def screen_weather_window(window: WeatherSeries, settings: Settings, crop: str | None) -> ClimateWindow:
    guide = next((item for item in CROP_GUIDES if item.name.casefold() == (crop or "").casefold()), None)
    heat = min(settings.climate_heat_c, guide.temperature_c[2]) if guide else settings.climate_heat_c
    cold = max(settings.climate_cold_c, guide.temperature_c[1]) if guide else settings.climate_cold_c
    maxima = _values(window, "max_c")
    minima = _values(window, "min_c")
    rain = _values(window, "rainfall_mm")
    humidity = _values(window, "humidity_percent")
    return ClimateWindow(
        series=window, mean_relative_humidity_percent=round(mean(humidity), 1) if humidity else None,
        humidity_days=len(humidity),
        indicators=[
            _indicator("heat_stress_screen", maxima, heat, "°C", window.days),
            _indicator("cold_stress_screen", minima, cold, "°C", window.days, low=True),
            _indicator("low_rainfall_drought_screen", rain, settings.climate_low_weekly_rain_mm,
                       "mm", window.days, low=True, weekly=True),
            _indicator("excessive_rainfall_screen", rain, settings.climate_heavy_daily_rain_mm,
                       "mm", window.days),
        ],
    )


def assess_climate(
    request: ClimateRequest, data: ForecastData | None, settings: Settings, detail: str | None = None
) -> ClimateAssessment:
    guide = next((item for item in CROP_GUIDES if item.name.casefold() == (request.crop or "").casefold()), None)
    series = [data.recent, data.forecast] if data else []
    if request.observations:
        series.append(WeatherSeries(
            kind="user_observations", source=request.observation_source or "User",
            timezone="Asia/Kolkata", days=sorted(request.observations, key=lambda item: item.day),
        ))

    windows = [screen_weather_window(window, settings, request.crop) for window in series]

    evidence = [OPEN_METEO, WATER_NEEDS, IRRIGATION]
    crop_notes = []
    if guide:
        evidence.append(guide.ecology_evidence)
        crop_notes.append(f"{guide.name} temperature alerts use its reference optimum with the configured screening cutoffs.")
    elif request.crop:
        crop_notes.append("A crop-specific profile is unavailable. General temperature cutoffs apply.")
    if guide and guide.name == "Maize" and request.growth_stage == "flowering":
        crop_notes.append("At maize flowering, prioritize checking root-zone moisture because water stress is especially consequential.")
        evidence.append(MAIZE_FLOWERING)
    forecast_flags = {item.indicator for window in windows if window.series.kind == "forecast"
                      for item in window.indicators if item.status == "flagged"}
    irrigation = ["Check root-zone moisture and account for effective rainfall before scheduling irrigation."]
    sowing = ["Match the local sowing calendar and check field moisture and trafficability before planting."]
    if "low_rainfall_drought_screen" in forecast_flags:
        irrigation.append("Review supplemental irrigation availability during the forecast dry window.")
    if "excessive_rainfall_screen" in forecast_flags:
        sowing.append("Recheck the forecast and drainage before sowing or harvesting in the heavy-rain window.")
    status = "unavailable"
    if data:
        complete = all(
            len(window.days) == 7 and all(len(_values(window, field)) == 7
                                         for field in ("min_c", "max_c", "rainfall_mm", "humidity_percent"))
            for window in (data.recent, data.forecast)
        )
        status = "available" if complete else "partial"
    return ClimateAssessment(
        forecast_status=status, detail=detail, windows=windows,
        crop_stage_considerations=crop_notes, irrigation_considerations=irrigation,
        sowing_considerations=sowing, evidence=evidence,
        limitations=[
            "Indicators are heuristic screening flags. They do not establish crop damage, flooding or drought.",
            "Dryness uses a complete seven-day precipitation window. Soil water, evapotranspiration and seasonal anomalies are excluded.",
            "Weather model output is gridded. User observations have caller-supplied provenance. Humidity is descriptive.",
            "State and district are context supplied by the caller. Weather lookup uses coordinates.",
        ],
    )


def summarize_history(
    request: HistoryRequest, series: WeatherSeries | None, detail: str | None = None
) -> ClimateHistory:
    fields = ("min_c", "max_c", "rainfall_mm", "humidity_percent")
    values = {field: _values(series, field) if series else [] for field in fields}
    counts = {field: len(items) for field, items in values.items()}
    expected = (request.end - request.start).days + 1
    averages = {field: round(mean(items), 2) if items else None for field, items in values.items()}
    status = "unavailable"
    if any(counts.values()):
        status = "available" if all(count == expected for count in counts.values()) else "partial"
    return ClimateHistory(
        status=status, detail=detail, start=request.start, end=request.end, series=series,
        mean_daily_max_c=averages["max_c"], mean_daily_min_c=averages["min_c"],
        mean_relative_humidity_percent=averages["humidity_percent"],
        rainfall_total_mm=round(sum(values["rainfall_mm"]), 2) if counts["rainfall_mm"] == expected else None,
        coverage_days=counts,
    )
