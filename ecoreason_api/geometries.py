from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

Longitude = Annotated[float, Field(ge=-180, le=180)]
Latitude = Annotated[float, Field(ge=-90, le=90)]
Position = Annotated[list[Annotated[float, Field(allow_inf_nan=False)]], Field(min_length=2, max_length=2)]
Ring = Annotated[list[Position], Field(min_length=4, max_length=2048)]
PolygonCoordinates = Annotated[list[Ring], Field(min_length=1, max_length=24)]
MAX_VERTICES = 2048
ACRE_IN_HA = 0.40468564224


class GeoError(ValueError):
    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status = status


class GeometryContract(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)

    @field_validator("coordinates", mode="before", check_fields=False)
    @classmethod
    def limit_vertices(cls, coordinates):
        # Check complexity before validating individual positions.
        count = 0
        pending = [(coordinates, 0)]
        while pending:
            node, depth = pending.pop()
            if not isinstance(node, list) or not node:
                raise ValueError("Invalid or empty coordinate array.")
            if isinstance(node[0], list):
                if depth >= 3 or len(node) > MAX_VERTICES:
                    raise ValueError("Boundary coordinates exceed complexity limits.")
                pending.extend((child, depth + 1) for child in node)
            else:
                count += 1
                if count > MAX_VERTICES or len(node) != 2:
                    raise ValueError("Boundary coordinates exceed complexity limits.")
        return coordinates


class PolygonBoundary(GeometryContract):
    type: Literal["Polygon"]
    coordinates: PolygonCoordinates


class MultiPolygonBoundary(GeometryContract):
    type: Literal["MultiPolygon"]
    coordinates: Annotated[list[PolygonCoordinates], Field(min_length=1, max_length=24)]


Boundary = Annotated[PolygonBoundary | MultiPolygonBoundary, Field(discriminator="type")]
BBox = list[float]


class BoundaryMetrics(GeometryContract):
    boundary: Boundary
    bbox: BBox
    centroid: Position
    area_ha: float
    area_acres: float
    crs: str = "EPSG:4326"


def boundary_metrics(boundary: Boundary, max_area_ha: float) -> BoundaryMetrics:
    try:
        from pyproj import Geod, Transformer
        from shapely import transform
        from shapely.geometry import shape
        from shapely.geometry.polygon import orient
    except ImportError:
        raise GeoError(503, "Install the optional geospatial dependencies.") from None

    polygons = boundary.coordinates if boundary.type == "MultiPolygon" else [boundary.coordinates]
    for polygon in polygons:
        for ring in polygon:
            if ring[0] != ring[-1]:
                raise GeoError(422, "Each boundary ring must be closed.")
            if any(not (-180 <= lon <= 180 and -90 <= lat <= 90) for lon, lat in ring):
                raise GeoError(422, "Boundary coordinates fall outside longitude or latitude limits.")
    geometry = shape(boundary.model_dump())
    west, south, east, north = geometry.bounds
    if (east - west > 3 or north - south > 3 or south < -80 or north > 84):
        raise GeoError(422, "Boundary exceeds the supported local projection extent.")
    if geometry.is_empty or not geometry.is_valid:
        raise GeoError(422, "Boundary has invalid topology, such as crossing rings or overlapping polygons.")
    geod = Geod(ellps="WGS84")
    # Normalize winding only in the area calculation so holes subtract correctly.
    parts = geometry.geoms if boundary.type == "MultiPolygon" else [geometry]
    area = sum(abs(geod.geometry_area_perimeter(orient(part, sign=1))[0]) for part in parts) / 10_000
    if not 0 < area <= max_area_ha:
        raise GeoError(422, "Boundary area falls outside the supported farm limit.")
    longitude, latitude = (east + west) / 2, (north + south) / 2
    zone = min(60, int((longitude + 180) // 6) + 1)
    utm = (32600 if latitude >= 0 else 32700) + zone
    projected = transform(geometry, Transformer.from_crs(4326, utm, always_xy=True).transform, interleaved=False)
    center = projected.centroid
    lon, lat = Transformer.from_crs(utm, 4326, always_xy=True).transform(center.x, center.y)
    return BoundaryMetrics(
        boundary=boundary, bbox=[west, south, east, north], centroid=[lon, lat],
        area_ha=area, area_acres=area / ACRE_IN_HA,
    )
