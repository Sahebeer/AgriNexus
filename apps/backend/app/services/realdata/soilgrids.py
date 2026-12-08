"""ISRIC SoilGrids 2.0 soil property ESTIMATES at a field centroid (no API key).

Uses the SoilGrids WCS (maps.isric.org) with a 7x7-pixel window per property/depth.
In testing (2026-10-19) the REST API returned all-null values even for valid
pixels, and reading the VRTs over /vsicurl took minutes.
SoilGrids masks built-up areas and water, so when the centroid pixel is masked we
take the median of valid pixels within NEIGHBOURHOOD_RADIUS_PX (~750 m) and say so.

These are modelled ~250 m estimates. They NEVER overwrite farmer-entered or lab
N/P/K/pH; they are returned alongside them for context.

Unit conversions (``SOILGRIDS_CONVERSIONS``) and ``classify_texture_usda`` are
adapted from OpenFarm ``services/api/app/tasks/soil.py``.
Copyright (c) 2026, OpenFarm Contributors. BSD-3-Clause, see LICENSE-OpenFarm.txt.
Changes: fixed WCS subsetting (OpenFarm passes the Y subset as an ignored
``SUBSETY`` param), neighbourhood fallback for masked pixels, top-3 depths only.
"""

from __future__ import annotations

import json
import logging
import math
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from app.services.realdata.provenance import DataClassification, DataMode, resolve_data_mode

logger = logging.getLogger(__name__)

SOILGRIDS_DISK_CACHE_DIR = Path(__file__).resolve().parents[3] / "data_cache" / "soilgrids"
MAX_NEAREST_CACHE_KM = 5.0

WCS_URL = "https://maps.isric.org/mapserv"
SOURCE_LABEL = "ISRIC SoilGrids 2.0 (maps.isric.org WCS)"
RESOLUTION_LABEL = "estimated, ~250 m resolution"
DEPTHS = [("0-5cm", 0, 5), ("5-15cm", 5, 15), ("15-30cm", 15, 30)]
NEIGHBOURHOOD_RADIUS_PX = 3          # 7x7 window of 250 m pixels
NODATA = -32768
WCS_NODATA = 0          # masked pixels come back as 0 in WCS GeoTIFFs (no nodata tag)
MAX_WORKERS = 6
HTTP_TIMEOUT_S = 30

# stored_value * factor = conventional unit (ISRIC FAQ; same table as OpenFarm)
SOILGRIDS_CONVERSIONS: Dict[str, Tuple[str, float, str]] = {
    "phh2o": ("ph_h2o", 0.1, "pH"),
    "soc": ("soc_g_kg", 0.1, "g/kg"),
    "clay": ("clay_pct", 0.1, "%"),
    "sand": ("sand_pct", 0.1, "%"),
    "silt": ("silt_pct", 0.1, "%"),
    "bdod": ("bulk_density_kg_dm3", 0.01, "kg/dm3"),
    "nitrogen": ("total_nitrogen_g_kg", 0.01, "g/kg"),
    "cec": ("cec_cmol_kg", 0.1, "cmol(c)/kg"),
}


# ── Pure helpers (unit-tested) ───────────────────────────────────────

def classify_texture_usda(sand: Optional[float], silt: Optional[float], clay: Optional[float]) -> Optional[str]:
    """USDA texture triangle (OpenFarm tasks/soil.py::_classify_texture)."""
    if sand is None or silt is None or clay is None:
        return None
    total = sand + silt + clay
    if total <= 0:
        return None
    sand, silt, clay = sand * 100 / total, silt * 100 / total, clay * 100 / total
    if clay >= 40:
        if silt >= 40:
            return "silty clay"
        if sand >= 45:
            return "sandy clay"
        return "clay"
    if clay >= 27:
        if 20 <= sand < 45:
            return "clay loam"
        if sand < 20:
            return "silty clay loam"
        return "sandy clay loam"
    if clay >= 7:
        if 28 <= silt < 50 and sand <= 52:
            return "loam"
        if silt >= 50:
            return "silt loam" if clay >= 12 else "silt"
        if 43 <= sand <= 52:
            return "loam" if silt >= 28 else "sandy loam"
        if sand > 52:
            return "sandy loam"
        return "loam"
    if silt >= 80:
        return "silt"
    if silt >= 50:
        return "silt loam"
    if sand >= 85:
        return "sand" if sand >= 90 else "loamy sand"
    return "sandy loam"


