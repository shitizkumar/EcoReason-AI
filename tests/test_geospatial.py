import asyncio
import base64
import json
import logging
from io import BytesIO

import httpx
import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image
from rasterio.io import MemoryFile
from rasterio.transform import from_origin
from rasterio.warp import transform_bounds

from ecoreason_api.main import create_app
from ecoreason_api.settings import Settings
from ecoreason_api.satellite_assets import approved_asset
from ecoreason_api.vegetation import vegetation_indices

GEO = "/api/v1/geospatial"
BOUNDARY = {
    "type": "Polygon",
    "coordinates": [[[77.0002, 11.0002], [77.0006, 11.0002], [77.0006, 11.0006],
                     [77.0002, 11.0006], [77.0002, 11.0002]]],
}
CALIBRATION = {name: {"scale": 0.0001, "offset": -0.1, "nodata": 0}
               for name in ("blue", "red", "nir", "swir")}
OBSERVATION = {
    "date": "2025-01-01", "scene_id": "synthetic-test-only", "source": "Automated test fixture",
    "radiometry": "Test scale and offset", "calibration": CALIBRATION,
}
SCENE_ID = "S2B_fixture_scene"
ASSET_ROOT = "https://sentinel2l2a01.blob.core.windows.net/sentinel2-l2/test"
BAND_CODES = {"blue": "B02", "red": "B04", "nir": "B08", "swir": "B11", "scl": "SCL"}


def _config(tmp_path, **changes):
    return Settings(database_path=tmp_path / "farms.db", **changes)


def _tiff(array, *, resolution=0.0001, crs="EPSG:4326", nodata=None, origin=(77, 11.0008)):
    with MemoryFile() as file:
        with file.open(
            driver="GTiff", count=1, width=array.shape[1], height=array.shape[0], dtype=array.dtype,
            crs=crs, transform=from_origin(*origin, resolution, resolution), nodata=nodata, compress="deflate",
        ) as output:
            output.write(array, 1)
        return file.read()


def _bands(nir=7000, cloud=False):
    classification = np.full((8, 8), 4, dtype=np.uint8)
    if cloud:
        classification[2, 2] = 9
    return {
        "blue": _tiff(np.full((8, 8), 2000, dtype=np.uint16)),
        "red": _tiff(np.full((8, 8), 3000, dtype=np.uint16)),
        "nir": _tiff(np.full((8, 8), nir, dtype=np.uint16)),
        "swir": _tiff(np.full((4, 4), 4000, dtype=np.uint16), resolution=0.0002),
        "scl": _tiff(classification),
    }


def _upload(client, metadata, bands, comparison=False):
    path = "/indices/compare" if comparison else "/indices/analyze"
    return client.post(
        GEO + path, data={"metadata": json.dumps(metadata)},
        files={key: ("../../ignored.tif", value, "image/tiff") for key, value in bands.items()},
    )


def test_geometry_and_existing_farm_integration(tmp_path):
    with TestClient(create_app(_config(tmp_path))) as client:
        measured = client.post(GEO + "/boundary/validate", json=BOUNDARY)
        assert measured.status_code == 200
        area = measured.json()
        assert area["boundary"] == BOUNDARY
        assert area["area_ha"] == pytest.approx(0.193, abs=0.006)
        assert area["area_acres"] == pytest.approx(area["area_ha"] / 0.40468564224)
        assert area["centroid"] == pytest.approx([77.0004, 11.0004], abs=1e-6)
        second_ring = [[x + 0.001, y] for x, y in BOUNDARY["coordinates"][0]]
        multi = {"type": "MultiPolygon", "coordinates": [BOUNDARY["coordinates"], [second_ring]]}
        assert client.post(GEO + "/boundary/validate", json=multi).json()["area_ha"] == pytest.approx(2 * area["area_ha"])
        profile = {
            "name": "Test farm", "state": "Tamil Nadu", "district": "Coimbatore", "area": 1,
            "area_unit": "acre", "season": "Kharif",
        }
        farm = client.post("/api/v1/farms", json=profile).json()
        route = GEO + f"/farms/{farm['id']}/boundary"
        assert client.put(route, json=BOUNDARY).status_code == 200
        assert client.get(f"/api/v1/farms/{farm['id']}").json()["boundary"] == BOUNDARY
        analysis = _upload(client, {"farm_id": farm["id"], "observation": OBSERVATION}, _bands())
        assert analysis.status_code == 200
        assert "Kharif" in " ".join(analysis.json()["context"])


