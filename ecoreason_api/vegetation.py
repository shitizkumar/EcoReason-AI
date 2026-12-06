import base64
from io import BytesIO

import numpy as np
from PIL import Image

from ecoreason_api.geo_contracts import IndexStats, Overlay, PixelMasks, RasterGrid


def vegetation_indices(
    blue: np.ndarray, red: np.ndarray, nir: np.ndarray, swir: np.ndarray, eligible: np.ndarray,
) -> dict[str, np.ndarray]:
    shape = nir.shape
    if any(value.shape != shape for value in (blue, red, swir, eligible)):
        raise ValueError("Vegetation index arrays must share a grid.")

    def valid(band: np.ndarray) -> np.ndarray:
        return np.isfinite(band) & (band >= 0) & (band <= 1)

    def ratio(numerator: np.ndarray, denominator: np.ndarray, applicable: np.ndarray) -> np.ndarray:
        result = np.full(shape, np.nan, dtype=np.float32)
        use = applicable & np.isfinite(denominator) & (np.abs(denominator) > 1e-6)
        np.divide(numerator, denominator, where=use, out=result)
        result[~np.isfinite(result)] = np.nan
        return result

    red_nir = eligible & valid(red) & valid(nir)
    with np.errstate(invalid="ignore", over="ignore", divide="ignore"):
        return {
            "NDVI": ratio(nir - red, nir + red, red_nir),
            "NDMI": ratio(nir - swir, nir + swir, eligible & valid(nir) & valid(swir)),
            "EVI": ratio(2.5 * (nir - red), nir + 6 * red - 7.5 * blue + 1, red_nir & valid(blue)),
        }


def summarize(values: np.ndarray, inside: np.ndarray) -> IndexStats:
    sample = values[np.isfinite(values) & inside]
    total = int(np.count_nonzero(inside))
    coverage = 100 * sample.size / total
    options = {}
    if sample.size:
        p10, p50, p90 = np.percentile(sample, [10, 50, 90])
        options = {
            "minimum": float(sample.min()), "maximum": float(sample.max()),
            "mean": float(sample.mean(dtype=np.float64)), "median": float(p50),
            "stddev": float(sample.std(dtype=np.float64)), "p10": float(p10), "p90": float(p90),
        }
    return IndexStats(
        valid_pixels=sample.size, invalid_pixels=total - sample.size, coverage_percent=coverage, **options,
    )


def pack_masks(values: np.ndarray, inside: np.ndarray) -> PixelMasks:
    valid = np.isfinite(values) & inside
    return PixelMasks(
        valid_base64=base64.b64encode(np.packbits(valid)).decode("ascii"),
        invalid_base64=base64.b64encode(np.packbits(inside & ~valid)).decode("ascii"),
    )


def make_overlay(index: str, values: np.ndarray, grid: RasterGrid) -> Overlay:
    # Clamp only the display color ramp. The statistics use the original values.
    valid = np.isfinite(values)
    strength = (np.clip(np.where(valid, values, 0), -1, 1) + 1) / 2
    rgba = np.empty((*values.shape, 4), dtype=np.uint8)
    rgba[..., 0] = 215 - 170 * strength
    rgba[..., 1] = 80 + 110 * strength
    rgba[..., 2] = 42
    rgba[..., 3] = np.where(valid, 255, 0)
    with BytesIO() as output:
        Image.fromarray(rgba).save(output, format="PNG", compress_level=3)
        return Overlay(index=index, png_base64=base64.b64encode(output.getvalue()).decode("ascii"), grid=grid)
