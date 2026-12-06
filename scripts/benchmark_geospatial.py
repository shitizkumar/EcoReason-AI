"""Run with python -m scripts.benchmark_geospatial from the repository root."""

import argparse
import json
import os
import platform
import subprocess
import sys
import time

import numpy as np
from rasterio.io import MemoryFile
from rasterio.transform import from_origin

from ecoreason_api.geo_analysis import analyze_indices
from ecoreason_api.geo_contracts import AnalyzeRequest
from ecoreason_api.geometries import boundary_metrics
from ecoreason_api.settings import Settings
from scripts.benchmark_memory import peak_working_set


def raster(data: np.ndarray, pixel_size: float) -> bytes:
    with MemoryFile() as file:
        with file.open(
            driver="GTiff", width=data.shape[1], height=data.shape[0], count=1, dtype=data.dtype,
            transform=from_origin(77, 11, pixel_size, pixel_size), crs="EPSG:4326",
            tiled=True, blockxsize=128, blockysize=128, compress="deflate",
        ) as dst:
            dst.write(data, 1)
        return file.read()


def benchmark(size: int, samples: int) -> dict:
    rng = np.random.default_rng(6)
    pixel = 0.00009
    files = {
        name: raster(rng.integers(value - 200, value + 200, (size, size), dtype=np.uint16), pixel)
        for name, value in (("blue", 2000), ("red", 3000), ("nir", 6500))
    }
    files["swir"] = raster(rng.integers(3500, 4500, (size // 2, size // 2), dtype=np.uint16), 2 * pixel)
    cloud = np.full((size // 2, size // 2), 4, dtype=np.uint8)
    cloud[::20] = 9
    files["scl"] = raster(cloud, 2 * pixel)
    west, north = 77 + pixel / 4, 11 - pixel / 4
    east, south = 77 + pixel * (size - .25), 11 - pixel * (size - .25)
    boundary = {
        "type": "Polygon", "coordinates": [[[west, south], [east, south], [east, north], [west, north], [west, south]]],
    }
    request = AnalyzeRequest(
        boundary=boundary,
        observation={
            "date": "2025-01-01", "scene_id": "synthetic-benchmark", "source": "Synthetic benchmark fixture",
            "radiometry": "Test scale and offset",
            "calibration": {key: {"scale": .0001, "offset": -.1} for key in ("blue", "red", "nir", "swir")},
        },
    )
    settings = Settings()
    geometry_times, raster_times = [], []
    initial_peak = peak_working_set()
    for index in range(samples + 2):
        started = time.perf_counter()
        farm = boundary_metrics(request.boundary, settings.geo_max_area_ha)
        raster_start = time.perf_counter()
        result = analyze_indices(request, files, farm, [], settings)
        done = time.perf_counter()
        if index >= 2:
            geometry_times.append(1_000 * (raster_start - started))
            raster_times.append(1_000 * (done - raster_start))
    valid = result.indices["NDVI"].valid_pixels
    median_ms, p95_ms = np.percentile(raster_times, [50, 95])
    return {
        "size": size, "samples": samples, "warmups": 2, "synthetic_upload_bytes": sum(map(len, files.values())),
        "median_ms": round(float(median_ms), 2), "p95_ms": round(float(p95_ms), 2),
        "geometry_median_ms": round(float(np.median(geometry_times)), 3), "valid_pixels": valid,
        "valid_pixels_per_second": round(valid * 1000 / median_ms), "errors": 0,
        "pre_analysis_peak_bytes": initial_peak, "process_peak_working_set_bytes": peak_working_set(),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--size", type=int, choices=(256, 512, 1024))
    parser.add_argument("--samples", type=int, default=20)
    args = parser.parse_args()
    if args.samples < 2:
        parser.error("Use at least two measured samples.")
    if args.size:
        print(json.dumps(benchmark(args.size, args.samples)))
        return
    print(platform.platform(), platform.processor(), f"{os.cpu_count()} logical CPUs", flush=True)
    for size in (256, 512, 1024):
        subprocess.run(
            [sys.executable, "-m", "scripts.benchmark_geospatial", "--size", str(size), "--samples", str(args.samples)],
            check=True,
        )


if __name__ == "__main__":
    main()