@pytest.mark.parametrize("rings", [
    [],
    [[[77, 11], [77.001, 11], [77.001, 11.001], [77, 11.001]]],
    [[[77, 11], [77.001, 11.001], [77.001, 11], [77, 11.001], [77, 11]]],
    [[[177, 111], [177.001, 111], [177.001, 111.001], [177, 111]]],
    [[[77, 11]] * 2049],
    [[[77, 11], [78, 11], [78, 12], [77, 12], [77, 11]]],
])
def test_invalid_boundaries(tmp_path, rings):
    with TestClient(create_app(_config(tmp_path))) as client:
        response = client.post(GEO + "/boundary/validate", json={"type": "Polygon", "coordinates": rings})
    assert response.status_code == 422
    assert "111.001" not in response.text


def test_vectorized_index_invalid_values_are_per_index():
    blue = np.array([[.1, .1, .1, np.nan, .48, .7, .1]])
    red = np.array([[.2, 0, .2, .2, .4, .2, .2]])
    nir = np.array([[.6, 0, np.inf, .6, .2, .6, .6]])
    swir = np.array([[.3, 0, .3, .3, .3, 1.5, .3]])
    mask = np.array([[True, True, True, True, True, True, False]])
    result = vegetation_indices(blue, red, nir, swir, mask)
    assert result["NDVI"][0, 0] == pytest.approx(.5)
    assert result["NDMI"][0, 0] == pytest.approx(1 / 3)
    assert result["EVI"][0, 0] == pytest.approx(1 / 2.05)
    assert np.isnan(result["NDVI"][0, [1, 2, 6]]).all()
    assert np.isnan(result["EVI"][0, [2, 3, 4, 6]]).all()
    assert np.isnan(result["NDMI"][0, 5])
    assert np.isfinite(result["NDVI"][0, 5])


def test_upload_scaling_alignment_scl_masks_and_overlay(tmp_path):
    with TestClient(create_app(_config(tmp_path))) as client:
        response = _upload(client, {
            "boundary": BOUNDARY, "observation": OBSERVATION, "overlay_index": "NDVI",
        }, _bands(cloud=True))
        assert response.status_code == 200, response.text
        result = response.json()
    assert result["cloud_mask"] == "sentinel2_scl"
    assert result["farm_pixels"] == 16
    assert result["indices"]["NDVI"]["valid_pixels"] == 15
    assert result["indices"]["NDVI"]["coverage_percent"] == 93.75
    assert result["indices"]["NDMI"]["mean"] == pytest.approx(1 / 3)
    assert result["indices"]["EVI"]["mean"] == pytest.approx(1 / 2.05)
    valid = np.unpackbits(np.frombuffer(base64.b64decode(result["masks"]["NDVI"]["valid_base64"]), dtype=np.uint8))
    invalid = np.unpackbits(np.frombuffer(base64.b64decode(result["masks"]["NDVI"]["invalid_base64"]), dtype=np.uint8))
    assert valid.sum() == 15 and invalid.sum() == 1
    with Image.open(BytesIO(base64.b64decode(result["overlay"]["png_base64"]))) as overlay:
        assert overlay.mode == "RGBA"
        assert np.count_nonzero(np.asarray(overlay)[:, :, 3]) == 15


