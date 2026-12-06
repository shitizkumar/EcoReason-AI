import time

import numpy as np

from ecoreason_api.agronomy import REGIONAL_CROP_GUIDES, region_key
from ecoreason_api.climate import WeatherSeries, screen_weather_window
from ecoreason_api.farms import FarmRecord
from ecoreason_api.geo_contracts import AnalyzeRequest, CompareRequest, GeoContext, IndexAssessment, IndexComparison
from ecoreason_api.geo_rasters import RasterResult, check_deadline, process_rasters
from ecoreason_api.geometries import BoundaryMetrics
from ecoreason_api.settings import Settings
from ecoreason_api.soil import SoilAssessmentInput, SoilThresholds, assess_soil
from ecoreason_api.vegetation import make_overlay, pack_masks, summarize
from models import EnvironmentalState
from reasoning import assess


def contextual_notes(
    request: GeoContext, farm: FarmRecord | None, settings: Settings, thresholds: SoilThresholds,
) -> list[str]:
    state = request.state or (farm.state if farm else None)
    district = request.district or (farm.district if farm and (not request.state or request.state == farm.state) else None)
    season = request.season or (farm.season if farm else None)
    soil = request.soil or (farm.soil if farm else None)
    irrigation = request.irrigation_available
    if irrigation is None and farm:
        irrigation = farm.irrigation_available
    notes = []
    if state and district:
        guides = REGIONAL_CROP_GUIDES.get(region_key(state, district), ())
        if request.crop and season and any(
            guide.name.casefold() == request.crop.casefold()
            and any(window.season == season for window in guide.windows)
            for guide in guides
        ):
            notes.append("The crop and season have a local catalog entry. Compare the acquisition dates with crop development.")
    if season:
        notes.append(f"Reported season: {season}. Seasonal development can change vegetation indices.")
    if irrigation is not None:
        notes.append("Check irrigation history independently before interpreting index changes.")
    if soil and state:
        screen = assess_soil(
            SoilAssessmentInput(state=state, district=district, crop=request.crop, soil=soil),
            thresholds,
        )
        if screen.deficiency_indicators:
            nutrients = ", ".join(screen.deficiency_indicators)
            notes.append(f"Soil screening flagged low {nutrients} in the supplied sample. Check independently of the imagery.")
        environmental = assess(EnvironmentalState(
            organic_carbon=soil.organic_carbon_percent, rainfall_mm=request.annual_rainfall_mm,
        ))
        if environmental:
            notes.append("Supplied annual rainfall and soil carbon triggered the legacy soil-water screening rule.")
    if request.recent_weather:
        weather = WeatherSeries(
            kind="user_observations", source=request.weather_source or "User", timezone="Asia/Kolkata",
            days=sorted(request.recent_weather, key=lambda day: day.day),
        )
        if any(item.status == "flagged" for item in screen_weather_window(weather, settings, request.crop).indicators):
            notes.append("Supplied weather triggered an environmental screening flag. This does not identify the cause of any imagery pattern.")
    return notes


def analyze_indices(
    request: AnalyzeRequest, files: dict[str, bytes], boundary: BoundaryMetrics,
    notes: list[str], settings: Settings,
) -> IndexAssessment:
    deadline = time.monotonic() + settings.geo_processing_timeout_seconds
    result = process_rasters(files, request.observation, boundary, settings, deadline)
    return build_assessment(request, result, boundary, notes, settings, deadline)


