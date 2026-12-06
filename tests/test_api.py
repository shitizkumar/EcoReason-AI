import pytest
from fastapi.testclient import TestClient

from ecoreason_api.main import create_app
from ecoreason_api.settings import Settings


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    with TestClient(create_app(Settings(database_path=tmp_path / "farms.sqlite3"))) as test_client:
        yield test_client


def test_probes(client):
    assert client.get("/health").json() == {"status": "ok"}
    assert client.get("/ready").json() == {"status": "ready"}


def test_cors_only_allows_configured_dashboard_origins(tmp_path):
    settings = Settings(database_path=tmp_path / "cors.sqlite3", cors_origins="http://localhost:5173")
    with TestClient(create_app(settings)) as test_client:
        allowed = test_client.options(
            "/health",
            headers={
                "Origin": "http://localhost:5173",
                "Access-Control-Request-Method": "GET",
            },
        )
        denied = test_client.options(
            "/health",
            headers={
                "Origin": "https://untrusted.example",
                "Access-Control-Request-Method": "GET",
            },
        )
    assert allowed.headers["access-control-allow-origin"] == "http://localhost:5173"
    assert "access-control-allow-credentials" not in allowed.headers
    assert "access-control-allow-origin" not in denied.headers


def test_assessment_reuses_rules_and_interventions(client):
    response = client.post(
        "/api/v1/environmental/assess",
        json={
            "organic_carbon": 0.3,
            "rainfall_mm": 500,
            "land_use": " monoculture ",
            "species_richness": 12,
            "deforestation": "high",
        },
    )

    assert response.status_code == 200
    result = response.json()
    assert result["method"] == "legacy_environmental_rules"
    expected = ["soil_water_stress", "habitat_diversity_loss", "habitat_fragmentation"]
    assert [risk["id"] for risk in result["risks"]] == expected
    assert [item["risk"] for item in result["recommendations"]] == expected


def test_partial_input_reports_limitations(client):
    response = client.post("/api/v1/environmental/assess", json={"rainfall_mm": 500})

    assert response.status_code == 200
    assert response.json()["risks"] == []
    assert "Missing measurements" in response.json()["limitation"]


@pytest.mark.parametrize(
    "body",
    [
        '{"ph": 15}',
        '{"rainfall_mm": -1}',
        '{"species_richness": true}',
        '{"temperature_c": 1e999}',
        '{"unexpected": "private-farm-field"}',
        '{"land_use":',
    ],
)
def test_invalid_input_does_not_echo_request_data(client, body):
    response = client.post(
        "/api/v1/environmental/assess",
        content=body,
        headers={"Content-Type": "application/json"},
    )

    assert response.status_code == 422
    assert response.json() == {"detail": "Invalid request.", "error_count": 1}
