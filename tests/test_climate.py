import asyncio
from datetime import date, timedelta

import httpx
from fastapi.testclient import TestClient

from ecoreason_api.climate import ClimateRequest, HistoryRequest, assess_climate, india_today, summarize_history
from ecoreason_api.main import create_app
from ecoreason_api.settings import Settings
from ecoreason_api.weather_adapters import FORECAST_FIELDS

COORDINATES = {"latitude": 11.0168, "longitude": 76.9558}


def _observations(rain=1):
    return [
        {"day": (date(2025, 6, 1) + timedelta(days=i)).isoformat(),
         "max_c": 34, "min_c": 12, "humidity_percent": 70, "rainfall_mm": rain}
        for i in range(7)
    ]


def test_risk_windows_crop_thresholds_and_units():
    request = ClimateRequest(
        coordinates=COORDINATES, crop="Maize", growth_stage="flowering",
        observations=_observations(), observation_source="Test rain gauge",
    )
    result = assess_climate(request, None, Settings())
    window = result.windows[0]
    assert window.series.kind == "user_observations"
    assert window.mean_relative_humidity_percent == 70
    heat, cold, dryness, heavy = window.indicators
    assert (heat.status, heat.threshold, heat.unit) == ("flagged", 33, "°C")
    assert (cold.status, dryness.status, dryness.value) == ("flagged", "flagged", 7)
    assert heavy.status == "below_threshold"
    assert any("flowering" in note for note in result.crop_stage_considerations)
    assert result.forecast_status == "unavailable"


def test_missing_rain_prevents_dry_classification_and_preserves_heavy_alert():
    observations = _observations()
    observations[0]["rainfall_mm"] = None
    observations[-1]["rainfall_mm"] = 55
    request = ClimateRequest(
        coordinates=COORDINATES, observations=observations, observation_source="Test gauge"
    )
    result = assess_climate(request, None, Settings(climate_heavy_daily_rain_mm=55))
    _, _, dryness, heavy = result.windows[0].indicators
    assert dryness.status == "insufficient_data"
    assert dryness.days_with_data == 6
    assert heavy.status == "flagged"
    observations = _observations()
    observations[-1]["day"] = "2025-06-08"
    request = ClimateRequest(
        coordinates=COORDINATES, observations=observations, observation_source="Test gauge"
    )
    assert assess_climate(request, None, Settings()).windows[0].indicators[2].value is None


def _forecast(day):
    daily = {"time": [(day + timedelta(days=i)).isoformat() for i in range(-7, 7)]}
    for name, (source_field, _) in FORECAST_FIELDS.items():
        daily[source_field] = [{"min_c": 20, "max_c": 30, "rainfall_mm": 0, "humidity_percent": 80}[name]] * 14
    return {
        "timezone": "Asia/Kolkata", "daily": daily,
        "daily_units": {field: unit for field, unit in FORECAST_FIELDS.values()},
    }


def test_forecast_adapter_retry_cache_and_source_separation(tmp_path, monkeypatch):
    day = date(2025, 6, 11)
    monkeypatch.setattr("ecoreason_api.main.india_today", lambda: day)
    calls = []

    def respond(request):
        calls.append(request)
        assert request.url.host == "api.open-meteo.com"
        assert request.url.params["timezone"] == "Asia/Kolkata"
        if len(calls) == 1:
            return httpx.Response(429, headers={"Retry-After": "0"})
        return httpx.Response(200, json=_forecast(day))

    with TestClient(create_app(
        Settings(database_path=tmp_path / "test.db"), outbound_transport=httpx.MockTransport(respond)
    )) as client:
        body = {"coordinates": COORDINATES, "crop": "Maize", "state": "Tamil Nadu"}
        first = client.post("/api/v1/climate/assess", json=body).json()
        second = client.post("/api/v1/climate/assess", json=body).json()
    assert len(calls) == 2
    assert first == second
    assert first["forecast_status"] == "available"
    recent, forecast = first["windows"]
    assert recent["series"]["kind"] == "recent_model"
    assert recent["series"]["days"][-1]["day"] == "2025-06-10"
    assert forecast["series"]["kind"] == "forecast"
    assert forecast["series"]["days"][0]["day"] == "2025-06-11"
    assert forecast["series"]["retrieved_at"]
    assert any("supplemental irrigation" in text for text in first["irrigation_considerations"])


def test_forecast_provider_timeout_has_observation_fallback(tmp_path):
    async def unavailable(_request):
        await asyncio.Event().wait()

    with TestClient(create_app(
        Settings(database_path=tmp_path / "test.db", provider_timeout_seconds=0.025),
        outbound_transport=httpx.MockTransport(unavailable),
    )) as client:
        response = client.post("/api/v1/climate/assess", json={
            "coordinates": COORDINATES, "observations": _observations(), "observation_source": "Own gauge",
        })
    assert response.status_code == 200
    result = response.json()
    assert result["forecast_status"] == "unavailable"
    assert result["detail"] == "Open-Meteo forecast is unavailable."
    assert [window["series"]["kind"] for window in result["windows"]] == ["user_observations"]


def test_forecast_rejects_wrong_upstream_units(tmp_path):
    day = india_today()
    payload = _forecast(day)
    payload["daily_units"]["precipitation_sum"] = "inch"
    with TestClient(create_app(
        Settings(database_path=tmp_path / "test.db"),
        outbound_transport=httpx.MockTransport(lambda _: httpx.Response(200, json=payload)),
    )) as client:
        result = client.post("/api/v1/climate/assess", json={"coordinates": COORDINATES}).json()
    assert result["forecast_status"] == "unavailable"
    assert result["windows"] == []


def test_history_missing_values_and_date_validation(tmp_path):
    def respond(request):
        assert request.url.host == "power.larc.nasa.gov"
        assert request.url.params["time-standard"] == "UTC"
        assert request.url.params["start"] == "20250601"
        return httpx.Response(200, json={
            "header": {"fill_value": -999.0, "time_standard": "UTC"},
            "properties": {"parameter": {
                "T2M_MIN": {"20250601": 20, "20250602": 22},
                "T2M_MAX": {"20250601": 30, "20250602": 34},
                "PRECTOTCORR": {"20250601": 2, "20250602": -999},
                "RH2M": {"20250601": 70, "20250602": 80},
            }},
        })

    with TestClient(create_app(
        Settings(database_path=tmp_path / "test.db"), outbound_transport=httpx.MockTransport(respond)
    )) as client:
        query = {"coordinates": COORDINATES, "start": "2025-06-01", "end": "2025-06-02"}
        result = client.post("/api/v1/climate/history", json=query).json()
        assert client.post("/api/v1/climate/history", json={**query, "end": "2024-06-02"}).status_code == 422
        assert client.post("/api/v1/climate/assess", json={"coordinates": {"latitude": 100, "longitude": 1}}).status_code == 422
    assert result["status"] == "partial"
    assert result["series"]["kind"] == "historical_grid"
    assert result["coverage_days"]["rainfall_mm"] == 1
    assert result["rainfall_total_mm"] is None
    assert result["mean_daily_max_c"] == 32
    assert summarize_history(HistoryRequest(**query), None).status == "unavailable"
