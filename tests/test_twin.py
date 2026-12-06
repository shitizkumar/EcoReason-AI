import asyncio
from threading import Event
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient

from ecoreason_api.main import create_app
from ecoreason_api.settings import Settings
from ecoreason_api.sustainability import EcoPolicy, EcoWeights, SustainabilityInputs, assess_sustainability

PROFILE = {
    "name": "Twin test farm", "state": "Tamil Nadu", "district": "Coimbatore",
    "area": 2, "area_unit": "acre", "season": "Kharif", "irrigation_available": True, "soil_type": "loam",
    "soil": {"provenance": {"kind": "measured", "source": "Soil laboratory", "observed_at": "2024-01-01T08:00:00Z"},
             "ph": 6, "organic_carbon_percent": 0.6},
}
ECONOMICS = {
    "expected_yield": 20, "yield_mass_unit": "quintal", "yield_basis": "per_acre",
    "price": 2500, "price_unit": "quintal", "cultivation_cost": 30000, "cost_basis": "per_acre",
}
ASSUMPTIONS = {
    "name": "Maize baseline", "crop": "Maize", "economics": ECONOMICS,
    "average_growing_temperature_c": 28, "growing_period_rainfall_mm": 400,
}
MANAGEMENT = {
    "provenance": {"kind": "user_reported", "source": "Farm records"},
    "protective_cover_percent": 50, "habitat_area_percent": 10,
}
ACTIVE_WEIGHTS = {"profitability": 2, "water_efficiency": 1, "soil_suitability": 0,
                  "climate_resilience": 0, "sustainability": 0}


def _farm(client, **updates):
    response = client.post("/api/v1/farms", json={**PROFILE, **updates})
    assert response.status_code == 201, response.text
    return response.json()["id"]


def test_snapshot_immutable_history_and_provenance(tmp_path):
    def block_external(_):
        raise AssertionError("Snapshots must not make provider calls.")

    settings = Settings(database_path=tmp_path / "farms.sqlite3")
    with TestClient(create_app(settings, outbound_transport=httpx.MockTransport(block_external))) as client:
        farm_id = _farm(client)
        other = _farm(client, name="Different farm")
        capture = client.post("/api/v1/twin/snapshot", json={
            "farm_id": farm_id,
            "current_crop": {"crop": "Maize", "provenance": {"kind": "user_reported", "source": "Field notebook"}},
            "weather_forecast": {
                "days": [{"day": "2026-01-01", "max_c": 45}],
                "provenance": {"kind": "estimated", "source": "Saved forecast", "observed_at": "2025-12-31T00:00:00Z"},
            },
            "disease_observations": [{"observed_on": "2025-12-01", "symptoms": ["spots"],
                                      "provenance": {"kind": "measured", "source": "Field scouting"}}],
            "vegetation_observations": [{"scene_id": "fixture", "observed_on": "2025-12-01", "index": "NDVI",
                                         "mean": .5, "coverage_percent": 75,
                                         "provenance": {"kind": "estimated", "source": "User referenced scene"}}],
            "market_prices": [{
                "price": {"state": "Tamil Nadu", "district": "Coimbatore", "mandi": "Example mandi", "commodity": "Maize",
                          "arrival_date": "2025-12-01", "minimum": 2000, "maximum": 2500, "modal": 2200},
                "provenance": {"kind": "user_reported", "source": "Example market record"},
            }],
            "management": MANAGEMENT,
        })
        assert capture.status_code == 201, capture.text
        first = capture.json()
        assert first["crop_catalog_status"] == "eligible"
        assert first["coverage"]["soil"]["freshness"] == "stale"
        assert first["coverage"]["current_crop"]["freshness"] == "unknown"
        assert first["coverage"]["weather_forecast"]["measurement_date"] == "2025-12-31"
        assert first["climate_flags"]["forecast"] == ["heat_stress_screen"]
        assert first["supplied_context"]["market_prices"][0]["price"]["modal_inr_per_kg"] == "22"
        assert "cultivation_cost" in first["missing_components"]
        assert 0 < first["data_completeness"] < 1
        second = client.post("/api/v1/twin/snapshot", json={"farm_id": farm_id}).json()
        assert client.get(f"/api/v1/twin/snapshots/{other}").json()["items"] == []
    with TestClient(create_app(settings)) as client:
        history = client.get(f"/api/v1/twin/snapshots/{farm_id}?limit=1").json()
        assert history["items"] == [second]
        assert history["next_offset"] == 1
        assert client.get(f"/api/v1/twin/snapshots/{farm_id}?limit=1&offset=1").json()["items"] == [first]
        assert client.get(f"/api/v1/twin/snapshots/{uuid4()}").status_code == 404