def build_assessment(
    request: AnalyzeRequest, result: RasterResult, boundary: BoundaryMetrics,
    notes: list[str], settings: Settings, deadline: float, *, remote: bool = False,
) -> IndexAssessment:
    stats, masks = {}, {}
    for name, values in result.indices.items():
        check_deadline(deadline)
        stats[name] = summarize(values, result.inside)
        masks[name] = pack_masks(values, result.inside)
    screening = None
    ndvi = stats["NDVI"]
    if ndvi.mean is not None and ndvi.coverage_percent >= settings.geo_min_common_coverage * 100:
        if ndvi.mean < settings.geo_ndvi_sparse_cutoff:
            screening = "low_mean_ndvi"
        elif ndvi.mean >= settings.geo_ndvi_dense_cutoff:
            screening = "high_mean_ndvi"
        else:
            screening = "intermediate_mean_ndvi"
    overlay = None
    if request.overlay_index and stats[request.overlay_index].valid_pixels:
        overlay = make_overlay(request.overlay_index, result.indices[request.overlay_index], result.grid)
    check_deadline(deadline)
    limitations = [
        ("Scene time and radiometry are read from Planetary Computer and Sentinel-2 product metadata."
         if remote else "Inputs, acquisition date and radiometry are caller-declared."),
        "Nearest-neighbor alignment to the NIR pixel grid does not improve the native spatial resolution.",
        "Mean NDVI categories are configurable screening heuristics. Imagery does not identify a disease, nutrient deficiency or yield.",
    ]
    if not result.has_scl:
        limitations.append("No SCL was supplied. Cloud and shadow contamination could remain.")
    return IndexAssessment(
        status="calculated" if any(item.valid_pixels for item in stats.values()) else "no_valid_pixels",
        data_basis="provider_satellite_reflectance" if remote else "user_supplied_satellite_reflectance",
        observation=request.observation, boundary=boundary, grid=result.grid,
        source_band_grids=result.source_grids,
        farm_pixels=int(np.count_nonzero(result.inside)),
        cloud_mask="sentinel2_scl" if result.has_scl else "unavailable",
        indices=stats, masks=masks, overlay=overlay, screening_category=screening,
        context=notes, limitations=limitations,
    )


def compare_indices(
    request: CompareRequest, before_files: dict[str, bytes], after_files: dict[str, bytes],
    boundary: BoundaryMetrics, notes: list[str], settings: Settings,
) -> IndexComparison:
    deadline = time.monotonic() + settings.geo_processing_timeout_seconds
    before = process_rasters(before_files, request.before, boundary, settings, deadline)
    after = process_rasters(after_files, request.after, boundary, settings, deadline)
    return build_comparison(request, before, after, notes, settings, deadline)


def build_comparison(
    request: CompareRequest, before: RasterResult, after: RasterResult, notes: list[str],
    settings: Settings, deadline: float,
) -> IndexComparison:
    shared_bands = before.source_grids.keys() & after.source_grids.keys()
    spatially_compatible = before.grid == after.grid and all(
        before.source_grids[band] == after.source_grids[band] for band in shared_bands
    )
    compatible = all((
        spatially_compatible, before.has_scl, after.has_scl,
        request.before.radiometry == request.after.radiometry,
        request.before.sensor == request.after.sensor,
        request.before.processing_level == request.after.processing_level,
    ))
    limitations = [
        "Changes are signed differences on the same valid farm pixels. Dates, season, weather and acquisition conditions can influence changes.",
    ]
    if not spatially_compatible:
        limitations.append("The clipped grid or source CRS and resolution differ between observations.")
    if request.before.radiometry != request.after.radiometry:
        limitations.append("The observations have different declared radiometry.")
    if not (before.has_scl and after.has_scl):
        limitations.append("Both observations require SCL for change estimates.")
    common_coverage, change, earlier, later = {}, {}, {}, {}
    for name in before.indices:
        check_deadline(deadline)
        first, second = before.indices[name], after.indices[name]
        earlier[name], later[name] = summarize(first, before.inside), summarize(second, after.inside)
        if compatible:
            shared = np.isfinite(first) & np.isfinite(second)
            count = np.count_nonzero(shared)
            coverage = count / np.count_nonzero(before.inside)
            common_coverage[name] = float(coverage * 100)
            if coverage >= settings.geo_min_common_coverage:
                change[name] = float((second[shared].astype(np.float64) - first[shared]).mean())
    check_deadline(deadline)
    status = "incompatible"
    if compatible:
        status = "compared" if len(change) == len(earlier) else "partially_compared" if change else "insufficient_coverage"
    return IndexComparison(
        status=status, before=request.before, after=request.after,
        before_grid=before.grid, after_grid=after.grid,
        spatially_compatible=spatially_compatible, before_indices=earlier, after_indices=later,
        common_coverage_percent=common_coverage, mean_change_on_common_pixels=change,
        absolute_mean_change_on_common_pixels={name: abs(value) for name, value in change.items()},
        context=notes, limitations=limitations,
    )
