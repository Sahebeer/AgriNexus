"""
AgriNexus AI - Sentinel-1 Radiometrically Terrain-Corrected (RTC) SAR Provider
Acquires real Sentinel-1 C-band dual-polarization (VV + VH) gamma0 backscatter
from Microsoft Planetary Computer STAC (`sentinel-1-rtc`, free keyless SAS signing).

Supports three explicit execution modes:
  - LIVE:       Queries MPC STAC, reads windowed COGs clipped to field polygon, caches locally.
  - REPLAY:     Reads only from local historical cache (zero network calls).
  - SIMULATION: Returns explicitly labeled synthetic demonstration backscatter.

Never silently substitutes synthetic values when live/replay data is unavailable.
"""

from __future__ import annotations

import abc
import logging
import math
import os
import time
from datetime import date, timedelta
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import requests
from shapely.geometry import Point, mapping, shape
from shapely.ops import transform as shapely_transform
from pyproj import Transformer

from app.services.realdata.provenance import (
    DataClassification,
    DataMode,
    DataProvenance,
    LocalJsonCache,
    QualityStatus,
    classify_freshness,
    resolve_data_mode,
)

logger = logging.getLogger(__name__)

# GDAL HTTP/COG tuning for fast windowed range reads
os.environ.setdefault("GDAL_DISABLE_READDIR_ON_OPEN", "EMPTY_DIR")
os.environ.setdefault("CPL_VSIL_CURL_ALLOWED_EXTENSIONS", ".tif,.TIF,.tiff")
os.environ.setdefault("GDAL_HTTP_MERGE_CONSECUTIVE_RANGES", "YES")
os.environ.setdefault("GDAL_HTTP_MULTIPLEX", "YES")
os.environ.setdefault("GDAL_HTTP_TIMEOUT", "15")
os.environ.setdefault("GDAL_HTTP_MAX_RETRY", "1")

MPC_STAC_URL = os.environ.get(
    "MPC_STAC_URL", "https://planetarycomputer.microsoft.com/api/stac/v1"
)
MPC_SAS_URL = os.environ.get(
    "MPC_SAS_URL", "https://planetarycomputer.microsoft.com/api/sas/v1/token"
)
SAR_COLLECTION = "sentinel-1-rtc"
SAR_SOURCE_LABEL = "microsoft-planetary-computer/sentinel-1-rtc"

# Minimum fraction of field pixels that must be finite & > 0 gamma0
MIN_VALID_COVERAGE_PCT = 25.0
# Default cache TTL for LIVE mode (6 hours)
LIVE_CACHE_TTL_SECONDS = 6 * 3600

# In-memory SAS token cache: collection -> (token, expiry_epoch)
_SAS_CACHE: Dict[str, Tuple[str, float]] = {}


def get_mpc_sas_token(collection: str, timeout: int = 10) -> str:
    """Fetch and cache a free, keyless Microsoft Planetary Computer SAS token."""
    cached = _SAS_CACHE.get(collection)
    now = time.time()
    if cached and cached[1] > now + 120:
        return cached[0]

    resp = requests.get(f"{MPC_SAS_URL}/{collection}", timeout=timeout)
    resp.raise_for_status()
    payload = resp.json()
    token = payload["token"]
    # Conservative 30-minute in-memory TTL
    _SAS_CACHE[collection] = (token, now + 1800)
    return token


def sign_mpc_href(href: str, collection: str, timeout: int = 10) -> str:
    """Attach SAS query string to a Planetary Computer blob URL."""
    token = get_mpc_sas_token(collection, timeout=timeout)
    sep = "&" if "?" in href else "?"
    return f"{href}{sep}{token}"