def test_simulation_baseline_and_confined_overrides(tmp_path):
    scenario = {
        **ASSUMPTIONS, "name": "Dry alternative", "crop": "Groundnut", "outlook": "pessimistic",
        "area": 1, "area_unit": "ha", "irrigation_available": False,
        "soil": {"ph": 7.5, "provenance": {"kind": "estimated", "source": "What-if input"}},
        "growing_period_rainfall_mm": 200, "available_crop_water_mm": 550,
        "economics": {**ECONOMICS, "expected_yield": 20, "yield_basis": "per_ha",
                      "price": 2000, "cultivation_cost": 45000, "cost_basis": "per_ha"},
    }
    with TestClient(create_app(Settings(database_path=tmp_path / "farms.sqlite3"))) as client:
        farm = _farm(client)
        response = client.post("/api/v1/twin/simulate", json={
            "farm_id": farm, "baseline_scenario": "maize baseline", "scenarios": [scenario, ASSUMPTIONS],
        })
        assert response.status_code == 200, response.text
        result = response.json()
        assert client.get(f"/api/v1/farms/{farm}").json()["soil"]["ph"] == 6
    alternative, baseline = result["scenarios"]
    assert result["baseline_scenario"] == "Maize baseline"
    assert baseline["economics"]["net_profit_inr"] == "40000.00"
    assert baseline["economics"]["gross_revenue_inr"] == "100000.00"
    assert alternative["production"]["area_ha"] == "1"
    assert alternative["economics"]["net_profit_inr"] == "-5000.00"
    assert alternative["net_profit_change_from_baseline_inr"] == "-45000.00"
    assert alternative["loss_inr_at_20_percent_lower_price"] == "13000.00"
    assert alternative["midpoint_crop_water_need_m3"] == 6000
    assert alternative["expected_output_kg_per_m3"] == pytest.approx(1 / 3)
    assert alternative["water_shortfall_at_upper_need_mm"] == 150
    assert alternative["climate_resilience_screen"] == 40
    assert alternative["soil_assessment"]["provenance"]["kind"] == "estimated"


def test_missing_price_and_unknown_crop_water_assumptions(tmp_path):
    request = {**ASSUMPTIONS, "crop": "Mustard",
               "crop_water_need": {"minimum_mm": 300, "maximum_mm": 400, "basis": "Scenario input"},
               "economics": {**ECONOMICS, "price": None, "expected_yield": 0, "cultivation_cost": 0}}
    with TestClient(create_app(Settings(database_path=tmp_path / "farms.sqlite3"))) as client:
        farm = _farm(client, soil=None, soil_type=None)
        result = client.post("/api/v1/twin/simulate", json={"farm_id": farm, "scenarios": [request]}).json()["scenarios"][0]
        optimization = client.post("/api/v1/optimization/crops", json={
            "farm_id": farm, "scenarios": [request], "weights": ACTIVE_WEIGHTS,
        }).json()
    assert result["financial_status"] == "missing_price" and result["economics"] is None
    assert result["production"]["break_even_price_inr_per_kg"] is None
    assert result["expected_output_kg_per_m3"] == 0
    assert result["water_need_basis"] == "scenario_assumption"
    assert result["regional_status"] == "missing_profile"
    assert result["soil_suitability"] is None
    assert optimization["status"] == "no_eligible_alternatives"
    assert len(optimization["excluded"][request["name"]]) == 2


def test_ranking_pareto_and_weight_sensitivity(tmp_path):
    groundnut = {**ASSUMPTIONS, "name": "A water option", "crop": "Groundnut",
                 "economics": {**ECONOMICS, "price": 2300}}
    dominated = {**ASSUMPTIONS, "name": "Low output", "economics": {**ECONOMICS, "price": 2000, "expected_yield": 10}}
    with TestClient(create_app(Settings(database_path=tmp_path / "farms.sqlite3"))) as client:
        farm = _farm(client)
        payload = {"farm_id": farm, "scenarios": [dominated, groundnut, ASSUMPTIONS], "weights": ACTIVE_WEIGHTS}
        response = client.post("/api/v1/optimization/crops", json=payload)
        assert response.status_code == 200, response.text
        ranked = response.json()
        assert client.post("/api/v1/optimization/crops", json=payload).json() == ranked
        constrained = client.post("/api/v1/optimization/crops", json={
            **payload, "constraints": {"maximum_cultivation_cost_inr": 100, "require_water_within_availability": True,
                                       "season": "Rabi", "maximum_area_ha": .1},
        }).json()
    first, second, third = ranked["alternatives"]
    assert (first["scenario"], second["scenario"], third["scenario"]) == ("Maize baseline", "A water option", "Low output")
    assert first["pareto_optimal"] and second["pareto_optimal"] and not third["pareto_optimal"]
    assert second["stronger_than_leader"] == ["water_efficiency"]
    assert sum(ranked["normalized_weights"].values()) == pytest.approx(1)
    assert any(case["winner_changed"] for case in ranked["sensitivity"])
    assert constrained["status"] == "no_eligible_alternatives"
    assert len(constrained["excluded"]["Maize baseline"]) == 4


