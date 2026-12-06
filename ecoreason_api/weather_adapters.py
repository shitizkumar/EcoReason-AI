from datetime import UTC, date, datetime, timedelta

from pydantic import ValidationError

from ecoreason_api.climate import (
    NASA_POWER,
    OPEN_METEO,
    ForecastData,
    ForecastKey,
    HistoryRequest,
    WeatherDay,
    WeatherSeries,
)
from ecoreason_api.providers import ProviderUnavailable
from ecoreason_api.upstream import UpstreamJSON

FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
HISTORY_URL = "https://power.larc.nasa.gov/api/temporal/daily/point"
FORECAST_FIELDS = {
    "min_c": ("temperature_2m_min", "°C"),
    "max_c": ("temperature_2m_max", "°C"),
    "rainfall_mm": ("precipitation_sum", "mm"),
    "humidity_percent": ("relative_humidity_2m_mean", "%"),
}
HISTORY_FIELDS = {
    "min_c": "T2M_MIN", "max_c": "T2M_MAX", "rainfall_mm": "PRECTOTCORR", "humidity_percent": "RH2M",
}


class OpenMeteoProvider:
    def __init__(self, http: UpstreamJSON) -> None:
        self._http = http

    async def fetch(self, key: str) -> ForecastData:
        query = ForecastKey.model_validate_json(key)
        payload = await self._http.get(FORECAST_URL, {
            **query.coordinates.model_dump(),
            "timezone": "Asia/Kolkata",
            "daily": ",".join(field for field, _ in FORECAST_FIELDS.values()),
            "past_days": 7,
            "forecast_days": 7,
        })
        try:
            daily = payload["daily"]
            units = payload["daily_units"]
            if payload["timezone"] != "Asia/Kolkata":
                raise ValueError("Unexpected forecast timezone.")
            dates = [date.fromisoformat(day) for day in daily["time"]]
            if len(dates) > 14 or len(dates) != len(set(dates)):
                raise ValueError("Invalid forecast window.")
            for field, unit in FORECAST_FIELDS.values():
                if units[field] != unit or not isinstance(daily[field], list) or len(daily[field]) != len(dates):
                    raise ValueError("Unexpected forecast units or series length.")
            by_date = {
                day: WeatherDay(
                    day=day, **{name: daily[field][i] for name, (field, _) in FORECAST_FIELDS.items()}
                )
                for i, day in enumerate(dates)
            }
            today = query.issued_for_day
            recent_days = [by_date.get(today + timedelta(days=i), WeatherDay(day=today + timedelta(days=i)))
                           for i in range(-7, 0)]
            future_days = [by_date.get(today + timedelta(days=i), WeatherDay(day=today + timedelta(days=i)))
                           for i in range(7)]
            if not any(
                getattr(day, field) is not None
                for day in (*recent_days, *future_days) for field in FORECAST_FIELDS
            ):
                raise ValueError("Forecast has no measurements in requested window.")
        except (TypeError, KeyError, ValueError, ValidationError):
            raise ProviderUnavailable("Open-Meteo returned an invalid or empty forecast.") from None

        metadata = dict(source=OPEN_METEO.title, timezone="Asia/Kolkata", retrieved_at=datetime.now(UTC))
        return ForecastData(
            recent=WeatherSeries(kind="recent_model", days=recent_days, **metadata),
            forecast=WeatherSeries(kind="forecast", days=future_days, **metadata),
        )


class NasaPowerProvider:
    def __init__(self, http: UpstreamJSON) -> None:
        self._http = http

    async def fetch(self, key: str) -> WeatherSeries:
        query = HistoryRequest.model_validate_json(key)
        payload = await self._http.get(HISTORY_URL, {
            **query.coordinates.model_dump(),
            "parameters": ",".join(HISTORY_FIELDS.values()),
            "community": "AG",
            "start": query.start.strftime("%Y%m%d"),
            "end": query.end.strftime("%Y%m%d"),
            "time-standard": "UTC",
            "format": "JSON",
        })
        try:
            values = payload["properties"]["parameter"]
            header = payload["header"]
            if header.get("time_standard") != "UTC":
                raise ValueError("Unexpected historical timezone.")
            fill = header["fill_value"]
            if isinstance(fill, bool) or not isinstance(fill, (float, int)):
                raise ValueError("Unexpected missing data marker.")
            days = []
            for index in range((query.end - query.start).days + 1):
                day = query.start + timedelta(days=index)
                encoded = day.strftime("%Y%m%d")
                readings = {}
                for name, field in HISTORY_FIELDS.items():
                    value = values[field].get(encoded)
                    readings[name] = None if value == fill else value
                days.append(WeatherDay(day=day, **readings))
            if not any(getattr(day, field) is not None for day in days for field in HISTORY_FIELDS):
                raise ValueError("Historical data is empty.")
        except (AttributeError, TypeError, KeyError, ValueError):
            raise ProviderUnavailable("NASA POWER returned invalid or empty historical data.") from None
        return WeatherSeries(
            kind="historical_grid", source=NASA_POWER.title, timezone="UTC",
            retrieved_at=datetime.now(UTC), days=days,
        )