def _geometry_to_polygon(geometry: Optional[Dict[str, Any]], point_buffer_m: float = 150.0):
    """Convert a GeoJSON Polygon/MultiPolygon/Point into a WGS84 Shapely Polygon."""
    if not geometry:
        return None
    geom_type = geometry.get("type")
    if geom_type == "Feature":
        geometry = geometry.get("geometry") or {}
        geom_type = geometry.get("type")
    if geom_type == "FeatureCollection":
        feats = geometry.get("features") or []
        if not feats:
            return None
        geometry = feats[0].get("geometry") or {}
        geom_type = geometry.get("type")

    s = shape(geometry)
    if s.geom_type == "Point":
        # Buffer point in meters using local azimuthal/UTM-like degree approximation
        lat = s.y
        deg_lat = point_buffer_m / 111320.0
        deg_lon = point_buffer_m / max(111320.0 * math.cos(math.radians(lat)), 1e-6)
        from shapely.geometry import box
        return box(s.x - deg_lon, s.y - deg_lat, s.x + deg_lon, s.y + deg_lat)
    return s


def extract_sar_stats_from_cogs(
    vv_href: str,
    vh_href: str,
    geometry: Dict[str, Any],
    sign_collection: Optional[str] = SAR_COLLECTION,
) -> Dict[str, Any]:
    """
    Read windowed Sentinel-1 RTC VV and VH COGs clipped to `geometry`.
    Computes radiometrically valid linear-power statistics (mean & median gamma0)
    before converting to decibels: gamma0_dB = 10 * log10(gamma0_linear).
    """
    import rasterio
    from rasterio.features import geometry_mask
    from rasterio.windows import from_bounds
    from rasterio.warp import transform_bounds

    poly_wgs84 = _geometry_to_polygon(geometry)
    if poly_wgs84 is None or poly_wgs84.is_empty:
        raise ValueError("A valid GeoJSON geometry is required for SAR raster extraction.")

    vv_url = sign_mpc_href(vv_href, sign_collection) if sign_collection else vv_href
    vh_url = sign_mpc_href(vh_href, sign_collection) if sign_collection else vh_href

    with rasterio.open(vv_url) as src_vv:
        crs = src_vv.crs
        bounds_proj = transform_bounds("EPSG:4326", crs, *poly_wgs84.bounds)
        win = from_bounds(*bounds_proj, transform=src_vv.transform).round_offsets().round_lengths()
        # Ensure at least 1x1 window
        if win.width < 1 or win.height < 1:
            raise ValueError("Field geometry does not overlap Sentinel-1 raster window.")
        vv_arr = src_vv.read(1, window=win, boundless=True, fill_value=np.nan).astype(np.float64)
        win_transform = src_vv.window_transform(win)
        vv_nodata = src_vv.nodata

        # Reproject field polygon into raster CRS for exact pixel mask
        transformer = Transformer.from_crs("EPSG:4326", crs, always_xy=True)
        poly_proj = shapely_transform(transformer.transform, poly_wgs84)
        inside_mask = ~geometry_mask(
            [mapping(poly_proj)],
            out_shape=vv_arr.shape,
            transform=win_transform,
            all_touched=True,
        )

    with rasterio.open(vh_url) as src_vh:
        bounds_proj_vh = transform_bounds("EPSG:4326", src_vh.crs, *poly_wgs84.bounds)
        win_vh = from_bounds(*bounds_proj_vh, transform=src_vh.transform).round_offsets().round_lengths()
        vh_arr = src_vh.read(1, window=win_vh, boundless=True, fill_value=np.nan).astype(np.float64)
        vh_nodata = src_vh.nodata

    # Handle slight 1-px shape mismatch if any
    min_h = min(vv_arr.shape[0], vh_arr.shape[0], inside_mask.shape[0])
    min_w = min(vv_arr.shape[1], vh_arr.shape[1], inside_mask.shape[1])
    vv_arr = vv_arr[:min_h, :min_w]
    vh_arr = vh_arr[:min_h, :min_w]
    inside_mask = inside_mask[:min_h, :min_w]

    if vv_nodata is not None and np.isfinite(vv_nodata):
        vv_arr[vv_arr == vv_nodata] = np.nan
    if vh_nodata is not None and np.isfinite(vh_nodata):
        vh_arr[vh_arr == vh_nodata] = np.nan

    field_pixels = int(inside_mask.sum())
    valid_mask = (
        inside_mask
        & np.isfinite(vv_arr)
        & np.isfinite(vh_arr)
        & (vv_arr > 1e-6)
        & (vh_arr > 1e-6)
    )
    valid_pixels = int(valid_mask.sum())
    coverage_pct = round(100.0 * valid_pixels / field_pixels, 2) if field_pixels > 0 else 0.0

    if valid_pixels == 0 or coverage_pct < MIN_VALID_COVERAGE_PCT:
        return {
            "status": "insufficient_coverage",
            "field_pixel_count": field_pixels,
            "valid_pixel_count": valid_pixels,
            "spatial_coverage_pct": coverage_pct,
        }

    vv_vals = vv_arr[valid_mask]
    vh_vals = vh_arr[valid_mask]

    # Radiometrically proper spatial average in linear power, then convert to dB
    vv_lin_mean = float(np.mean(vv_vals))
    vh_lin_mean = float(np.mean(vh_vals))
    vv_lin_median = float(np.median(vv_vals))
    vh_lin_median = float(np.median(vh_vals))

    vv_db = round(10.0 * math.log10(vv_lin_mean), 3)
    vh_db = round(10.0 * math.log10(vh_lin_mean), 3)
    vv_db_median = round(10.0 * math.log10(vv_lin_median), 3)
    vh_db_median = round(10.0 * math.log10(vh_lin_median), 3)
    positive_vv_pct = round(100.0 * float(np.mean(vv_vals > 1.0)), 2)

    # Dual-pol RVI = 4 * VH_linear / (VV_linear + VH_linear), clamped to [0, 1]
    denom = vv_lin_mean + vh_lin_mean
    rvi = round(min(1.0, max(0.0, (4.0 * vh_lin_mean) / denom)), 4) if denom > 0 else 0.0
    npr = round((vv_lin_mean - vh_lin_mean) / denom, 4) if denom > 0 else 0.0
    vv_vh_ratio_db = round(vv_db - vh_db, 3)

    return {
        "status": "calibrated",
        "vv": vv_db,
        "vh": vh_db,
        "vv_median_db": vv_db_median,
        "vh_median_db": vh_db_median,
        "positive_vv_pixel_pct": positive_vv_pct,
        "vv_linear_mean": round(vv_lin_mean, 6),
        "vh_linear_mean": round(vh_lin_mean, 6),
        "vv_vh_ratio": vv_vh_ratio_db,
        "radar_vegetation_index": rvi,
        "normalized_polarization_ratio": npr,
        "field_pixel_count": field_pixels,
        "valid_pixel_count": valid_pixels,
        "spatial_coverage_pct": coverage_pct,
        "crs": str(crs),
    }


