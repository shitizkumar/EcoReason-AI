"""Run with python -m scripts.benchmark_twin from the repository root."""

import argparse
import json
import os
import platform
import statistics
import subprocess
import sys
import time
from uuid import UUID

from ecoreason_api.farms import FarmRecord
from ecoreason_api.optimization import OptimizationRequest, optimize
from ecoreason_api.settings import Settings
from ecoreason_api.soil import SoilThresholds
from ecoreason_api.sustainability import EcoPolicy
from ecoreason_api.twin import simulate_farm
from scripts.benchmark_memory import peak_working_set


def benchmark(size: int, samples: int) -> dict:
    farm = FarmRecord(
        id=UUID(int=1), name="Synthetic benchmark farm", state="Tamil Nadu", district="Coimbatore",
        area=2, area_unit="acre", season="Kharif", irrigation_available=True, soil_type="loam",
        soil={"ph": 6.3, "organic_carbon_percent": .6,
              "provenance": {"kind": "demonstration", "source": "Benchmark fixture"}},
    )
    request = OptimizationRequest(scenarios=[
        {
            "name": f"Scenario {index:03d}", "crop": "Maize" if index % 2 else "Groundnut",
            "average_growing_temperature_c": 28, "growing_period_rainfall_mm": 450 + index,
            "economics": {
                "expected_yield": 14 + index % 7, "yield_mass_unit": "quintal", "yield_basis": "per_acre",
                "price": 2100 + 3 * index, "price_unit": "quintal",
                "cultivation_cost": 20_000 + 20 * index, "cost_basis": "per_acre",
            },
            "management": {
                "provenance": {"kind": "demonstration", "source": "Benchmark fixture"},
                "protective_cover_percent": 40 + index % 40, "habitat_area_percent": 5,
                "irrigation_m3_per_ha": 1500 + index, "irrigation_reference_m3_per_ha": 2500,
                "synthetic_n_kg_per_ha": 85, "synthetic_n_reference_kg_per_ha": 100,
            },
        }
        for index in range(size)
    ])
    settings, soil, eco = Settings(), SoilThresholds(), EcoPolicy()
    initial_peak = peak_working_set()
    durations = []
    for index in range(samples + 3):
        started = time.perf_counter()
        simulation = simulate_farm(farm, request, settings, soil, eco)
        result = optimize(simulation, request)
        data = result.model_dump_json()
        elapsed = time.perf_counter() - started
        if len(result.alternatives) != size:
            raise RuntimeError("The synthetic fixture failed the optimization eligibility checks.")
        if index >= 3:
            durations.append(elapsed)
    median = statistics.median(durations)
    p95 = statistics.quantiles(durations, n=100, method="inclusive")[94]
    return {
        "scenarios": size, "samples": samples, "warmups": 3, "errors": 0, "response_bytes": len(data.encode()),
        "median_ms": round(1000 * median, 2), "p95_ms": round(1000 * p95, 2),
        "scenarios_per_second": round(size / median),
        "pre_run_peak_bytes": initial_peak, "process_peak_working_set_bytes": peak_working_set(),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--size", type=int, choices=(10, 100))
    parser.add_argument("--samples", type=int, default=30)
    args = parser.parse_args()
    if args.samples < 2:
        parser.error("Use at least two measured samples.")
    if args.size:
        print(json.dumps(benchmark(args.size, args.samples)))
    else:
        print(platform.platform(), platform.processor(), f"{os.cpu_count()} logical CPUs", flush=True)
        for size in (10, 100):
            subprocess.run(
                [sys.executable, "-m", "scripts.benchmark_twin", "--size", str(size), "--samples", str(args.samples)],
                check=True,
            )