def test_upload_rejection_and_unmasked_nodata(tmp_path):
    files = _bands()
    files.pop("scl")
    nir = np.full((8, 8), 7000, dtype=np.uint16)
    nir[3, 3] = 0
    files["nir"] = _tiff(nir, nodata=0)
    request = {"boundary": BOUNDARY, "observation": OBSERVATION}
    with TestClient(create_app(_config(tmp_path, geo_max_edge=16, geo_max_decoded_bytes=4096))) as client:
        result = _upload(client, request, files).json()
        assert result["cloud_mask"] == "unavailable"
        assert result["indices"]["NDVI"]["valid_pixels"] == 15
        missing = {key: value for key, value in files.items() if key != "swir"}
        assert _upload(client, request, missing).status_code == 422
        assert _upload(client, request, {**files, "red": b'<VRTDataset><SourceFilename>/vsicurl/http://example.invalid'}).status_code == 415
        badly_sized = _tiff(np.ones((32, 32), dtype=np.uint16))
        assert _upload(client, request, {**files, "red": badly_sized}).status_code == 413
        assert _upload(client, request, {**files, "red": _tiff(nir, crs=None)}).status_code == 422
    with TestClient(create_app(_config(tmp_path, geo_max_upload_bytes=4096))) as client:
        assert _upload(client, request, {**files, "red": b"a" * 5000}).status_code == 413


def test_temporal_comparison_uses_same_clear_pixels(tmp_path):
    before, after = _bands(), _bands(nir=8000, cloud=True)
    files = {**{f"before_{key}": value for key, value in before.items()},
             **{f"after_{key}": value for key, value in after.items()}}
    request = {
        "boundary": BOUNDARY, "before": OBSERVATION,
        "after": {**OBSERVATION, "scene_id": "synthetic-other-date", "date": "2025-02-01"},
    }
    with TestClient(create_app(_config(tmp_path))) as client:
        result = _upload(client, request, files, comparison=True).json()
        assert result["status"] == "compared"
        assert result["common_coverage_percent"]["NDVI"] == 93.75
        assert result["mean_change_on_common_pixels"]["NDVI"] == pytest.approx(5 / 9 - .5)
        del files["after_scl"]
        result = _upload(client, request, files, comparison=True).json()
        assert result["status"] == "incompatible"
        assert result["mean_change_on_common_pixels"] == {}


def _stac_feature():
    return {
        "id": SCENE_ID, "collection": "sentinel-2-l2a", "bbox": [77, 11, 77.1, 11.1],
        "properties": {"datetime": "2025-01-05T12:00:00Z", "eo:cloud_cover": 5, "s2:processing_baseline": "05.11"},
        "assets": {**{code: {"href": f"{ASSET_ROOT}/test_{code}_10m.tif"} for code in BAND_CODES.values()},
                   "product-metadata": {"href": f"{ASSET_ROOT}/MTD_MSIL2A.xml"}},
    }


def test_stac_consent_cache_and_untrusted_link_exclusion(tmp_path):
    calls = []

    def mock(request):
        calls.append(request)
        assert request.url.host == "planetarycomputer.microsoft.com"
        assert request.url.query == b""
        body = json.loads(request.content)
        assert body["collections"] == ["sentinel-2-l2a"]
        feature = _stac_feature()
        feature["assets"]["B02"]["href"] = "http://127.0.0.1/private"
        return httpx.Response(200, json={"type": "FeatureCollection", "features": [feature]})

    query = {"boundary": BOUNDARY, "start": "2025-01-01", "end": "2025-01-10"}
    with TestClient(create_app(_config(tmp_path), outbound_transport=httpx.MockTransport(mock))) as client:
        assert client.post(GEO + "/scenes/search", json=query).json()["status"] == "consent_required"
        first = client.post(GEO + "/scenes/search", json={**query, "consent_to_catalog": True})
        again = client.post(GEO + "/scenes/search", json={**query, "consent_to_catalog": True})
    assert len(calls) == 1
    assert first.json() == again.json()
    assert first.json()["scenes"][0]["available_bands"]["B11"] == 20
    assert "127.0.0.1" not in first.text


@pytest.mark.parametrize(("code", "status", "count"), [(429, "rate_limited", 2), (401, "access_restricted", 1),
                                                       (302, "unavailable", 1), (200, "unavailable", 1)])
