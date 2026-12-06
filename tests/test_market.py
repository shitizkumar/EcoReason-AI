import logging
from decimal import Decimal

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from ecoreason_api.main import create_app
from ecoreason_api.market import ProfitRequest, compare_profit
from ecoreason_api.settings import Settings

QUERY = {"state": "Tamil Nadu", "district": "Coimbatore", "mandi": "Coimbatore", "commodity": "Maize"}
SCENARIO = {
    "crop": "Maize", "area": 2, "area_unit": "acre", "expected_yield": 20,
    "yield_mass_unit": "quintal", "yield_basis": "per_acre", "price": 2500,
    "price_unit": "quintal", "cultivation_cost": 30000, "cost_basis": "per_acre",
}


def test_all_financial_metrics_and_unit_conversion():
    metric_scenario = {
        **SCENARIO, "crop": "Groundnut", "area": "0.809371", "area_unit": "ha",
        "expected_yield": 4000, "yield_mass_unit": "kg", "yield_basis": "total",
        "price": 24, "price_unit": "kg", "cultivation_cost": 60000, "cost_basis": "total",
    }
    comparison = compare_profit(ProfitRequest(
        scenarios=[metric_scenario, SCENARIO], price_changes_percent=[-20, 20]
    ))
    maize, groundnut = comparison.scenarios
    assert maize.crop == "Maize"
    assert maize.area_ha == Decimal("0.80937128448")
    assert maize.expected_yield_kg == 4000
    assert maize.price_inr_per_kg == 25
    assert maize.gross_revenue_inr == 100000
    assert maize.cultivation_cost_inr == 60000
    assert maize.net_profit_inr == 40000
    assert maize.roi_percent == Decimal("66.67")
    assert maize.break_even_price_inr_per_kg == 15
    assert maize.break_even_yield_kg == 2400
    assert [case.net_profit_inr for case in maize.price_sensitivity] == [20000, 60000]
    assert groundnut.net_profit_inr == 36000


def test_zero_denominators_and_per_hectare_cost():
    empty = {**SCENARIO, "expected_yield": 0, "price": 0, "cultivation_cost": 0}
    hectare = {
        **SCENARIO, "crop": "Wheat", "area": 2, "area_unit": "ha",
        "cost_basis": "per_ha", "yield_basis": "per_ha",
    }
    wheat, no_inputs = compare_profit(ProfitRequest(scenarios=[empty, hectare])).scenarios
    assert wheat.expected_yield_kg == 4000
    assert wheat.cultivation_cost_inr == 60000
    assert no_inputs.roi_percent is None
    assert no_inputs.break_even_price_inr_per_kg is None
    assert no_inputs.break_even_yield_kg is None


def _row(**overrides):
    return {
        **QUERY, "market": "Coimbatore", "variety": "Local", "grade": "FAQ",
        "arrival_date": "03/06/2025", "min_price": "2000", "modal_price": "2300", "max_price": "2400",
        **overrides,
    }


def _user_price(day, modal, price_unit="quintal", **overrides):
    return {
        **QUERY, "arrival_date": day, "minimum": modal, "modal": modal, "maximum": modal,
        "price_unit": price_unit, **overrides,
    }


def test_market_page_filters_and_credentials_are_protected(tmp_path, caplog):
    caplog.set_level(logging.INFO, logger="httpx")
    calls = []
    secret = "test-secret-never-log"

    def respond(request):
        calls.append(request)
        assert request.url.host == "api.data.gov.in"
        assert request.url.params["api-key"] == secret
        assert request.url.params["filters[state]"] == "Tamil Nadu"
        assert request.url.params["filters[district]"] == "Coimbatore"
        assert request.url.params["filters[market]"] == "Coimbatore"
        assert request.url.params["filters[commodity]"] == "Maize"
        rows = [
            _row(), _row(arrival_date="01/06/2025", modal_price="2100"),
            _row(state="Punjab"), _row(modal_price="2600"),
        ]
        return httpx.Response(200, json={"records": rows, "total": "6"})

    settings = Settings(database_path=tmp_path / "test.db", data_gov_api_key=SecretStr(secret))
    with TestClient(create_app(settings, outbound_transport=httpx.MockTransport(respond))) as client:
        first = client.post("/api/v1/market/prices", json={**QUERY, "limit": 4})
        filtered = client.post("/api/v1/market/prices", json={**QUERY, "limit": 4, "start": "2025-06-03"})
    assert first.status_code == 200
    assert secret not in first.text and secret not in caplog.text
    assert "HTTP Request: GET https://api.data.gov.in" in caplog.text
    result = first.json()
    assert len(calls) == 1
    assert result["source_kind"] == "provider_reported"
    assert result["rejected_records"] == 2
    assert result["next_offset"] == 4
    assert result["latest_arrival_date_on_page"] == "2025-06-03"
    assert result["reported_today_records"] == 0
    assert result["historical_records"] == 2
    assert result["future_dated_records"] == 0
    assert result["prices"][0]["modal_inr_per_kg"] == "23"
    assert result["trends"][0]["modal_change_inr_per_kg"] == "2.00"
    assert len(filtered.json()["prices"]) == 1


@pytest.mark.parametrize("status", [401, 503, 429, 302])
def test_market_failures_explicitly_use_user_data(tmp_path, status):
    calls = []

    def respond(request):
        calls.append(request)
        return httpx.Response(status, headers={
            "Location": "https://example.invalid/",
            "Retry-After": "0",
        })

    settings = Settings(
        database_path=tmp_path / "test.db", provider_attempts=2, data_gov_api_key=SecretStr("test-key")
    )
    with TestClient(create_app(settings, outbound_transport=httpx.MockTransport(respond))) as client:
        result = client.post("/api/v1/market/prices", json={
            **QUERY, "supplied_source": "User export",
            "supplied_prices": [_user_price("2025-06-01", 2200), _user_price("2025-06-02", 24, "kg")],
        }).json()
    assert len(calls) == (2 if status in (429, 503) else 1)
    assert result["source_kind"] == "user_provided"
    assert result["source"] == "User export"
    assert result["detail"] == "Data.gov.in market prices are unavailable."
    assert result["trends"][0]["modal_change_inr_per_kg"] == "2.00"
    assert result["evidence"] is None


def test_market_missing_key_and_invalid_inputs(tmp_path):
    def unexpected(_request):
        raise AssertionError("Outbound market requests require an enabled source and credential.")

    with TestClient(create_app(
        Settings(database_path=tmp_path / "test.db"), outbound_transport=httpx.MockTransport(unexpected)
    )) as client:
        result = client.post("/api/v1/market/prices", json=QUERY).json()
        assert result["status"] == "unavailable" and result["prices"] == []
        manual = client.post("/api/v1/market/prices", json={
            **QUERY, "source_mode": "user_provided", "supplied_source": "User receipts",
            "supplied_prices": [_user_price("2025-06-01", 2200)], "start": "2025-06-02",
        }).json()
        assert manual["status"] == "no_data" and manual["source_kind"] == "user_provided"
        for override in ({"price_unit": "ton"}, {"price": "-1"}, {"area": 0}, {"currency": "USD"}):
            invalid = client.post("/api/v1/market/profitability", json={
                "scenarios": [{**SCENARIO, **override}]
            })
            assert invalid.status_code == 422
        calculated = client.post("/api/v1/market/profitability", json={"scenarios": [SCENARIO]})
        assert calculated.json()["scenarios"][0]["gross_revenue_inr"] == "100000.00"
