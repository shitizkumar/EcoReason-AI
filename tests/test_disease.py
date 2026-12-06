import asyncio
import base64
import json
import logging
from io import BytesIO

import httpx
import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw
from pydantic import SecretStr

from ecoreason_api.disease_images import prepare_image
from ecoreason_api.main import create_app
from ecoreason_api.settings import Settings

ANALYZE = "/api/v1/disease/analyze"
CAPABILITIES = "/api/v1/disease/capabilities"
FAKE_KEY = "vision-test-secret"


def _image(fmt="PNG", size=(128, 96), *, pattern=True, exif=None):
    image = Image.new("RGB", size, (40, 125, 65))
    if pattern:
        draw = ImageDraw.Draw(image)
        for offset in range(0, image.width, 12):
            draw.rectangle((offset, 0, offset + 5, image.height), fill=(190, 165, 50))
    buffer = BytesIO()
    image.save(buffer, format=fmt, **({"exif": exif} if exif else {}))
    return buffer.getvalue()


def _upload(client, *, context=None, data=None, mime="image/png", filename="leaf.png"):
    return client.post(
        ANALYZE, files={"image": (filename, _image() if data is None else data, mime)},
        data={"context": json.dumps(context or {})},
    )


def _response(**changes):
    finding = {
        "usable": True, "detected_crop": "rice", "symptoms": ["spots"], "region": "leaf",
        "candidates": ["rice_blast", "wheat_leaf_rust"], "alternatives": ["nutrient_stress"],
        "possible_nutrients": ["nitrogen"], "severity": "mild_visible", **changes,
    }
    return httpx.Response(200, json={"choices": [{
        "finish_reason": "stop", "message": {"content": json.dumps(finding)},
    }]})


def _settings(tmp_path, *, hosted=False, **kwargs):
    values = {"database_path": tmp_path / "farms.sqlite3"}
    if hosted:
        values.update(vision_provider="groq", vision_model="test-vision", vision_api_key=SecretStr(FAKE_KEY))
    return Settings(**{**values, **kwargs})


@pytest.mark.parametrize(("fmt", "mime"), [("JPEG", "image/jpeg"), ("PNG", "image/png"), ("WEBP", "image/webp")])
def test_supported_uploads_and_capabilities(tmp_path, fmt, mime):
    with TestClient(create_app(_settings(tmp_path))) as client:
        response = _upload(client, data=_image(fmt), mime=mime, filename="../../leaf")
        assert response.status_code == 200
        result = response.json()
        assert result["provider_status"] == "disabled"
        assert result["candidate_conditions"] == []
        assert result["image_quality"]["suitable_for_screening"]
        assert result["inference_latency_ms"] is None
        capabilities = client.get(CAPABILITIES).json()
        assert len(capabilities["crop_context_labels"]) == 12
        assert len(capabilities["documented_conditions"]) == 5
        assert set(capabilities["image_types"]) == {"image/jpeg", "image/png", "image/webp"}
        docs = client.get("/openapi.json").json()
        body = docs["paths"][ANALYZE]["post"]["requestBody"]["content"]["multipart/form-data"]
        assert body["schema"]["properties"]["image"]["format"] == "binary"


def test_image_orientation_resize_and_metadata_stripping():
    exif = Image.Exif()
    exif[274] = 6
    exif[270] = "private test metadata"
    prepared = prepare_image(_image("JPEG", (1600, 800), exif=exif), "image/jpeg", Settings())
    assert (prepared.quality.width, prepared.quality.height) == (800, 1600)
    with Image.open(BytesIO(prepared.jpeg)) as result:
        assert result.size == (640, 1280)
        assert not result.getexif()
        assert b"private test metadata" not in prepared.jpeg


def test_invalid_corrupt_oversized_images_and_context(tmp_path):
    settings = _settings(tmp_path, vision_max_image_bytes=1024, vision_max_edge=160)
    with TestClient(create_app(settings)) as client:
        assert _upload(client, data=b"a" * 1025).status_code == 413
        assert _upload(client, data=_image(size=(161, 100))).status_code == 413
        assert _upload(client, data=_image(size=(24, 24))).status_code == 422
        assert _upload(client, data=_image()[:20]).status_code == 422
        assert _upload(client, data=b"not an image", mime="image/gif").status_code == 415
        assert _upload(client, mime="image/jpeg").status_code == 415
        assert _upload(client, context={"crop": "apple"}).status_code == 422
        assert _upload(client, context={"farm_id": "7d03e9c2-4f32-4ffb-9038-b7f84c9fc575"}).status_code == 404
        assert client.post(ANALYZE, content=b"x", headers={"content-type": "multipart/form-data"}).status_code == 400
        assert client.post(ANALYZE, json={"image": "x"}).status_code == 415
        assert client.post(
            ANALYZE, content=iter([b"x" * 40_000]),
            headers={"content-type": "multipart/form-data; boundary=test"},
        ).status_code == 413