def test_ecoscore_weights_completeness_and_undefined_finance(tmp_path):
    weights = {name: 0 for name in EcoWeights.model_fields}
    policy = EcoPolicy(weights=EcoWeights(**{**weights, "land_cover": 2, "biodiversity_proxy": 1}))
    with TestClient(create_app(Settings(database_path=tmp_path / "farms.sqlite3"), eco_policy=policy)) as client:
        farm = _farm(client)
        eco = client.post("/api/v1/sustainability/assess", json={"farm_id": farm, **MANAGEMENT}).json()
        missing = client.post("/api/v1/sustainability/assess", json={
            "farm_id": farm, "provenance": MANAGEMENT["provenance"], "habitat_area_percent": 10,
        }).json()
        scenarios = client.post("/api/v1/twin/simulate", json={"farm_id": farm, "scenarios": [
            {**ASSUMPTIONS, "economics": {**ECONOMICS, "expected_yield": 0, "price": 0, "cultivation_cost": 0}},
        ]}).json()["scenarios"]
    assert eco["score"] == 66.67
    assert eco["methodology_version"] == "ecoscore-v1"
    assert missing["status"] == "insufficient_data" and missing["score"] is None
    assert missing["data_completeness"] == pytest.approx(.3333)
    assert scenarios[0]["economics"]["roi_percent"] is None
    assert scenarios[0]["economics"]["break_even_price_inr_per_kg"] is None
    assert scenarios[0]["economics"]["break_even_yield_kg"] is None


def test_validation_and_job_bounds(tmp_path):
    with TestClient(create_app(Settings(database_path=tmp_path / "farms.sqlite3"))) as client:
        farm = _farm(client)
        base = {"farm_id": farm, "scenarios": [ASSUMPTIONS]}
        for override in ({"growing_period_rainfall_mm": -1}, {"area": 20},
                         {"average_growing_temperature_c": "nan"}, {"economics": {**ECONOMICS, "price": -1}},
                         {"soil": PROFILE["soil"]}):
            result = client.post("/api/v1/twin/simulate", json={**base, "scenarios": [{**ASSUMPTIONS, **override}]})
            assert result.status_code == 422
        assert client.post("/api/v1/twin/simulate", json={**base, "baseline_scenario": "unlisted"}).status_code == 422
        assert client.post("/api/v1/optimization/crops", json={**base, "weights": {key: 0 for key in ACTIVE_WEIGHTS}}).status_code == 422
        assert client.post("/api/v1/twin/simulate", json={
            **base, "scenarios": [{**ASSUMPTIONS, "name": str(index)} for index in range(101)],
        }).status_code == 422
        assert client.get("/api/v1/twin/capabilities").json()["maximum_scenarios"] == 100
        response = client.post("/api/v1/twin/simulate", content=b" " * 1_048_577,
                               headers={"Content-Type": "application/json"})
        assert response.status_code == 413


def test_simulation_concurrency_is_bounded(tmp_path, monkeypatch):
    from ecoreason_api import twin_api

    entered, release = Event(), Event()
    actual = twin_api.simulate_farm

    def held(*args):
        entered.set()
        assert release.wait(10)
        return actual(*args)

    monkeypatch.setattr(twin_api, "simulate_farm", held)
    app = create_app(Settings(database_path=tmp_path / "farms.sqlite3", twin_concurrency=1))

    async def exercise():
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                farm = await client.post("/api/v1/farms", json=PROFILE)
                request = {"farm_id": farm.json()["id"], "scenarios": [ASSUMPTIONS]}
                task = asyncio.create_task(client.post("/api/v1/twin/simulate", json=request))
                try:
                    assert await asyncio.to_thread(entered.wait, 5)
                    assert (await client.post("/api/v1/optimization/crops", json=request)).status_code == 429
                    assert (await client.get("/health")).status_code == 200
                finally:
                    release.set()
                    assert (await task).status_code == 200

    asyncio.run(exercise())


def test_rotation_score_discloses_missing_crop_families():
    history = [
        {"crop": "Maize", "family": "Poaceae", "planted_on": "2024-07-01"},
        {"crop": "Groundnut", "family": "Fabaceae", "planted_on": "2025-01-01"},
        {"crop": "Maize", "planted_on": "2025-07-01"},
    ]
    assessment = assess_sustainability(SustainabilityInputs(**MANAGEMENT, crop_history=history), None)
    assert assessment.components["crop_diversity"].score == pytest.approx(200 / 3)
    assert assessment.components["crop_rotation"].score == 100
    assert "1 of 2 pairs usable" in assessment.components["crop_rotation"].method
    assert assessment.data_completeness == .5


def test_uncalibrated_eco_benchmarks_are_not_ranked_together(tmp_path):
    def with_benchmark(name, reference):
        return {
            **ASSUMPTIONS, "name": name,
            "management": {
                **MANAGEMENT, "synthetic_n_kg_per_ha": 80, "synthetic_n_reference_kg_per_ha": reference,
            },
        }

    with TestClient(create_app(Settings(database_path=tmp_path / "farms.sqlite3"))) as client:
        farm = _farm(client)
        response = client.post("/api/v1/optimization/crops", json={
            "farm_id": farm, "scenarios": [with_benchmark("One", 90), with_benchmark("Two", 110)],
            "weights": {**ACTIVE_WEIGHTS, "profitability": 0, "water_efficiency": 0, "sustainability": 1},
        })
    assert response.status_code == 200
    result = response.json()
    assert result["status"] == "no_eligible_alternatives"
    assert all("benchmarks" in reasons[0] for reasons in result["excluded"].values())