def to_app_texture(usda: Optional[str]) -> Optional[str]:
    """Map USDA class to the coarse labels used by SoilReport.soil_texture."""
    if not usda:
        return None
    if "clay" in usda and "loam" not in usda:
        return "Clayey"
    if usda in ("sand", "loamy sand", "sandy loam"):
        return "Sandy"
    if usda in ("silt", "silt loam"):
        return "Silt"
    return "Loamy"


def sample_window(window: np.ndarray, nodata: float = NODATA) -> Tuple[Optional[float], str, int]:
    """Centre pixel if valid, else median of valid neighbours. Returns (value, method, n)."""
    c = window.shape[0] // 2, window.shape[1] // 2
    centre = window[c]
    if centre != nodata:
        return float(centre), "centroid pixel", 1
    valid = window[window != nodata]
    if valid.size == 0:
        return None, "no valid pixels (built-up/water mask)", 0
    return float(np.median(valid)), "median of valid pixels within ~750 m", int(valid.size)


def depth_weighted(layers: List[Dict[str, Any]], key: str) -> Optional[float]:
    num = den = 0.0
    for (label, top, bottom), layer in zip(DEPTHS, layers):
        v = layer.get(key)
        if v is not None:
            num += v * (bottom - top)
            den += bottom - top
    return round(num / den, 2) if den else None


# ── Network ─────────────────────────────────────────────────────────

def _read_one(prop: str, depth: str, lat: float, lon: float) -> Tuple[str, str, Optional[float], str, int]:
    import io
    import rasterio
    import requests
    from pyproj import Transformer

    x, y = Transformer.from_crs("EPSG:4326", "ESRI:54052", always_xy=True).transform(lon, lat)
    half = (NEIGHBOURHOOD_RADIUS_PX + 0.5) * 250.0
    crs = "http://www.opengis.net/def/crs/EPSG/0/152160"   # Interrupted Goode Homolosine
    params = [
        ("map", f"/map/{prop}.map"), ("SERVICE", "WCS"), ("VERSION", "2.0.1"),
        ("REQUEST", "GetCoverage"), ("COVERAGEID", f"{prop}_{depth}_mean"), ("FORMAT", "image/tiff"),
        # Two SUBSET params (a dict would collapse them; OpenFarm's "SUBSETY" key is ignored by WCS).
        ("SUBSET", f"X({x - half},{x + half})"), ("SUBSET", f"Y({y - half},{y + half})"),
        ("SUBSETTINGCRS", crs), ("OUTPUTCRS", crs),
    ]
    last_err = None
    for _attempt in range(3):
        try:
            resp = requests.get(WCS_URL, params=params, timeout=HTTP_TIMEOUT_S)
            if resp.status_code == 200 and "tiff" in resp.headers.get("content-type", ""):
                with rasterio.open(io.BytesIO(resp.content)) as ds:
                    win = ds.read(1)
                    nodata = ds.nodata if ds.nodata is not None else WCS_NODATA
                value, method, n = sample_window(win, nodata)
                return prop, depth, value, method, n
            last_err = f"HTTP {resp.status_code} {resp.headers.get('content-type')}"
        except Exception as exc:
            last_err = str(exc)
    raise RuntimeError(f"SoilGrids WCS {prop} {depth}: {last_err}")


def fetch_soil_estimate(lat: float, lon: float) -> Dict[str, Any]:
    jobs = [(p, d) for p in SOILGRIDS_CONVERSIONS for d, _, _ in DEPTHS]
    errors: List[str] = []

    def safe(job):
        try:
            return _read_one(job[0], job[1], lat, lon)
        except Exception as exc:  # one failed property must not sink the estimate
            errors.append(str(exc))
            return job[0], job[1], None, "request failed", 0

    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
        results = list(pool.map(safe, jobs))

    layers: Dict[str, Dict[str, Any]] = {d: {"depth": d} for d, _, _ in DEPTHS}
    methods = set()
    min_pixels = None
    for prop, depth, raw, method, n in results:
        name, factor, _unit = SOILGRIDS_CONVERSIONS[prop]
        layers[depth][name] = round(raw * factor, 3) if raw is not None else None
        methods.add(method)
        min_pixels = n if min_pixels is None else min(min_pixels, n)
    layer_list = [layers[d] for d, _, _ in DEPTHS]

    if all(v is None for l in layer_list for k, v in l.items() if k != "depth"):
        reason = ("SoilGrids requests failed: " + "; ".join(errors[:2])) if errors else \
            "SoilGrids has no valid pixels here (built-up or water mask)."
        return {"status": "unavailable", "source": SOURCE_LABEL, "lat": lat, "lon": lon, "reason": reason}

    top = {name: depth_weighted(layer_list, name) for name, _f, _u in SOILGRIDS_CONVERSIONS.values()}
    usda = classify_texture_usda(top.get("sand_pct"), top.get("silt_pct"), top.get("clay_pct"))
    return {
        "status": "estimated",
        "label": RESOLUTION_LABEL,
        "source": SOURCE_LABEL,
        "lat": lat, "lon": lon,
        "layers": layer_list,
        "topsoil_0_30cm": top,
        "units": {v[0]: v[2] for v in SOILGRIDS_CONVERSIONS.values()},
        "texture_class_usda": usda,
        "suggested_app_texture": to_app_texture(usda),
        "sampling": {"methods": sorted(methods), "min_valid_pixels": min_pixels},
        "errors": errors,
        "notes": [
            "Modelled estimate from global soil maps; not a soil test.",
            "total_nitrogen is total soil N (g/kg), not plant-available N (kg/ha).",
            "Farmer-entered or lab N/P/K/pH always take precedence and are never overwritten.",
        ],
        "fetched_at": datetime.now(timezone.utc).isoformat(),
    }