def test_stac_rate_limits_and_errors(tmp_path, code, status, count):
    calls = []

    def mock(request):
        calls.append(request)
        return httpx.Response(code, json={"bad": "payload"}, headers={"Retry-After": "0", "Location": "http://localhost"})

    settings = _config(tmp_path, geo_provider="copernicus", provider_attempts=2)
    with TestClient(create_app(settings, outbound_transport=httpx.MockTransport(mock))) as client:
        result = client.post(GEO + "/scenes/search", json={
            "bbox": [77, 11, 77.01, 11.01], "start": "2025-01-01", "end": "2025-01-10", "consent_to_catalog": True,
        }).json()
    assert result["status"] == status
    assert len(calls) == count
    assert calls[0].url.host == "stac.opensearch.dataspace.copernicus.eu"


def test_stac_deadline(tmp_path):
    async def wait_forever(_):
        await asyncio.Event().wait()

    with TestClient(create_app(
        _config(tmp_path, provider_timeout_seconds=.025), outbound_transport=httpx.MockTransport(wait_forever),
    )) as client:
        result = client.post(GEO + "/scenes/search", json={
            "bbox": [77, 11, 77.01, 11.01], "start": "2025-01-01", "end": "2025-01-10", "consent_to_catalog": True,
        }).json()
    assert result["status"] == "unavailable"


def test_cross_crs_and_processing_deadline(tmp_path):
    xmin, ymin, _, ymax = transform_bounds("EPSG:4326", "EPSG:32643", 77, 11, 77.0008, 11.0008)
    data = _bands()
    data["blue"] = _tiff(
        np.full((25, 25), 2000, dtype=np.uint16), resolution=5, crs="EPSG:32643", origin=(xmin - 10, ymax + 10),
    )
    metadata = {"boundary": BOUNDARY, "observation": OBSERVATION}
    with TestClient(create_app(_config(tmp_path))) as client:
        result = _upload(client, metadata, data).json()
        assert result["source_band_grids"]["blue"] == [32643, 5.0, 5.0]
        assert result["indices"]["EVI"]["mean"] == pytest.approx(1 / 2.05)
    with TestClient(create_app(_config(tmp_path, geo_processing_timeout_seconds=.000001))) as client:
        assert _upload(client, metadata, data).status_code == 504


def test_satellite_destination_allowlist():
    assert approved_asset(ASSET_ROOT + "/test_B02_10m.tif")
    for url in (
        "http://sentinel2l2a01.blob.core.windows.net/sentinel2-l2/test.tif",
        "https://sentinel2l2a01.blob.core.windows.net.evil.example/sentinel2-l2/test.tif",
        "https://sentinel2l2a01.blob.core.windows.net/sentinel2-l2/../test.tif",
        "https://sentinel2l2a01.blob.core.windows.net/sentinel2-l2/test.tif?sig=unexpected",
        "file:///c:/secrets/test.tif", "https://127.0.0.1/test.tif",
    ):
        assert not approved_asset(url)


def test_catalog_fallback_is_opt_in_and_keeps_attribution(tmp_path):
    hosts = []

    def mock(request):
        hosts.append(request.url.host)
        if request.url.host == "planetarycomputer.microsoft.com":
            return httpx.Response(503)
        return httpx.Response(200, json={"type": "FeatureCollection", "features": [_stac_feature()]})

    with TestClient(create_app(
        _config(tmp_path, geo_copernicus_fallback=True, provider_attempts=1),
        outbound_transport=httpx.MockTransport(mock),
    )) as client:
        result = client.post(GEO + "/scenes/search", json={
            "boundary": BOUNDARY, "start": "2025-01-01", "end": "2025-01-10", "consent_to_catalog": True,
        }).json()
    assert result["status"] == "available" and result["provider"] == "copernicus"
    assert hosts == ["planetarycomputer.microsoft.com", "stac.opensearch.dataspace.copernicus.eu"]


