import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from ecoreason_api.agronomy import REGISTRY, RegionalRegistry
from ecoreason_api.knowledge import create_knowledge, KnowledgeQuery
from ecoreason_api.main import create_app
from ecoreason_api.settings import Settings


def test_registry_rejects_duplicate_districts_and_untrusted_sources():
    data = REGISTRY.model_dump()
    data["districts"].append(data["districts"][0])
    with pytest.raises(ValidationError, match="Duplicate state and district"):
        RegionalRegistry.model_validate(data)
    data["districts"].pop()
    data["districts"][0]["crops"][0]["source"]["url"] = "https://icar.gov.in.example.com/forged"
    with pytest.raises(ValidationError, match="approved HTTPS"):
        RegionalRegistry.model_validate(data)


def test_coverage_calendars_irrigation_and_soil(tmp_path):
    def no_network(request):
        raise AssertionError(f"Unexpected provider: {request.url.host}")

    settings = Settings(database_path=tmp_path / "farms.sqlite3")
    with TestClient(create_app(settings, outbound_transport=httpx.MockTransport(no_network))) as client:
        coverage = client.get("/api/v1/crops/coverage").json()
        assert len({row["state"] for row in coverage["districts"]}) == 8
        assert len({crop["name"] for row in coverage["districts"] for crop in row["crops"]}) == 12
        query = {"state": "Maharashtra", "district": "Nashik", "season": "Rabi", "crop": "Onion",
                 "irrigation_available": True, "area": 1, "area_unit": "ha"}
        url = "/api/v1/crops/recommend"
        result = client.post(url, json=query).json()
        assert result["status"] == "insufficient_data"
        option = result["recommendations"][0]
        assert option["crop"] == "Onion" and option["suitability_score"] is None
        assert option["indicative_water_need_mm"] is None
        assert "September" in option["sowing_window"] and "icar-crida.res.in" in option["evidence"][0]["url"]
        assert client.post(url, json={**query, "irrigation_available": False}).json()["status"] == "no_eligible_crops"
        assert client.post(url, json={**query, "season": "Zaid"}).json()["status"] == "no_eligible_crops"
        assert client.post(url, json={**query, "district": "Pune"}).json()["status"] == "unsupported_region"
        soil = {"organic_carbon_percent": 0.45, "ph": 7, "provenance": {"kind": "measured", "source": "Fixture"}}
        result = client.post("/api/v1/soil/assess", json={"state": "Punjab", "soil": soil}).json()
        assert result["indicators"]["organic_carbon"]["status"] == "medium" and result["score"] is None
        assert result["indicators"]["ph"]["status"] == "unclassified"
        assert any("pau.edu" in source["url"] for source in result["evidence"])

        farm = client.post("/api/v1/farms", json={
            "name": "Onion plot", "state": "Maharashtra", "district": "Nashik",
            "season": "Rabi", "area": 1, "area_unit": "ha", "irrigation_available": True,
        }).json()
        snapshot = client.post("/api/v1/twin/snapshot", json={
            "farm_id": farm["id"], "current_crop": {"crop": "Onion", "provenance": soil["provenance"]},
        }).json()
        assert snapshot["crop_catalog_status"] == "eligible"
        simulation = {
            "farm_id": farm["id"], "scenarios": [{"name": "Onion option", "crop": "Onion", "economics": {
                "expected_yield": 18, "yield_mass_unit": "quintal", "yield_basis": "per_ha",
                "price": 1500, "price_unit": "quintal", "cultivation_cost": 8000, "cost_basis": "per_ha",
            }}],
        }
        scenario = client.post("/api/v1/twin/simulate", json=simulation).json()["scenarios"][0]
        assert scenario["regional_status"] == "eligible" and scenario["indicative_crop_water_need_mm"] is None
        chat = client.post("/api/v1/copilot/chat", json={
            "message": "Assess the crop calendar", "requested_tools": ["crop"], "arguments": {"crop": query},
        }).json()["executed_tools"][0]
        assert chat["data"]["recommendations"][0]["crop"] == "Onion"


@pytest.mark.parametrize(("query", "document"), [("Nashik irrigated onion", "nashik-windows"),
                                                ("देवास सिंचित चना", "dewas-windows")])
def test_regional_keyword_evidence(tmp_path, query, document):
    knowledge = create_knowledge(Settings(database_path=tmp_path / "farms.sqlite3"), hybrid=False)
    result = knowledge.search(KnowledgeQuery(query=query, limit=3))
    assert result.mode == "keyword"
    assert any(item.document_id == document and "icar-crida.res.in" in item.url for item in result.passages)
