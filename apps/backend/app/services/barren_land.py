"""
Barren and Underutilized Land Detection Service for AgriNexus AI.

Replaces hardcoded offset polygons with a lightweight, real geospatial raster pipeline:
  1. ESA WorldCover 10m (2021 v200) via Microsoft Planetary Computer STAC:
     - Masks out Built-up (50), Permanent Water (80), Tree Cover (10), Wetland (90),
       Mangroves (95), and Snow/Ice (70).
     - Protects Cropland (40) from being misclassified as definitively barren due to
       recent harvest or temporary fallow.
  2. Multi-date Sentinel-2 L2A via Element84 Earth Search STAC:
     - Computes cloud-masked NDVI and Bare Soil Index (BSI using SWIR16, Red, NIR, Blue)
       across multiple dates (up to 3 clear scenes over ~240 days) to verify temporal
       vegetation persistence.
  3. Raster-to-Vector Polygonization:
     - Extracts actual connected-component polygons from the filtered raster mask,
       computes exact WGS84 geodesic area, and attaches full DataProvenance.

Supports LIVE, REPLAY, and explicit SIMULATION modes.
Never silently falls back to hardcoded offset parcels in LIVE or REPLAY mode.
"""

from __future__ import annotations

import logging
import math
import os
import time

# Prevent GDAL/rasterio HTTP range reads from hanging indefinitely on flaky S3/Azure tiles
os.environ.setdefault("GDAL_HTTP_TIMEOUT", "15")
os.environ.setdefault("GDAL_HTTP_MAX_RETRY", "1")
os.environ.setdefault("GDAL_HTTP_RETRY_DELAY", "1")
from datetime import date, timedelta
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import requests
from pyproj import Transformer
from scipy import ndimage
from shapely.geometry import Point, box, mapping, shape
from shapely.ops import transform as shapely_transform

from app.services.geospatial.geometry import calculate_geodesic_area
from app.services.realdata.provenance import (
    DataClassification,
    DataMode,
    DataProvenance,
    LocalJsonCache,
    QualityStatus,
    resolve_data_mode,
)
from app.services.realdata.sentinel2 import (
    SCL_INVALID_CLASSES,
    STAC_API_URL as S2_STAC_URL,
    STAC_COLLECTION as S2_COLLECTION,
    to_reflectance,
)
from app.services.sar.provider import MPC_STAC_URL, sign_mpc_href

logger = logging.getLogger(__name__)

WORLDCOVER_COLLECTION = "esa-worldcover"
WORLDCOVER_LABELS = {
    10: "Tree cover",
    20: "Shrubland",
    30: "Grassland",
    40: "Cropland",
    50: "Built-up",
    60: "Bare / sparse vegetation",
    70: "Snow and ice",
    80: "Permanent water bodies",
    90: "Herbaceous wetland",
    95: "Mangroves",
    100: "Moss and lichen",
}
# Hard exclusions (never barren agricultural candidates)
WORLDCOVER_EXCLUDED = {10, 50, 70, 80, 90, 95}
# Candidate non-crop low-vegetation classes
WORLDCOVER_BARREN_CANDIDATES = {60, 20, 30, 100}

# Thresholds for persistent barren / sparse vegetation
NDVI_MAX_THRESHOLD = 0.25
NDVI_MEAN_THRESHOLD = 0.22
BSI_MEAN_THRESHOLD = 0.02
MIN_PARCEL_HECTARES = 0.25
MAX_CANDIDATE_PARCELS = 6
LIVE_CACHE_TTL_SECONDS = 24 * 3600  # 24 hours


def _search_bbox_wgs84(center_lat: float, center_lon: float, radius_km: float) -> Tuple[float, float, float, float]:
    """Return (min_lon, min_lat, max_lon, max_lat) for a search radius in km."""
    r = max(0.3, min(radius_km, 5.0))
    d_lat = r / 111.32
    d_lon = r / max(111.32 * math.cos(math.radians(center_lat)), 1e-6)
    return (center_lon - d_lon, center_lat - d_lat, center_lon + d_lon, center_lat + d_lat)