def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def load_cached_soil_estimate_from_disk(
    lat: float,
    lon: float,
    max_distance_km: float = MAX_NEAREST_CACHE_KM,
    cache_dir: Optional[Path] = None,
) -> Optional[Dict[str, Any]]:
    """Lookup a cached real historical ISRIC SoilGrids 2.0 WCS snapshot on disk within max_distance_km."""
    base = cache_dir or SOILGRIDS_DISK_CACHE_DIR
    if not base.exists():
        return None
    best: Optional[Tuple[float, Dict[str, Any]]] = None
    for fpath in sorted(base.glob("*.json")):
        try:
            payload = json.loads(fpath.read_text(encoding="utf-8"))
            if payload.get("status") != "estimated":
                continue
            plat, plon = float(payload["lat"]), float(payload["lon"])
            dist = _haversine_km(lat, lon, plat, plon)
            if dist <= max_distance_km and (best is None or dist < best[0]):
                best = (dist, payload)
        except Exception:
            continue
    if best is None:
        return None
    dist_km, payload = best
    copy_payload = dict(payload)
    copy_payload["cache"] = "disk_hit"
    copy_payload["cache_distance_km"] = round(dist_km, 3)
    return copy_payload


def check_rf_feature_compatibility(soil_estimate: Dict[str, Any]) -> Dict[str, Any]:
    """
    Verify measurement units, depth intervals, and feature compatibility between an
    ISRIC SoilGrids 2.0 modeled estimate and the Crop Recommendation RandomForest model.

    The Soil RandomForest requires 7 features:
      N (plant-available mg/kg), P (mg/kg), K (mg/kg), ph, temperature (°C), humidity (%), rainfall (mm).
    ISRIC SoilGrids 2.0 provides modeled 0–30 cm pH (H2O), SOC (g/kg), texture (%), bulk density,
    CEC, and TOTAL soil nitrogen (g/kg) — NOT plant-available N, P, or K in mg/kg.
    """
    top = soil_estimate.get("topsoil_0_30cm") or {}
    units = soil_estimate.get("units") or {}
    issues: List[str] = []
    compatible_features: Dict[str, Any] = {}

    if top.get("ph_h2o") is not None:
        compatible_features["ph"] = {
            "value": top["ph_h2o"],
            "unit": units.get("ph_h2o", "pH"),
            "depth": "0-30cm",
            "classification": "estimated",
        }
    else:
        issues.append("pH (ph_h2o) unavailable from SoilGrids.")

    issues.append(
        "SoilGrids reports total_nitrogen (g/kg), NOT plant-available N (mg/kg); do NOT substitute into RandomForest N."
    )
    issues.append(
        "SoilGrids does NOT provide plant-available Phosphorus (P) or Potassium (K); lab soil test is mandatory for RF inference."
    )

    return {
        "rf_ready": False,
        "compatible_features": compatible_features,
        "missing_required_features": ["N (available mg/kg)", "P (available mg/kg)", "K (available mg/kg)", "temperature", "humidity", "rainfall"],
        "depth_interval": "0-30cm (depth-weighted from 0-5, 5-15, 15-30cm)",
        "is_lab_measurement": False,
        "classification": DataClassification.ESTIMATED.value if soil_estimate.get("status") == "estimated" else DataClassification.UNAVAILABLE.value,
        "compatibility_issues": issues,
    }