def test_catalog_local_budget_applies_to_uncached_queries(tmp_path):
    def mock(_):
        return httpx.Response(200, json={"type": "FeatureCollection", "features": []})

    query = {"bbox": [77, 11, 77.01, 11.01], "start": "2025-01-01", "end": "2025-01-10",
             "consent_to_catalog": True}
    with TestClient(create_app(
        _config(tmp_path, geo_catalog_searches_per_minute=1), outbound_transport=httpx.MockTransport(mock),
    )) as client:
        assert client.post(GEO + "/scenes/search", json=query).json()["status"] == "no_data"
        assert client.post(GEO + "/scenes/search", json=query).json()["status"] == "no_data"
        assert client.post(GEO + "/scenes/search", json={**query, "limit": 2}).json()["status"] == "rate_limited"


def test_planetary_ranges_calibration_and_cache(tmp_path, caplog):
    caplog.set_level(logging.INFO, logger="httpx")
    secret = "test-only-signature"
    images = {f"test_{BAND_CODES[name]}_10m.tif": data for name, data in _bands().items()}
    offset_xml = "".join(f'<BOA_ADD_OFFSET band_id="{index}">-1000</BOA_ADD_OFFSET>' for index in (1, 3, 7, 11))
    images["MTD_MSIL2A.xml"] = (
        f"<product><BOA_QUANTIFICATION_VALUE>10000</BOA_QUANTIFICATION_VALUE>{offset_xml}</product>"
    ).encode()
    asset_requests = []

    def mock(request):
        if request.url.path.endswith("/search"):
            return httpx.Response(200, json={"type": "FeatureCollection", "features": [_stac_feature()]})
        if request.url.path.endswith("/" + SCENE_ID):
            return httpx.Response(200, json=_stac_feature())
        if request.url.path.endswith("/S2B_fixture_later"):
            feature = _stac_feature()
            feature["id"] = "S2B_fixture_later"
            feature["properties"]["datetime"] = "2025-02-05T12:00:00Z"
            return httpx.Response(200, json=feature)
        if "/api/sas/" in request.url.path:
            return httpx.Response(200, json={"msft:expiry": "2099-01-01T12:00:00Z", "token": f"sig={secret}"})
        asset_requests.append(request)
        assert request.url.host == "sentinel2l2a01.blob.core.windows.net"
        assert request.url.params["sig"] == secret
        assert request.headers["Range"] == "bytes=0-131071"
        content = images[request.url.path.rsplit("/", 1)[-1]]
        return httpx.Response(206, stream=httpx.ByteStream(content),
                              headers={"Content-Range": f"bytes 0-{len(content) - 1}/{len(content)}"})

    payload = {"boundary": BOUNDARY, "consent_to_catalog": True, "start": "2025-01-01", "end": "2025-01-10"}
    with TestClient(create_app(_config(tmp_path), outbound_transport=httpx.MockTransport(mock))) as client:
        assert client.post(GEO + "/indices/from-scene", json={**payload, "consent_to_catalog": False}).json()["status"] == "consent_required"
        first = client.post(GEO + "/indices/from-scene", json=payload)
        second = client.post(GEO + "/indices/from-scene", json=payload)
        comparison = client.post(GEO + "/indices/compare-scenes", json={
            "boundary": BOUNDARY, "consent_to_catalog": True,
            "before_scene_id": SCENE_ID, "after_scene_id": "S2B_fixture_later",
        })
    assert first.status_code == 200, first.text
    result = first.json()
    assert result["status"] == "processed", first.text
    assert result["result"]["data_basis"] == "provider_satellite_reflectance"
    assert result["result"]["indices"]["NDVI"]["mean"] == pytest.approx(.5)
    assert result["retrieved_bytes"] > 0 and second.json()["retrieved_bytes"] == 0
    assert comparison.status_code == 200
    assert comparison.json()["result"]["status"] == "compared"
    assert comparison.json()["result"]["mean_change_on_common_pixels"]["NDVI"] == 0
    assert len(asset_requests) == 6
    assert secret not in first.text and secret not in caplog.text