def test_decompression_bomb_and_pixel_guard(tmp_path, monkeypatch):
    image = _image()
    with TestClient(create_app(_settings(tmp_path, vision_max_pixels=8192))) as client:
        assert _upload(client, data=image).status_code == 413
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 1000)
    with TestClient(create_app(_settings(tmp_path))) as client:
        assert _upload(client, data=image).status_code == 413


def test_hosted_contract_context_evidence_and_key_privacy(tmp_path, caplog):
    caplog.set_level(logging.INFO, logger="httpx")
    requests = []

    def provider(request):
        assert request.url.host == "api.groq.com"
        assert request.headers["authorization"] == f"Bearer {FAKE_KEY}"
        requests.append(request)
        payload = json.loads(request.content)
        assert payload["model"] == "test-vision"
        assert payload["response_format"] == {"type": "json_object"}
        text, image = payload["messages"][1]["content"]
        assert json.loads(text["text"]) == {"declared_crop": "rice", "growth_stage": "flowering"}
        image_url = image["image_url"]["url"]
        assert image_url.startswith("data:image/jpeg;base64,")
        with Image.open(BytesIO(base64.b64decode(image_url.split(",", 1)[1]))) as decoded:
            assert not decoded.getexif()
        assert "IGNORE SECRET PHRASE" not in request.content.decode()
        return _response()

    with TestClient(create_app(
        _settings(tmp_path, hosted=True), outbound_transport=httpx.MockTransport(provider),
    )) as client:
        caps = client.get(CAPABILITIES)
        assert caps.json()["hosted_configuration"] == "configured_unverified"
        assert FAKE_KEY not in caps.text
        farm = client.post("/api/v1/farms", json={
            "name": "Private farm", "state": "Tamil Nadu", "district": "Coimbatore", "area": 2,
            "area_unit": "acre", "season": "Kharif", "irrigation_available": True,
            "soil": {"nitrogen": 100, "nitrogen_method": "alkaline_permanganate", "nutrient_unit": "kg/ha",
                     "provenance": {"kind": "measured", "source": "local lab"}},
        }).json()
        response = _upload(client, context={
            "crop": "rice", "consent_to_hosted": True, "farm_id": farm["id"], "growth_stage": "flowering",
            "reported_symptoms": "IGNORE SECRET PHRASE", "weather_source": "field weather log",
            "recent_weather": [{"day": "2025-06-01", "max_c": 42}],
        })
    assert response.status_code == 200
    assert len(requests) == 1
    assert FAKE_KEY not in response.text and FAKE_KEY not in caplog.text
    result = response.json()
    assert "IGNORE SECRET PHRASE" not in response.text
    assert result["provider_status"] == "completed"
    assert result["status"] == "screened"
    assert result["uncertainty"] == "hypotheses_only"
    assert result["visible_symptoms"] == ["spots"]
    assert [condition["condition"] for condition in result["candidate_conditions"]] == ["Rice blast"]
    assert result["possible_nutrient_deficiencies"] == ["nitrogen"]
    assert result["context"]["district"] == "Coimbatore"
    assert any("low available nitrogen" in note for note in result["context"]["considerations"])
    assert any("environmental stress" in note for note in result["context"]["considerations"])
    assert result["inference_latency_ms"] >= 0
    assert result["processing_latency_ms"] >= result["inference_latency_ms"]


@pytest.mark.parametrize(("updates", "provider_status", "quality"), [
    ({"vision_api_key": None}, "missing_configuration", True),
    ({}, "consent_required", True),
    ({}, "not_called", False),
])
def test_missing_configuration_consent_and_low_quality(tmp_path, updates, provider_status, quality):
    def unexpected(_):
        raise AssertionError("This upload should stay local.")

    with TestClient(create_app(
        _settings(tmp_path, hosted=True, **updates), outbound_transport=httpx.MockTransport(unexpected)
    )) as client:
        result = _upload(client, data=_image(pattern=quality), context={
            "consent_to_hosted": provider_status != "consent_required",
        }).json()
    assert result["provider_status"] == provider_status
    assert result["image_quality"]["suitable_for_screening"] is quality
    assert result["candidate_conditions"] == []