def _simulated_soil_baseline(lat: float, lon: float) -> Dict[str, Any]:
    """Explicitly labeled coordinate-seeded synthetic soil profile ONLY for SIMULATION mode."""
    seed_factor = abs(int(lat * 100 + lon * 100))
    return {
        "status": "simulated",
        "classification": DataClassification.SIMULATED.value,
        "is_simulated": True,
        "source": "agrinexus_synthetic_simulation",
        "lat": round(lat, 3),
        "lon": round(lon, 3),
        "topsoil_0_30cm": {
            "ph_h2o": round(6.4 + (seed_factor % 11 - 5) / 10.0, 1),
            "soc_g_kg": round(6.0 + (seed_factor % 5 - 2), 2),
            "clay_pct": 25.0,
            "silt_pct": 40.0,
            "sand_pct": 35.0,
            "total_nitrogen_g_kg": None,
        },
        "texture_class_usda": "loam",
        "suggested_app_texture": "Loamy",
        "notes": ["SYNTHETIC SIMULATION MODE ONLY: Do not use for real agronomy or RandomForest inference."],
        "fetched_at": datetime.now(timezone.utc).isoformat(),
    }


def get_soil_estimate(lat: float, lon: float, db=None, mode: Optional[str] = None) -> Dict[str, Any]:
    """
    Retrieve ISRIC SoilGrids 2.0 estimate honoring explicit DataMode:
      - simulation: returns explicitly labeled synthetic profile.
      - replay: reads strictly from DB or disk cache of real historical SoilGrids WCS snapshots.
      - live (default): checks DB cache -> disk cache -> live ISRIC SoilGrids 2.0 WCS;
                        returns explicit 'unavailable' if unreachable (NEVER silent synthetic fallback).
    """
    active_mode = resolve_data_mode(mode)
    lat_r, lon_r = round(lat, 3), round(lon, 3)

    if active_mode == DataMode.SIMULATION:
        return _simulated_soil_baseline(lat_r, lon_r)

    from app.models.vegetation import SoilEstimateCache
    from app.db.database import SessionLocal

    own = db is None
    db = db or SessionLocal()
    try:
        hit = db.query(SoilEstimateCache).filter(
            SoilEstimateCache.lat == lat_r,
            SoilEstimateCache.lon == lon_r,
        ).first()
        if hit:
            payload = json.loads(hit.payload)
            payload["cache"] = "hit"
            payload.setdefault("classification", DataClassification.ESTIMATED.value)
            payload["is_simulated"] = False
            payload["rf_compatibility"] = check_rf_feature_compatibility(payload)
            return payload

        disk_hit = load_cached_soil_estimate_from_disk(lat_r, lon_r)
        if disk_hit is not None:
            disk_hit.setdefault("classification", DataClassification.ESTIMATED.value)
            disk_hit["is_simulated"] = False
            disk_hit["rf_compatibility"] = check_rf_feature_compatibility(disk_hit)
            return disk_hit

        if active_mode == DataMode.REPLAY:
            return {
                "status": "unavailable",
                "classification": DataClassification.UNAVAILABLE.value,
                "is_simulated": False,
                "source": SOURCE_LABEL,
                "lat": lat_r,
                "lon": lon_r,
                "cache": "miss",
                "reason": "No cached real historical SoilGrids snapshot available in replay mode.",
            }

        payload = fetch_soil_estimate(lat_r, lon_r)
        payload["is_simulated"] = False
        payload["classification"] = (
            DataClassification.ESTIMATED.value
            if payload.get("status") == "estimated"
            else DataClassification.UNAVAILABLE.value
        )
        payload["rf_compatibility"] = check_rf_feature_compatibility(payload)
        if payload["status"] == "estimated":
            db.add(SoilEstimateCache(lat=lat_r, lon=lon_r, payload=json.dumps(payload)))
            db.commit()
            try:
                SOILGRIDS_DISK_CACHE_DIR.mkdir(parents=True, exist_ok=True)
                (SOILGRIDS_DISK_CACHE_DIR / f"{lat_r}_{lon_r}.json").write_text(
                    json.dumps(payload, indent=2), encoding="utf-8"
                )
            except Exception:
                pass
        payload["cache"] = "miss"
        return payload
    except Exception as exc:
        logger.warning("soilgrids_failed: %s", exc)
        return {
            "status": "unavailable",
            "classification": DataClassification.UNAVAILABLE.value,
            "is_simulated": False,
            "source": SOURCE_LABEL,
            "lat": lat_r,
            "lon": lon_r,
            "reason": f"SoilGrids request failed: {exc}",
        }
    finally:
        if own:
            db.close()
