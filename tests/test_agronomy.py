import pytest
from fastapi.testclient import TestClient

from ecoreason_api.crops import CropAssessmentInput, assess_crops
from ecoreason_api.main import create_app
from ecoreason_api.settings import Settings
from ecoreason_api.soil import SoilAssessmentInput, SoilThresholds, assess_soil


@pytest.fixture
def sample():
    return {
        "provenance": {"kind": "measured", "source": "Example lab record"},
        "ph": 6,
        "nitrogen": 279,
        "nitrogen_method": "alkaline_permanganate",
        "phosphorus": 11,
        "phosphorus_method": "olsen",
        "potassium": 280,
        "potassium_method": "ammonium_acetate",
        "nutrient_unit": "kg/ha",
        "organic_carbon_percent": 0.75,
        "electrical_conductivity_ds_m": 4.1,
        "conductivity_method": "saturation_extract",
    }


def test_soil_screening_boundaries_and_mean(sample):
    result = assess_soil(SoilAssessmentInput(state="Tamil Nadu", crop="maize", soil=sample))
    assert result.status == "screened"
    assert result.classification == "constraints_flagged"
    assert result.uncertainty == "screening_only"
    assert result.data_completeness == 1
    assert result.score == 80
    assert result.deficiency_indicators == ["nitrogen"]
    assert result.indicators["potassium"].status == "medium"
    assert result.indicators["organic_carbon"].status == "medium"
    assert result.indicators["conductivity"].status == "elevated"


def test_soil_methods_and_threshold_overrides(sample):
    sample["phosphorus_method"] = "bray"
    sample["conductivity_method"] = "other"
    result = assess_soil(
        SoilAssessmentInput(state="Tamil Nadu", soil=sample),
        SoilThresholds(nitrogen=(200, 450)),
    )
    assert result.deficiency_indicators == ["phosphorus"]
    assert result.indicators["nitrogen"].status == "medium"
    assert result.indicators["conductivity"].score is None


def test_soil_preserves_incompatible_units_and_estimated_provenance(sample):
    sample["nutrient_unit"] = "mg/kg"
    sample["provenance"] = {"kind": "estimated", "source": "User estimate"}
    result = assess_soil(SoilAssessmentInput(state="Tamil Nadu", soil=sample))
    assert result.status == "insufficient_data"
    assert result.score is None
    assert result.deficiency_indicators == []
    assert result.indicators["phosphorus"].unit == "mg/kg"
    assert result.indicators["phosphorus"].status == "unclassified"
    assert result.provenance.kind == "estimated"
    assert result.uncertainty == "provisional"


@pytest.fixture
def crop_inputs(sample):
    return {
        "state": "Tamil Nadu",
        "district": "Coimbatore",
        "season": "Kharif",
        "soil": sample,
        "soil_type": "loam",
        "average_growing_temperature_c": 20,
        "growing_period_rainfall_mm": 300,
        "irrigation_available": True,
        "area": 2,
        "area_unit": "acre",
    }


def test_crop_ranking_and_water_volume(crop_inputs):
    result = assess_crops(CropAssessmentInput(**crop_inputs))
    assert result.status == "ranked"
    maize, groundnut = result.recommendations
    assert (maize.crop, groundnut.crop) == ("Maize", "Groundnut")
    assert maize.suitability_score == 90
    assert groundnut.components["temperature"].score == 83.3
    assert maize.indicative_water_need_m3 == (4046.86, 6474.97)
    assert result.soil_screening.deficiency_indicators == ["nitrogen"]
    assert maize.evidence and groundnut.evidence


@pytest.mark.parametrize(
    ("season", "irrigation", "expected"),
    [
        ("Kharif", False, ["Groundnut"]),
        ("Rabi", True, ["Maize"]),
        ("Rabi", None, []),
        ("Zaid", True, ["Maize", "Groundnut"]),
    ],
)
def test_catalog_windows_and_irrigation_filters(crop_inputs, season, irrigation, expected):
    crop_inputs.update(season=season, irrigation_available=irrigation)
    result = assess_crops(CropAssessmentInput(**crop_inputs))
    assert [item.crop for item in result.recommendations] == expected
    assert result.status == ("ranked" if expected else "no_eligible_crops")


def test_missing_inputs_and_out_of_scope_regions(crop_inputs, sample):
    crop_inputs.update(average_growing_temperature_c=None, growing_period_rainfall_mm=None,
                       soil_type=None, soil=None)
    result = assess_crops(CropAssessmentInput(**crop_inputs))
    assert result.status == "insufficient_data"
    assert all(item.suitability_score is None for item in result.recommendations)
    result = assess_crops(CropAssessmentInput(**{**crop_inputs, "district": "Chennai"}))
    assert result.status == "unsupported_region"
    assert result.recommendations == []
    soil = assess_soil(SoilAssessmentInput(state="Maharashtra", soil=sample))
    assert soil.status == "unsupported_region"
    assert soil.score is None
    assert soil.indicators["nitrogen"].status == "unclassified"


def test_crops_outside_temperature_tolerance_score_zero(crop_inputs):
    crop_inputs["average_growing_temperature_c"] = 48
    result = assess_crops(CropAssessmentInput(**crop_inputs))
    assert all(item.suitability_score == 0 for item in result.recommendations)


def test_agronomy_endpoints(tmp_path, crop_inputs, sample):
    with TestClient(create_app(Settings(database_path=tmp_path / "farm.sqlite3"))) as client:
        crops = client.post("/api/v1/crops/recommend", json=crop_inputs)
        assert crops.status_code == 200
        assert crops.json()["recommendations"][0]["crop"] == "Maize"
        soil = client.post("/api/v1/soil/assess", json={"state": "Tamil Nadu", "soil": sample})
        assert soil.status_code == 200
        assert soil.json()["score"] == 80
        invalid = client.post("/api/v1/crops/recommend", json={**crop_inputs, "area_unit": "kg"})
        assert invalid.status_code == 422