class SatelliteProvider(abc.ABC):
    """Abstract Service Interface for Earth Observation Satellite Providers."""

    @abc.abstractmethod
    def search(
        self,
        geometry: Dict[str, Any],
        start_date: date,
        end_date: date,
        polarizations: Optional[List[str]] = None,
    ) -> List[Dict[str, Any]]:
        pass

    @abc.abstractmethod
    def download(
        self,
        observation: Dict[str, Any],
        geometry: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        pass


class Sentinel1STACProvider(SatelliteProvider):
    """
    Real Sentinel-1 RTC SAR Provider backed by Microsoft Planetary Computer STAC.
    Retains the legacy class name so existing callers & tests remain compatible.
    """

    def __init__(
        self,
        stac_endpoint: str = MPC_STAC_URL,
        timeout_seconds: int = 12,
        mode: Optional[str] = None,
        cache: Optional[LocalJsonCache] = None,
    ):
        self.stac_endpoint = stac_endpoint
        self.timeout = timeout_seconds
        self.mode = resolve_data_mode(mode)
        self.cache = cache or LocalJsonCache("sar_rtc")

    def search(
        self,
        geometry: Dict[str, Any],
        start_date: date,
        end_date: date,
        polarizations: Optional[List[str]] = None,
    ) -> List[Dict[str, Any]]:
        """
        Searches Microsoft Planetary Computer STAC for Sentinel-1 RTC passes.
        In REPLAY mode, returns cached pass metadata if available.
        In SIMULATION mode, returns an explicitly labeled synthetic pass.
        """
        if self.mode == DataMode.SIMULATION:
            return [
                {
                    "id": f"SIM_S1A_IW_GRDH_{end_date.strftime('%Y%m%d')}",
                    "satellite": "Sentinel-1 (SIMULATION)",
                    "acquisition_date": end_date.isoformat(),
                    "acquisition_timestamp": f"{end_date.isoformat()}T00:00:00Z",
                    "orbit": "ASCENDING",
                    "polarizations": ["VV", "VH"],
                    "processing_level": "SIMULATED_RTC",
                    "instrument": "C-SAR",
                    "assets": {},
                    "is_simulated": True,
                }
            ]

        geom_key = self.cache.make_key(geometry) if geometry else "no_geom"
        search_cache_key = f"search_{geom_key}_{start_date.isoformat()}_{end_date.isoformat()}"

        if self.mode == DataMode.REPLAY:
            cached = self.cache.get(search_cache_key)
            if cached and cached.get("passes"):
                return cached["passes"]
            # Also try latest cached search for this geometry regardless of exact date window
            for key in reversed(self.cache.list_keys()):
                if key.startswith(f"search_{geom_key}_"):
                    c = self.cache.get(key)
                    if c and c.get("passes"):
                        return c["passes"]
            return []

        # LIVE mode: check short-lived cache first
        cached = self.cache.get(search_cache_key, max_age_seconds=LIVE_CACHE_TTL_SECONDS)
        if cached and cached.get("passes"):
            return cached["passes"]

        search_url = f"{self.stac_endpoint}/search"
        time_range = f"{start_date.isoformat()}T00:00:00Z/{end_date.isoformat()}T23:59:59Z"
        payload: Dict[str, Any] = {
            "collections": [SAR_COLLECTION],
            "datetime": time_range,
            "limit": 10,
            "sortby": [{"field": "properties.datetime", "direction": "desc"}],
        }
        if geometry and geometry.get("type") in ("Polygon", "MultiPolygon", "Point"):
            payload["intersects"] = geometry

        try:
            resp = requests.post(search_url, json=payload, timeout=self.timeout)
            resp.raise_for_status()
            features = resp.json().get("features", [])
            results: List[Dict[str, Any]] = []
            for f in features:
                assets = f.get("assets", {})
                if "vv" not in assets or "vh" not in assets:
                    continue
                props = f.get("properties", {})
                dt_str = props.get("datetime", "")
                results.append(
                    {
                        "id": f.get("id"),
                        "satellite": "Sentinel-1",
                        "constellation": props.get("constellation", "sentinel-1"),
                        "platform": props.get("platform", "sentinel-1"),
                        "acquisition_date": dt_str[:10] if dt_str else end_date.isoformat(),
                        "acquisition_timestamp": dt_str,
                        "orbit": str(props.get("sat:orbit_state", "ASCENDING")).upper(),
                        "polarizations": props.get("sar:polarizations", ["VV", "VH"]),
                        "processing_level": "RTC_GAMMA0",
                        "assets": {
                            "vv": assets["vv"]["href"],
                            "vh": assets["vh"]["href"],
                        },
                        "geometry_used": geometry,
                        "is_simulated": False,
                    }
                )
            if results:
                self.cache.set(search_cache_key, {"passes": results})
            return results
        except Exception as exc:
            logger.warning("Sentinel-1 RTC STAC search failed (%s). No synthetic fallback in LIVE mode.", exc)
            # Fall back to any cached real pass for this geometry if present
            stale = self.cache.get(search_cache_key)
            if stale and stale.get("passes"):
                return stale["passes"]
            return []

    def download(
        self,
        observation: Dict[str, Any],
        geometry: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """
        Extracts real calibrated Sentinel-1 RTC VV and VH backscatter over `geometry`.
        Uses local disk cache to prevent repeated COG range reads.
        """
        obs_id = observation.get("id", "unknown")
        acq_ts = observation.get("acquisition_timestamp") or observation.get("acquisition_date")
        target_geom = geometry or observation.get("geometry_used")

        # Explicit SIMULATION mode
        if self.mode == DataMode.SIMULATION or observation.get("is_simulated"):
            prov = DataProvenance(
                source="simulation/synthetic-sar-baseline",
                mode=DataMode.SIMULATION.value,
                classification=DataClassification.SIMULATED.value,
                acquisition_timestamp=acq_ts,
                quality_status=QualityStatus.MODERATE.value,
                processing_methodology="Explicit synthetic demonstration backscatter (not real Sentinel-1 data)",
                cache_status="not_applicable",
                scene_id=obs_id,
                notes=["SIMULATION MODE: Synthetic VV=-12.45 dB, VH=-18.70 dB."],
            )
            return {
                "observation_id": obs_id,
                "satellite": "Sentinel-1 (SIMULATION)",
                "acquisition_date": observation.get("acquisition_date"),
                "acquisition_timestamp": acq_ts,
                "orbit": observation.get("orbit", "ASCENDING"),
                "polarization": "VV+VH",
                "vv": -12.45,
                "vh": -18.70,
                "vv_vh_ratio": 6.25,
                "radar_vegetation_index": 0.766,
                "normalized_polarization_ratio": 0.617,
                "valid_pixel_count": 0,
                "spatial_coverage_pct": 0.0,
                "status": "calibrated",
                "is_simulated": True,
                "provenance": prov.to_dict(),
            }

        geom_key = self.cache.make_key(target_geom) if target_geom else "no_geom"
        obs_cache_key = f"obs_{obs_id}_{geom_key}"

        cached = self.cache.get(obs_cache_key)
        if cached:
            out = dict(cached)
            prov = dict(out.get("provenance", {}))
            prov["cache_status"] = "hit"
            prov["mode"] = self.mode.value
            out["provenance"] = prov
            return out

        if self.mode == DataMode.REPLAY:
            prov = DataProvenance(
                source=SAR_SOURCE_LABEL,
                mode=DataMode.REPLAY.value,
                classification=DataClassification.UNAVAILABLE.value,
                acquisition_timestamp=acq_ts,
                quality_status=QualityStatus.UNAVAILABLE.value,
                processing_methodology="Replay cache lookup (no network calls permitted)",
                cache_status="miss",
                scene_id=obs_id,
                notes=["No cached real Sentinel-1 RTC observation found for this scene and field."],
            )
            return {
                "observation_id": obs_id,
                "satellite": "Sentinel-1",
                "acquisition_date": observation.get("acquisition_date"),
                "status": "unavailable",
                "is_simulated": False,
                "provenance": prov.to_dict(),
            }

        # LIVE mode: read windowed COGs from Microsoft Planetary Computer
        assets = observation.get("assets") or {}
        vv_href = assets.get("vv")
        vh_href = assets.get("vh")
        if not vv_href or not vh_href or not target_geom:
            prov = DataProvenance(
                source=SAR_SOURCE_LABEL,
                mode=DataMode.LIVE.value,
                classification=DataClassification.UNAVAILABLE.value,
                acquisition_timestamp=acq_ts,
                quality_status=QualityStatus.UNAVAILABLE.value,
                processing_methodology="Sentinel-1 RTC COG windowed extraction",
                cache_status="miss",
                scene_id=obs_id,
                notes=["Missing VV/VH asset URLs or field geometry."],
            )
            return {
                "observation_id": obs_id,
                "satellite": "Sentinel-1",
                "acquisition_date": observation.get("acquisition_date"),
                "status": "unavailable",
                "is_simulated": False,
                "provenance": prov.to_dict(),
            }

        try:
            stats = extract_sar_stats_from_cogs(vv_href, vh_href, target_geom, sign_collection=SAR_COLLECTION)
        except Exception as exc:
            logger.error("Sentinel-1 RTC COG extraction failed for %s: %s", obs_id, exc)
            prov = DataProvenance(
                source=SAR_SOURCE_LABEL,
                mode=DataMode.LIVE.value,
                classification=DataClassification.UNAVAILABLE.value,
                acquisition_timestamp=acq_ts,
                quality_status=QualityStatus.UNAVAILABLE.value,
                processing_methodology="Sentinel-1 RTC COG windowed extraction",
                cache_status="miss",
                scene_id=obs_id,
                notes=[f"COG read error: {exc}"],
            )
            return {
                "observation_id": obs_id,
                "satellite": "Sentinel-1",
                "acquisition_date": observation.get("acquisition_date"),
                "status": "unavailable",
                "is_simulated": False,
                "provenance": prov.to_dict(),
            }

        if stats.get("status") != "calibrated":
            prov = DataProvenance(
                source=SAR_SOURCE_LABEL,
                mode=DataMode.LIVE.value,
                classification=DataClassification.UNAVAILABLE.value,
                acquisition_timestamp=acq_ts,
                quality_status=QualityStatus.LOW.value,
                processing_methodology="Sentinel-1 RTC gamma0 linear spatial mean -> dB; dual-pol RVI",
                cache_status="miss",
                spatial_coverage_pct=stats.get("spatial_coverage_pct"),
                valid_pixel_count=stats.get("valid_pixel_count"),
                scene_id=obs_id,
                notes=[f"Insufficient valid SAR coverage ({stats.get('spatial_coverage_pct', 0)}%)."],
            )
            return {
                "observation_id": obs_id,
                "satellite": "Sentinel-1",
                "acquisition_date": observation.get("acquisition_date"),
                "status": "insufficient_coverage",
                "spatial_coverage_pct": stats.get("spatial_coverage_pct", 0.0),
                "valid_pixel_count": stats.get("valid_pixel_count", 0),
                "is_simulated": False,
                "provenance": prov.to_dict(),
            }

        freshness = classify_freshness(acq_ts, stale_after_days=24)
        quality = freshness.value if stats["spatial_coverage_pct"] >= 60.0 else QualityStatus.LOW.value

        prov = DataProvenance(
            source=SAR_SOURCE_LABEL,
            mode=DataMode.LIVE.value,
            classification=DataClassification.OBSERVED.value,
            acquisition_timestamp=acq_ts,
            quality_status=quality,
            processing_methodology=(
                "Sentinel-1 RTC gamma0 linear power windowed COG read -> polygon mask -> "
                "finite >0 pixel filter -> linear mean -> 10*log10(dB), RVI=4*VH/(VV+VH)"
            ),
            cache_status="miss",
            spatial_coverage_pct=stats["spatial_coverage_pct"],
            valid_pixel_count=stats["valid_pixel_count"],
            scene_id=obs_id,
        )

        result = {
            "observation_id": obs_id,
            "satellite": "Sentinel-1",
            "acquisition_date": observation.get("acquisition_date"),
            "acquisition_timestamp": acq_ts,
            "orbit": observation.get("orbit", "ASCENDING"),
            "polarization": "VV+VH",
            "vv": stats["vv"],
            "vh": stats["vh"],
            "vv_median_db": stats["vv_median_db"],
            "vh_median_db": stats["vh_median_db"],
            "vv_linear_mean": stats["vv_linear_mean"],
            "vh_linear_mean": stats["vh_linear_mean"],
            "vv_vh_ratio": stats["vv_vh_ratio"],
            "radar_vegetation_index": stats["radar_vegetation_index"],
            "normalized_polarization_ratio": stats["normalized_polarization_ratio"],
            "field_pixel_count": stats["field_pixel_count"],
            "valid_pixel_count": stats["valid_pixel_count"],
            "spatial_coverage_pct": stats["spatial_coverage_pct"],
            "crs": stats["crs"],
            "status": "calibrated",
            "is_simulated": False,
            "provenance": prov.to_dict(),
        }
        self.cache.set(obs_cache_key, result)
        return result
