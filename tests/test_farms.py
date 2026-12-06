from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from ecoreason_api.farms import FarmProfile
from ecoreason_api.main import create_app
from ecoreason_api.persistence import SQLiteFarmRepository
from ecoreason_api.settings import Settings


@pytest.fixture
def profile():
    return {
        "name": "Pilot plot",
        "state": "Maharashtra",
        "district": "Pune",
        "coordinates": {"latitude": 18.52, "longitude": 73.85},
        "area": 2,
        "area_unit": "acre",
        "season": "Kharif",
        "irrigation_available": False,
        "soil": {
            "nitrogen": 32,
            "nutrient_unit": "kg/ha",
            "moisture_percent": 18,
            "moisture_basis": "volumetric",
            "provenance": {
                "kind": "demonstration",
                "source": "Test fixture",
                "observed_at": "2026-07-01T09:00:00+05:30",
            },
        },
    }


def test_farm_round_trip_across_app_restarts(tmp_path, profile):
    settings = Settings(database_path=tmp_path / "farm #1.sqlite3")
    with TestClient(create_app(settings)) as client:
        first = client.post("/api/v1/farms", json=profile)
        second = client.post("/api/v1/farms", json={**profile, "name": "Second plot"})
        assert first.status_code == second.status_code == 201

    with TestClient(create_app(settings)) as client:
        farm_id = first.json()["id"]
        assert client.get(f"/api/v1/farms/{farm_id}").json() == first.json()
        page = client.get("/api/v1/farms", params={"limit": 1}).json()
        assert page == {"items": [first.json()], "next_offset": 1}
        assert client.get("/api/v1/farms?limit=1&offset=1").json() == {
            "items": [second.json()],
            "next_offset": None,
        }
        assert client.get("/api/v1/farms?limit=101").status_code == 422
        assert client.get(f"/api/v1/farms/{uuid4()}").status_code == 404


@pytest.mark.parametrize(
    "overrides",
    [
        {"area": 0},
        {"area_unit": "quintal"},
        {"irrigation_available": "yes"},
        {"coordinates": {"latitude": 91, "longitude": 0}},
        {"soil": {"nitrogen": 32, "provenance": {"kind": "measured", "source": "Lab"}}},
        {"soil": {"moisture_percent": 18, "provenance": {"kind": "estimated", "source": "User"}}},
        {"soil": {"provenance": {"kind": "measured", "source": "Lab", "observed_at": "2026-07-01T09:00:00"}}},
    ],
)
def test_invalid_farm_inputs(tmp_path, profile, overrides):
    settings = Settings(database_path=tmp_path / "farms.sqlite3")
    with TestClient(create_app(settings)) as client:
        assert client.post("/api/v1/farms", json={**profile, **overrides}).status_code == 422
        assert client.get("/api/v1/farms").json() == {"items": [], "next_offset": None}


def test_concurrent_creates_use_independent_transactions(tmp_path, profile):
    repository = SQLiteFarmRepository(tmp_path / "farms.sqlite3")
    repository.initialize()
    farm = FarmProfile.model_validate({**profile, "name": "Plot '); DROP TABLE farms; --"})

    with ThreadPoolExecutor(max_workers=4) as pool:
        records = list(pool.map(repository.create, [farm] * 12))

    assert len({record.id for record in records}) == 12
    assert repository.get(records[0].id) == records[0]
    assert len(repository.list(offset=0, limit=20).items) == 12


def test_probes_and_farm_handlers_when_storage_is_lost(tmp_path):
    db = tmp_path / "farms.sqlite3"
    with TestClient(create_app(Settings(database_path=db))) as client:
        db.rename(tmp_path / "offline.sqlite3")
        assert client.get("/health").status_code == 200
        for route in ("/ready", "/api/v1/farms"):
            response = client.get(route)
            assert response.status_code == 503
            assert response.json() == {"detail": "Farm storage is unavailable."}
        assert not db.exists()


def test_environment_settings_are_validated(monkeypatch, tmp_path):
    db = tmp_path / "farms.sqlite3"
    monkeypatch.setenv("ECOREASON_DATABASE_PATH", str(db))
    monkeypatch.setenv("ECOREASON_CACHE_MAX_ENTRIES", "8")
    settings = Settings.from_environment()
    assert settings.database_path == db
    assert settings.cache_max_entries == 8
    monkeypatch.setenv("ECOREASON_PROVIDER_CONCURRENCY", "0")
    with pytest.raises(ValidationError):
        Settings.from_environment()