def _fetch_worldcover_tile_href(bbox: Tuple[float, float, float, float], timeout: int = 12) -> Optional[Tuple[str, str]]:
    """Query Microsoft Planetary Computer STAC for the ESA WorldCover 10m v200 tile."""
    payload = {
        "collections": [WORLDCOVER_COLLECTION],
        "bbox": list(bbox),
        "limit": 4,
    }
    resp = requests.post(f"{MPC_STAC_URL}/search", json=payload, timeout=timeout)
    resp.raise_for_status()
    features = resp.json().get("features", [])
    if not features:
        return None
    # Prefer 2021 v200 over 2020 v100
    features.sort(key=lambda f: f.get("id", ""), reverse=True)
    feat = features[0]
    href = (feat.get("assets") or {}).get("map", {}).get("href")
    if not href:
        return None
    return feat.get("id", "esa-worldcover"), href


def _search_multidate_s2_scenes(
    bbox: Tuple[float, float, float, float],
    lookback_days: int = 240,
    max_scenes: int = 3,
    timeout: int = 15,
) -> List[Dict[str, Any]]:
    """
    Query Element84 Earth Search STAC for up to `max_scenes` clear Sentinel-2 L2A scenes
    spread across time (separated by >= 30 days where possible) to evaluate temporal persistence.
    """
    end_d = date.today()
    start_d = end_d - timedelta(days=lookback_days)
    payload = {
        "collections": [S2_COLLECTION],
        "bbox": list(bbox),
        "datetime": f"{start_d.isoformat()}T00:00:00Z/{end_d.isoformat()}T23:59:59Z",
        "query": {"eo:cloud_cover": {"lt": 25}},
        "limit": 30,
        "sortby": [{"field": "properties.datetime", "direction": "desc"}],
    }
    resp = requests.post(f"{S2_STAC_URL}/search", json=payload, timeout=timeout)
    resp.raise_for_status()
    features = resp.json().get("features", [])

    selected: List[Dict[str, Any]] = []
    selected_dates: List[date] = []
    for f in features:
        assets = f.get("assets") or {}
        if not all(k in assets for k in ("red", "nir", "blue", "swir16", "scl")):
            continue
        dt_str = (f.get("properties") or {}).get("datetime", "")[:10]
        if not dt_str:
            continue
        try:
            d = date.fromisoformat(dt_str)
        except Exception:
            continue
        # Ensure temporal spacing (>= 25 days apart) to distinguish harvested cropland from persistent barren
        if any(abs((d - prev).days) < 25 for prev in selected_dates):
            continue
        selected.append(f)
        selected_dates.append(d)
        if len(selected) >= max_scenes:
            break

    # If strict 25-day spacing yielded fewer than 2 scenes, allow closest clear scene as fallback
    if not selected and features:
        for f in features:
            assets = f.get("assets") or {}
            if all(k in assets for k in ("red", "nir", "blue", "swir16", "scl")):
                selected.append(f)
                break
    return selected


def _read_s2_scene_indices_on_grid(
    scene: Dict[str, Any],
    target_bounds_proj: Tuple[float, float, float, float],
    target_crs: Any,
    out_shape: Tuple[int, int],
    target_transform: Any,
) -> Optional[Tuple[np.ndarray, np.ndarray, np.ndarray]]:
    """
    Read Sentinel-2 red, nir, blue, swir16, and scl onto a uniform target grid (20m).
    Returns (ndvi, bsi, valid_mask).
    BSI = ((SWIR1 + Red) - (NIR + Blue)) / ((SWIR1 + Red) + (NIR + Blue))
    """
    import rasterio
    from rasterio.enums import Resampling
    from rasterio.warp import reproject

    assets = scene["assets"]
    band_arrays: Dict[str, np.ndarray] = {}

    for bname in ("red", "nir", "blue", "swir16", "scl"):
        href = assets[bname]["href"]
        resamp = Resampling.nearest if bname == "scl" else Resampling.bilinear
        with rasterio.open(href) as src:
            dst = np.zeros(out_shape, dtype=np.float32 if bname != "scl" else np.uint8)
            reproject(
                source=rasterio.band(src, 1),
                destination=dst,
                src_transform=src.transform,
                src_crs=src.crs,
                dst_transform=target_transform,
                dst_crs=target_crs,
                resampling=resamp,
            )
            if bname == "scl":
                band_arrays[bname] = dst
            else:
                band_arrays[bname] = to_reflectance(dst, scale=0.0001, offset=0.0, nodata=0)

    scl = band_arrays["scl"]
    # Exclude clouds, shadows, snow, water (SCL 6 = water)
    valid = ~np.isin(scl, list(SCL_INVALID_CLASSES) + [6])
    red = band_arrays["red"]
    nir = band_arrays["nir"]
    blue = band_arrays["blue"]
    swir1 = band_arrays["swir16"]

    valid = valid & np.isfinite(red) & np.isfinite(nir) & np.isfinite(blue) & np.isfinite(swir1)

    with np.errstate(divide="ignore", invalid="ignore"):
        ndvi = np.clip((nir - red) / (nir + red), -1.0, 1.0)
        bsi_num = (swir1 + red) - (nir + blue)
        bsi_den = (swir1 + red) + (nir + blue)
        bsi = np.clip(bsi_num / bsi_den, -1.0, 1.0)

    valid = valid & np.isfinite(ndvi) & np.isfinite(bsi)
    return ndvi, bsi, valid