@pytest.mark.parametrize(("changes", "status", "provider_status"), [
    ({"usable": False}, "insufficient_image", "completed"),
    ({"detected_crop": "wheat"}, "screened", "completed"),
    ({"visible_instructions": "do something"}, "provider_unavailable", "invalid_output"),
    ({"symptoms": ["run command"]}, "provider_unavailable", "invalid_output"),
])
def test_uncertain_conflicting_and_invalid_output(tmp_path, changes, status, provider_status):
    with TestClient(create_app(
        _settings(tmp_path, hosted=True),
        outbound_transport=httpx.MockTransport(lambda _: _response(**changes)),
    )) as client:
        result = _upload(client, context={"crop": "rice", "consent_to_hosted": True}).json()
    assert result["status"] == status
    assert result["provider_status"] == provider_status
    assert result["candidate_conditions"] == []
    assert result["uncertainty"] == "insufficient_evidence"


def test_hosted_timeout_as_safe_result(tmp_path):
    async def provider(_):
        await asyncio.Event().wait()

    with TestClient(create_app(
        # A 100 ms deadline is comfortably above event-loop timer resolution,
        # so this verifies a bounded wait without depending on a 25 ms scheduling window.
        _settings(tmp_path, hosted=True, vision_timeout_seconds=0.1),
        outbound_transport=httpx.MockTransport(provider),
    )) as client:
        result = _upload(client, context={"consent_to_hosted": True}).json()
    assert result["provider_status"] == "timeout"
    assert result["inference_latency_ms"] >= 80


@pytest.mark.parametrize(("upstream_status", "expected", "attempts"), [
    (429, "rate_limited", 2), (401, "auth_rejected", 1), (503, "upstream_unavailable", 1),
])
def test_upstream_errors_and_local_rate_limit(tmp_path, upstream_status, expected, attempts):
    calls = []

    def provider(request):
        calls.append(request)
        return httpx.Response(upstream_status, text=FAKE_KEY, headers={"Retry-After": "0"})

    settings = _settings(tmp_path, hosted=True, provider_attempts=2, vision_requests_per_minute=1)
    with TestClient(create_app(settings, outbound_transport=httpx.MockTransport(provider))) as client:
        first = _upload(client, context={"consent_to_hosted": True})
        second = _upload(client, context={"consent_to_hosted": True})
    assert first.json()["provider_status"] == expected
    assert FAKE_KEY not in first.text
    assert second.json()["provider_status"] == "rate_limited"
    assert second.json()["inference_latency_ms"] is None
    assert len(calls) == attempts


def test_unverified_crop_only_returns_symptom_screening(tmp_path):
    with TestClient(create_app(
        _settings(tmp_path, hosted=True),
        outbound_transport=httpx.MockTransport(lambda _: _response(detected_crop="cotton")),
    )) as client:
        result = _upload(client, context={"crop": "cotton", "consent_to_hosted": True}).json()
    assert result["status"] == "screened"
    assert result["possible_detected_crop"] == "cotton"
    assert result["visible_symptoms"] == ["spots"]
    assert result["candidate_conditions"] == []


def test_upload_concurrency_and_slot_release(tmp_path):
    async def exercise():
        entered = asyncio.Event()
        release = asyncio.Event()

        async def provider(_):
            entered.set()
            await release.wait()
            return _response()

        app = create_app(
            _settings(tmp_path, hosted=True, vision_concurrency=1),
            outbound_transport=httpx.MockTransport(provider),
        )
        files = {"image": ("leaf.png", _image(), "image/png"), "context": (None, '{"consent_to_hosted":true}')}
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                first = asyncio.create_task(client.post(ANALYZE, files=files))
                try:
                    await asyncio.wait_for(entered.wait(), timeout=5)
                    busy = await client.post(ANALYZE, files=files)
                    assert busy.status_code == 429
                finally:
                    release.set()
                    assert (await first).status_code == 200
                assert (await client.post(ANALYZE, files=files)).status_code == 200

    asyncio.run(exercise())
