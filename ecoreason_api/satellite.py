import re
import time
from collections import deque
from datetime import UTC, datetime

from ecoreason_api.geo_contracts import SENTINEL_BANDS, Scene, SceneQuery, SceneResult
from ecoreason_api.upstream import UpstreamFailure, UpstreamJSON

STAC_ENDPOINTS = {
    "planetary_computer": "https://planetarycomputer.microsoft.com/api/stac/v1/search",
    "copernicus": "https://stac.opensearch.dataspace.copernicus.eu/v1/search",
}
COLLECTION = "sentinel-2-l2a"
SAFE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,239}")


class StacSceneProvider:
    def __init__(self, http: UpstreamJSON, provider: str, max_per_minute: int = 15):
        self._http = http
        self.provider = provider
        self.url = STAC_ENDPOINTS[provider]
        self._max_per_minute = max_per_minute
        self._searches: deque[float] = deque()

    async def fetch(self, key: str) -> SceneResult:
        query = SceneQuery.model_validate_json(key)
        now = time.monotonic()
        while self._searches and now - self._searches[0] >= 60:
            self._searches.popleft()
        if len(self._searches) >= self._max_per_minute:
            raise UpstreamFailure("rate_limited", "Catalog search budget exhausted.")
        self._searches.append(now)
        body = {
            "collections": [COLLECTION],
            "bbox": query.bbox,
            "datetime": f"{query.start}T00:00:00Z/{query.end}T23:59:59.999999Z",
            "limit": query.limit,
        }
        if self.provider == "planetary_computer":
            body["query"] = {"eo:cloud_cover": {"lte": query.max_cloud_percent}}
        else:
            body["filter-lang"] = "cql2-json"
            body["filter"] = {"op": "<=", "args": [{"property": "eo:cloud_cover"}, query.max_cloud_percent]}
        payload = await self._http.search(self.url, body)
        if (not isinstance(payload, dict) or payload.get("type") != "FeatureCollection"
                or not isinstance(payload.get("features"), list) or len(payload["features"]) > query.limit):
            raise UpstreamFailure("invalid_output", "Catalog response was invalid.")
        scenes = []
        try:
            for feature in payload["features"]:
                scene = _parse_scene(feature)
                west, south, east, north = scene.bbox
                qwest, qsouth, qeast, qnorth = query.bbox
                intersects = west <= qeast and east >= qwest and south <= qnorth and north >= qsouth
                if (intersects and scene.cloud_percent <= query.max_cloud_percent
                        and query.start <= scene.acquired_at.astimezone(UTC).date() <= query.end):
                    scenes.append(scene)
        except (AttributeError, KeyError, TypeError, ValueError):
            raise UpstreamFailure("invalid_output", "Catalog returned unusable scene metadata.") from None
        return SceneResult(
            provider=self.provider, status="available" if scenes else "no_data", source_url=self.url,
            retrieved_at=datetime.now(UTC), scenes=sorted(scenes, key=lambda scene: scene.acquired_at, reverse=True),
        )


def _parse_scene(feature: dict) -> Scene:
    if feature["collection"] != COLLECTION or not SAFE_ID.fullmatch(feature["id"]):
        raise ValueError("Invalid scene identity.")
    properties = feature["properties"]
    assets = feature["assets"]
    if not isinstance(assets, dict):
        raise ValueError("Invalid assets.")
    available = {}
    # Catalog asset links are intentionally never copied, signed, or fetched.
    for key in assets:
        normalized = key.upper().replace("-", "_")
        for band, resolution in SENTINEL_BANDS.values():
            if normalized in (band, f"{band}_{resolution}M"):
                available[band] = resolution
    platform = properties.get("platform")
    if platform is not None and not SAFE_ID.fullmatch(platform):
        platform = None
    scene = Scene(
        id=feature["id"], acquired_at=properties["datetime"], bbox=feature["bbox"],
        cloud_percent=properties["eo:cloud_cover"], platform=platform, available_bands=available,
    )
    west, south, east, north = scene.bbox
    if not (-180 <= west < east <= 180 and -90 <= south < north <= 90):
        raise ValueError("Invalid scene bounds.")
    return scene
