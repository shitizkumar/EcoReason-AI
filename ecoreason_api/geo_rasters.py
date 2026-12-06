import time
from contextlib import ExitStack
from dataclasses import dataclass

import numpy as np
import rasterio
from rasterio.enums import Resampling
from rasterio.errors import RasterioError, WindowError
from rasterio.features import geometry_mask, geometry_window
from rasterio.io import MemoryFile
from rasterio.transform import array_bounds
from rasterio.warp import reproject, transform_geom

from ecoreason_api.geo_contracts import SPECTRAL_BANDS, Observation, RasterGrid
from ecoreason_api.geometries import BoundaryMetrics, GeoError
from ecoreason_api.settings import Settings
from ecoreason_api.vegetation import vegetation_indices

TIFF_SIGNATURES = {b"II*\0", b"MM\0*", b"II+\0", b"MM\0+"}
SAFE_DTYPES = {"uint8", "uint16", "int16", "float32", "float64"}


def check_deadline(deadline: float) -> None:
    if time.monotonic() >= deadline:
        raise GeoError(504, "Raster processing exceeded its deadline.")


@dataclass(frozen=True)
class RasterResult:
    grid: RasterGrid
    source_grids: dict[str, tuple[int, float, float]]
    inside: np.ndarray
    indices: dict[str, np.ndarray]
    has_scl: bool


def _validate_dataset(src, settings: Settings, remote: bool) -> int:
    if src.driver != "GTiff" or src.count != 1 or src.subdatasets or src.dtypes[0] not in SAFE_DTYPES:
        raise GeoError(415, "Each upload must be a single-band GeoTIFF with a supported numeric type.")
    if len(src.files) != 1 or src.gcps[0] or src.rpcs is not None or src.tags(ns="GEOLOCATION"):
        raise GeoError(422, "External raster references and non-affine georeferencing are unsupported.")
    transform = src.transform
    if (not all(np.isfinite(tuple(transform))) or transform.a <= 0 or transform.e >= 0
            or transform.b != 0 or transform.d != 0):
        raise GeoError(422, "GeoTIFF requires a finite, north-up affine grid.")
    epsg = src.crs.to_epsg() if src.crs else None
    if epsg is None or not (epsg == 4326 or 32601 <= epsg <= 32660 or 32701 <= epsg <= 32760):
        raise GeoError(422, "GeoTIFF requires EPSG:4326 or a WGS84 UTM CRS.")
    if max(src.width, src.height) > (12_000 if remote else settings.geo_max_edge):
        raise GeoError(413, "Raster exceeds the dimensional limit.")
    if not remote and src.width * src.height > settings.geo_max_pixels:
        raise GeoError(413, "Raster exceeds the dimensional or pixel limit.")
    bytes_per_pixel = np.dtype(src.dtypes[0]).itemsize
    block_rows, block_cols = src.block_shapes[0]
    if block_rows * block_cols * bytes_per_pixel > min(settings.geo_max_decoded_bytes, 16_777_216):
        raise GeoError(413, "Raster decompression block exceeds the size limit.")
    return src.width * src.height * bytes_per_pixel


def _align(src, geom, reference, target_window, grid: RasterGrid, calibration, settings: Settings, deadline: float):
    check_deadline(deadline)
    transform = reference.window_transform(target_window)
    shape = (grid.height, grid.width)
    aligned = (src.crs == reference.crs and src.transform == reference.transform and src.shape == reference.shape)
    if aligned:
        window = target_window
    else:
        source_geom = transform_geom("EPSG:4326", src.crs, geom)
        try:
            window = geometry_window(src, [source_geom], pad_x=1, pad_y=1)
        except WindowError:
            return np.full(shape, np.nan, dtype=np.float32)
    if window.width * window.height > settings.geo_max_pixels:
        raise GeoError(413, "An aligned source window exceeds the pixel limit.")
    band = src.read(1, window=window, masked=True, out_dtype="float32").filled(np.nan)
    check_deadline(deadline)
    if calibration:
        if calibration.nodata is not None:
            band[band == calibration.nodata] = np.nan
        with np.errstate(invalid="ignore", over="ignore"):
            band *= calibration.scale
            band += calibration.offset
    if aligned:
        return band
    destination = np.full(shape, np.nan, dtype=np.float32)
    reproject(
        source=band, destination=destination, src_transform=src.window_transform(window),
        src_crs=src.crs, src_nodata=np.nan, dst_transform=transform, dst_crs=reference.crs,
        dst_nodata=np.nan, resampling=Resampling.nearest, num_threads=1, warp_mem_limit=16,
    )
    return destination