def _detect_barren_simulation(center_lat: float, center_lon: float) -> List[Dict[str, Any]]:
    """Explicitly labeled synthetic demonstration parcels (SIMULATION mode ONLY)."""
    prov = DataProvenance(
        source="simulation/synthetic-barren-parcels",
        mode=DataMode.SIMULATION.value,
        classification=DataClassification.SIMULATED.value,
        acquisition_timestamp=date.today().isoformat(),
        quality_status=QualityStatus.MODERATE.value,
        processing_methodology="Explicit synthetic demonstration offset polygons (not real satellite data)",
        cache_status="not_applicable",
        notes=["SIMULATION MODE: Synthetic demonstration polygons generated around target coordinates."],
    ).to_dict()

    parcels_meta = [
        {
            "parcel_id": "SIM-BARREN-01",
            "name": "East Scrubland Parcel (Simulated)",
            "d_lat": -0.0035, "d_lon": 0.0062, "width": 0.0035, "height": 0.0028,
            "current_vegetation": "Low / Scrubland (Simulated)",
            "ndvi_mean": 0.18, "bsi_mean": 0.14, "worldcover_class": 60,
            "soil_type": "Unverified (Simulation)",
            "estimated_potential": "Preliminary Screening Only (Simulated)",
            "candidate_crops": ["Pulses (Chickpea, Green Gram)", "Pearl Millet (Bajra)", "Fodder Grass"],
            "water_feasibility": "Ground water & soil survey required (Simulation).",
            "feasibility_score": 74,
        },
        {
            "parcel_id": "SIM-BARREN-02",
            "name": "South Ridge Fallow Land (Simulated)",
            "d_lat": -0.0080, "d_lon": -0.0025, "width": 0.0042, "height": 0.0032,
            "current_vegetation": "Sparse Grass & Bare Soil (Simulated)",
            "ndvi_mean": 0.14, "bsi_mean": 0.19, "worldcover_class": 60,
            "soil_type": "Unverified (Simulation)",
            "estimated_potential": "Preliminary Screening Only (Simulated)",
            "candidate_crops": ["Finger Millet (Ragi)", "Sorghum (Jowar)", "Oilseeds (Sesame, Mustard)"],
            "water_feasibility": "Ground water & soil survey required (Simulation).",
            "feasibility_score": 82,
        },
        {
            "parcel_id": "SIM-BARREN-03",
            "name": "North-East Unutilized Block (Simulated)",
            "d_lat": 0.0055, "d_lon": 0.0075, "width": 0.0030, "height": 0.0022,
            "current_vegetation": "Seasonal Shrub / Barren Soil (Simulated)",
            "ndvi_mean": 0.16, "bsi_mean": 0.12, "worldcover_class": 20,
            "soil_type": "Unverified (Simulation)",
            "estimated_potential": "Preliminary Screening Only (Simulated)",
            "candidate_crops": ["Pigeon Pea (Arhar/Tur)", "Castor", "Agroforestry"],
            "water_feasibility": "Ground water & soil survey required (Simulation).",
            "feasibility_score": 68,
        },
    ]

    parcels: List[Dict[str, Any]] = []
    for p in parcels_meta:
        p_lat = center_lat + p["d_lat"]
        p_lon = center_lon + p["d_lon"]
        w, h = p["width"], p["height"]
        poly = [
            [round(p_lon - w / 2, 6), round(p_lat - h / 2, 6)],
            [round(p_lon + w / 2, 6), round(p_lat - h / 2, 6)],
            [round(p_lon + w / 2 + 0.0004, 6), round(p_lat + h / 2, 6)],
            [round(p_lon - w / 2 - 0.0002, 6), round(p_lat + h / 2 + 0.0003, 6)],
            [round(p_lon - w / 2, 6), round(p_lat - h / 2, 6)],
        ]
        area_info = calculate_geodesic_area([poly])
        parcels.append({
            "parcel_id": p["parcel_id"],
            "name": p["name"],
            "area_hectares": area_info["hectares"],
            "area_acres": area_info["acres"],
            "current_vegetation": p["current_vegetation"],
            "ndvi_mean": p["ndvi_mean"],
            "ndvi_max": p["ndvi_mean"],
            "bsi_mean": p["bsi_mean"],
            "worldcover_class": p["worldcover_class"],
            "worldcover_label": WORLDCOVER_LABELS.get(p["worldcover_class"], "Unknown"),
            "persistence_status": "simulated",
            "soil_type": p["soil_type"],
            "estimated_potential": p["estimated_potential"],
            "feasibility_score": p["feasibility_score"],
            "candidate_crops": p["candidate_crops"],
            "water_feasibility": p["water_feasibility"],
            "disclaimer": "SIMULATION DATA ONLY. Not derived from real satellite imagery.",
            "polygon": poly,
            "center": [round(p_lat, 6), round(p_lon, 6)],
            "is_simulated": True,
            "provenance": prov,
        })
    return parcels


def _candidate_crops_from_evidence(wc_class: int, bsi_mean: float) -> List[str]:
    """Conservative, screening-level dryland crop/rehabilitation options based on land-cover class."""
    if wc_class == 60 or bsi_mean >= 0.15:
        return [
            "Requires soil test first — potential dryland options: Pearl Millet (Bajra), Cluster Bean (Guar)",
            "Agroforestry / Silvopasture (Moringa, Subabul, Prosopis cineraria)",
        ]
    return [
        "Requires soil test first — potential drought-tolerant options: Pulses (Chickpea, Pigeon Pea), Sorghum (Jowar)",
        "Fodder Grasses (Napier / Stylo) or Oilseeds (Mustard, Sesame)",
    ]


def _direction_label(center_lat: float, center_lon: float, p_lat: float, p_lon: float) -> str:
    """Compute actual compass direction of detected parcel relative to center."""
    d_lat = p_lat - center_lat
    d_lon = p_lon - center_lon
    ns = "North" if d_lat > 0.001 else ("South" if d_lat < -0.001 else "")
    ew = "East" if d_lon > 0.001 else ("West" if d_lon < -0.001 else "")
    if ns and ew:
        return f"{ns}-{ew}"
    return ns or ew or "Adjacent"


def detect_nearby_barren_land(
    center_lat: float,
    center_lon: float,
    radius_km: float = 2.0,
    mode: Optional[str] = None,
    cache: Optional[LocalJsonCache] = None,
) -> List[Dict[str, Any]]:
    """
    Identify candidate persistently barren / sparse-vegetation land parcels around
    (center_lat, center_lon) using real ESA WorldCover 10m + multi-date Sentinel-2 L2A.

    In LIVE mode: queries STAC + windowed COGs and caches locally. Never returns fake offsets on error.
    In REPLAY mode: returns cached real detections only (or [] if uncached).
    In SIMULATION mode: returns explicitly labeled synthetic demonstration parcels.
    """
    active_mode = resolve_data_mode(mode)
    if active_mode == DataMode.SIMULATION:
        return _detect_barren_simulation(center_lat, center_lon)

    disk_cache = cache or LocalJsonCache("barren_land")
    cache_key = disk_cache.make_key({
        "lat": round(center_lat, 3),
        "lon": round(center_lon, 3),
        "radius_km": round(radius_km, 2),
    })

    if active_mode == DataMode.REPLAY:
        cached = disk_cache.get(cache_key)
        if not cached:
            return []
        parcels = cached.get("parcels", [])
        for p in parcels:
            if isinstance(p.get("provenance"), dict):
                p["provenance"]["cache_status"] = "hit"
                p["provenance"]["mode"] = DataMode.REPLAY.value
        return parcels

    cached = disk_cache.get(cache_key, max_age_seconds=LIVE_CACHE_TTL_SECONDS)
    if cached is not None:
        parcels = cached.get("parcels", [])
        for p in parcels:
            if isinstance(p.get("provenance"), dict):
                p["provenance"]["cache_status"] = "hit"
                p["provenance"]["mode"] = DataMode.LIVE.value
        return parcels

    try:
        import rasterio
        from rasterio.enums import Resampling
        from rasterio.features import shapes
        from rasterio.transform import from_bounds as transform_from_bounds
        from rasterio.warp import reproject, transform_bounds

        bbox = _search_bbox_wgs84(center_lat, center_lon, radius_km)
        wc_tile = _fetch_worldcover_tile_href(bbox)
        s2_scenes = _search_multidate_s2_scenes(bbox, lookback_days=240, max_scenes=3)

        if not wc_tile or not s2_scenes:
            logger.info("Barren land detection unavailable: wc_tile=%s, s2_scenes=%d", bool(wc_tile), len(s2_scenes))
            return []

        wc_id, wc_href = wc_tile
        wc_signed = sign_mpc_href(wc_href, WORLDCOVER_COLLECTION)

        # Define a lightweight 20m analysis grid in the Sentinel-2 scene's native UTM CRS
        ref_scene = s2_scenes[0]
        with rasterio.open(ref_scene["assets"]["red"]["href"]) as ref_src:
            utm_crs = ref_src.crs

        utm_bounds = transform_bounds("EPSG:4326", utm_crs, *bbox)
        res_m = 20.0
        width = max(16, min(300, int(round((utm_bounds[2] - utm_bounds[0]) / res_m))))
        height = max(16, min(300, int(round((utm_bounds[3] - utm_bounds[1]) / res_m))))
        grid_transform = transform_from_bounds(*utm_bounds, width, height)
        out_shape = (height, width)

        # 1. Read ESA WorldCover onto the 20m UTM grid
        wc_grid = np.zeros(out_shape, dtype=np.uint8)
        with rasterio.open(wc_signed) as wc_src:
            reproject(
                source=rasterio.band(wc_src, 1),
                destination=wc_grid,
                src_transform=wc_src.transform,
                src_crs=wc_src.crs,
                dst_transform=grid_transform,
                dst_crs=utm_crs,
                resampling=Resampling.nearest,
            )

        # 2. Read multi-date Sentinel-2 NDVI and BSI
        ndvi_stack: List[np.ndarray] = []
        bsi_stack: List[np.ndarray] = []
        valid_counts = np.zeros(out_shape, dtype=np.int32)
        scene_ids: List[str] = []
        scene_dates: List[str] = []

        for sc in s2_scenes:
            res = _read_s2_scene_indices_on_grid(sc, utm_bounds, utm_crs, out_shape, grid_transform)
            if res is None:
                continue
            ndvi_i, bsi_i, val_i = res
            ndvi_masked = np.where(val_i, ndvi_i, np.nan)
            bsi_masked = np.where(val_i, bsi_i, np.nan)
            ndvi_stack.append(ndvi_masked)
            bsi_stack.append(bsi_masked)
            valid_counts += val_i.astype(np.int32)
            scene_ids.append(sc.get("id", "s2"))
            scene_dates.append((sc.get("properties") or {}).get("datetime", "")[:10])

        if not ndvi_stack:
            return []

        ndvi_arr = np.stack(ndvi_stack, axis=0)
        bsi_arr = np.stack(bsi_stack, axis=0)
        with np.errstate(all="ignore"):
            ndvi_mean_grid = np.nanmean(ndvi_arr, axis=0)
            ndvi_max_grid = np.nanmax(ndvi_arr, axis=0)
            bsi_mean_grid = np.nanmean(bsi_arr, axis=0)

        # 3. Masking & persistence classification:
        # Exclude water, built-up, forest, wetland, snow, and active/harvested cropland (class 40)
        not_excluded = ~np.isin(wc_grid, list(WORLDCOVER_EXCLUDED))
        is_non_crop_barren_class = np.isin(wc_grid, list(WORLDCOVER_BARREN_CANDIDATES))
        has_valid_s2 = valid_counts >= 1

        # Clip strictly to requested circular search radius in UTM meters
        to_utm = Transformer.from_crs("EPSG:4326", utm_crs, always_xy=True)
        cx_utm, cy_utm = to_utm.transform(center_lon, center_lat)
        rows, cols = np.indices(out_shape)
        xs_utm = grid_transform.c + (cols + 0.5) * grid_transform.a
        ys_utm = grid_transform.f + (rows + 0.5) * grid_transform.e
        within_radius = ((xs_utm - cx_utm) ** 2 + (ys_utm - cy_utm) ** 2) <= ((max(0.3, min(radius_km, 5.0)) * 1000.0) ** 2)

        # Candidate mask: within radius + non-crop low-vegetation land cover + persistently low NDVI + positive BSI
        candidate_mask = (
            within_radius
            & not_excluded
            & is_non_crop_barren_class
            & has_valid_s2
            & (ndvi_max_grid < NDVI_MAX_THRESHOLD)
            & (ndvi_mean_grid < NDVI_MEAN_THRESHOLD)
            & (bsi_mean_grid > BSI_MEAN_THRESHOLD)
        )

        # Morphological opening + closing to remove isolated 1-pixel noise
        candidate_mask = ndimage.binary_opening(candidate_mask, structure=np.ones((2, 2)))
        candidate_mask = ndimage.binary_closing(candidate_mask, structure=np.ones((2, 2)))

        # 4. Polygonize connected components and compute exact WGS84 geodesic areas
        to_wgs84 = Transformer.from_crs(utm_crs, "EPSG:4326", always_xy=True)
        persistence_confirmed = len(scene_dates) >= 2
        persistence_status = (
            "persistently_barren_or_sparse"
            if persistence_confirmed
            else "single_date_low_vegetation_unconfirmed"
        )

        raw_parcels: List[Dict[str, Any]] = []
        idx = 0
        for geom_utm, val in shapes(candidate_mask.astype(np.uint8), mask=candidate_mask, transform=grid_transform):
            if val != 1:
                continue
            poly_utm = shape(geom_utm)
            if poly_utm.is_empty:
                continue
            poly_wgs = shapely_transform(to_wgs84.transform, poly_utm).simplify(0.00012, preserve_topology=True)
            if poly_wgs.is_empty or poly_wgs.geom_type != "Polygon":
                continue

            ring = [[round(float(x), 6), round(float(y), 6)] for x, y in poly_wgs.exterior.coords]
            if len(ring) < 4:
                continue

            area_info = calculate_geodesic_area([ring])
            if area_info["hectares"] < MIN_PARCEL_HECTARES:
                continue

            # Extract pixel stats inside this connected component
            from rasterio.features import geometry_mask
            comp_mask = ~geometry_mask([geom_utm], out_shape=out_shape, transform=grid_transform, all_touched=True)
            comp_valid = comp_mask & candidate_mask
            if not np.any(comp_valid):
                continue

            p_ndvi_mean = round(float(np.nanmean(ndvi_mean_grid[comp_valid])), 3)
            p_ndvi_max = round(float(np.nanmax(ndvi_max_grid[comp_valid])), 3)
            p_bsi_mean = round(float(np.nanmean(bsi_mean_grid[comp_valid])), 3)
            wc_vals = wc_grid[comp_valid]
            dominant_wc = int(np.bincount(wc_vals).argmax())
            wc_label = WORLDCOVER_LABELS.get(dominant_wc, "Sparse / Unclassified")
            px_count = int(comp_valid.sum())

            centroid = poly_wgs.centroid
            c_lat, c_lon = round(float(centroid.y), 6), round(float(centroid.x), 6)
            direction = _direction_label(center_lat, center_lon, c_lat, c_lon)

            # Transparent screening indicator (0-100) based ONLY on remote-sensing evidence (not ground soil/water)
            # Higher when multi-date confirmed, clearly bare/sparse (class 60), larger contiguous parcel
            evidence_score = int(round(
                min(100, max(20,
                    (40 if dominant_wc == 60 else 28)
                    + (25 if persistence_confirmed else 10)
                    + min(20, area_info["hectares"] * 4.0)
                    + min(15, max(0.0, p_bsi_mean * 50.0))
                ))
            ))

            idx += 1
            prov = DataProvenance(
                source=f"esa-worldcover-2021-v200 + element84-earth-search/sentinel-2-l2a",
                mode=DataMode.LIVE.value,
                classification=DataClassification.OBSERVED.value,
                acquisition_timestamp=scene_dates[0] if scene_dates else date.today().isoformat(),
                quality_status=QualityStatus.HIGH.value if persistence_confirmed else QualityStatus.MODERATE.value,
                processing_methodology=(
                    f"ESA WorldCover ({wc_id}) exclusion mask (built-up/water/forest/cropland excluded) + "
                    f"multi-date Sentinel-2 L2A ({len(scene_dates)} scenes: {', '.join(scene_dates)}) "
                    f"NDVI<{NDVI_MAX_THRESHOLD} & BSI>{BSI_MEAN_THRESHOLD} -> connected-component polygonization"
                ),
                cache_status="miss",
                valid_pixel_count=px_count,
                scene_id=scene_ids[0] if scene_ids else None,
                notes=[
                    "Cropland (ESA WorldCover class 40) excluded to avoid misclassifying harvested or temporarily fallow farmland.",
                    "Screening indicator reflects remote-sensing barren persistence only, NOT verified agricultural suitability.",
                ],
            ).to_dict()

            raw_parcels.append({
                "parcel_id": f"WC-S2-BARREN-{idx:02d}",
                "name": f"{direction} {wc_label} Candidate",
                "area_hectares": area_info["hectares"],
                "area_acres": area_info["acres"],
                "current_vegetation": f"{wc_label} (NDVI mean {p_ndvi_mean:.2f}, max {p_ndvi_max:.2f})",
                "ndvi_mean": p_ndvi_mean,
                "ndvi_max": p_ndvi_max,
                "bsi_mean": p_bsi_mean,
                "worldcover_class": dominant_wc,
                "worldcover_label": wc_label,
                "scenes_evaluated": len(scene_dates),
                "scene_dates": scene_dates,
                "persistence_status": persistence_status,
                "soil_type": "Not measured remotely (ground soil test required)",
                "estimated_potential": (
                    "Candidate unutilized land (remote-sensing screening only; agricultural suitability unverified)"
                ),
                "feasibility_score": evidence_score,
                "candidate_crops": _candidate_crops_from_evidence(dominant_wc, p_bsi_mean),
                "water_feasibility": "Not verified from optical imagery; requires local groundwater/irrigation survey.",
                "disclaimer": (
                    "Remote-sensing barren-land screening only (ESA WorldCover 10m + multi-date Sentinel-2 NDVI/BSI). "
                    "Distinguishes persistently bare/sparse land from active cropland, but does NOT verify soil fertility, "
                    "water availability, or land tenure. Ground verification is mandatory."
                ),
                "polygon": ring,
                "center": [c_lat, c_lon],
                "is_simulated": False,
                "provenance": prov,
            })

        # Sort largest contiguous parcels first and cap count
        raw_parcels.sort(key=lambda p: p["area_hectares"], reverse=True)
        final_parcels = raw_parcels[:MAX_CANDIDATE_PARCELS]
        disk_cache.set(cache_key, {"parcels": final_parcels, "scenes": scene_dates, "worldcover_tile": wc_id})
        return final_parcels

    except Exception as exc:
        logger.warning("Real barren land detection failed (%s). Returning empty list (no synthetic fallback).", exc)
        return []