def process_rasters(
    files: dict[str, bytes], observation: Observation, farm: BoundaryMetrics,
    settings: Settings, deadline: float,
) -> RasterResult:
    def open_band(name, stack):
        content = files[name]
        if content[:4] not in TIFF_SIGNATURES:
            raise GeoError(415, "Only binary GeoTIFF uploads are accepted.")
        memory = stack.enter_context(MemoryFile(content, ext=".tif"))
        return stack.enter_context(memory.open(driver="GTiff", sharing=False))

    return process_sources(files, open_band, observation, farm, settings, deadline)


def process_sources(
    names, open_band, observation: Observation, farm: BoundaryMetrics,
    settings: Settings, deadline: float, *, remote: bool = False,
) -> RasterResult:
    if any(band not in names for band in SPECTRAL_BANDS):
        raise GeoError(422, "Missing a required BLUE, RED, NIR or SWIR GeoTIFF.")
    geom = farm.boundary.model_dump()
    datasets = {}
    decoded_bytes = 0
    try:
        with rasterio.Env(
            GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR", GDAL_PAM_ENABLED="NO", PROJ_NETWORK="OFF",
            GDAL_CACHEMAX=16 * 1024 * 1024, GDAL_NUM_THREADS="1",
        ), ExitStack() as stack:
            for name in names:
                check_deadline(deadline)
                src = open_band(name, stack)
                decoded_bytes += _validate_dataset(src, settings, remote)
                if not remote and decoded_bytes > settings.geo_max_decoded_bytes:
                    raise GeoError(413, "Combined decoded raster bands exceed the resource limit.")
                datasets[name] = src
            ref = datasets["nir"]
            target_geom = transform_geom("EPSG:4326", ref.crs, geom)
            try:
                # A boundless window allows explicit rejection of partially covered farms.
                window = geometry_window(ref, [target_geom], boundless=True)
            except WindowError:
                raise GeoError(422, "The farm does not overlap the NIR grid.") from None
            if (window.col_off < 0 or window.row_off < 0 or window.col_off + window.width > ref.width
                    or window.row_off + window.height > ref.height):
                raise GeoError(422, "NIR raster must cover the complete farm boundary.")
            transform = ref.window_transform(window)
            height, width = int(window.height), int(window.width)
            if (max(height, width) > settings.geo_max_edge or height * width > settings.geo_max_pixels
                    or height * width * 32 > settings.geo_max_decoded_bytes):
                raise GeoError(413, "The farm analysis grid exceeds the working size limit.")
            grid = RasterGrid(
                crs=ref.crs.to_string(), transform=list(tuple(transform)[:6]),
                bounds=list(array_bounds(height, width, transform)), width=width, height=height,
            )
            inside = geometry_mask([target_geom], out_shape=(height, width), transform=transform, invert=True)
            if not inside.any():
                raise GeoError(422, "The farm contains no NIR pixel centers.")
            spectral = {
                name: _align(datasets[name], geom, ref, window, grid, getattr(observation.calibration, name), settings, deadline)
                for name in SPECTRAL_BANDS
            }
            has_scl = "scl" in datasets
            eligible = inside
            if has_scl:
                scl = _align(datasets["scl"], geom, ref, window, grid, None, settings, deadline)
                eligible = inside & np.isin(scl, (4, 5, 6))
            indices = vegetation_indices(**spectral, eligible=eligible)
            check_deadline(deadline)
            signatures = {name: (src.crs.to_epsg(), *src.res) for name, src in datasets.items()}
    except (RasterioError, ValueError, OverflowError) as exc:
        if isinstance(exc, GeoError):
            raise
        raise GeoError(422, "GeoTIFF content or spatial alignment is invalid.") from None
    return RasterResult(grid, signatures, inside, indices, has_scl)
