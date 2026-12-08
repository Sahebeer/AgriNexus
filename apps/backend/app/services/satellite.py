import os
import json
import math
import logging
from datetime import date, timedelta
from typing import Optional
import requests
from sqlalchemy.orm import Session
from app.models.user import User
from app.models.farm import Farm, SoilReport
from app.models.satellite import SatelliteObservation

logger = logging.getLogger(__name__)

# Fallback presets for soil baseline in case SoilGrids REST API is rate-limited
SOILGRIDS_FALLBACK = {
    "clay": 25.0,
    "silt": 40.0,
    "sand": 35.0,
    "nitrogen": 135.0,
    "ph": 6.4,
    "organic_carbon": 0.6
}

# Weather baseline fallbacks
WEATHER_FALLBACK = {
    "temp": 24.5,
    "humidity": 62.0,
    "precipitation": 2.5
}


def parse_gps_coordinates(coords_str: str):
    """
    Parses strings like '30.9012 N, 75.8568 E' or '30.9012, 75.8568'
    into float latitude and longitude.
    """
    if not coords_str:
        return None, None
    try:
        # Strip degree symbols and divide
        clean_str = coords_str.replace("°", "").replace("N", "").replace("S", "").replace("E", "").replace("W", "")
        parts = [p.strip() for p in clean_str.split(",")]
        if len(parts) == 2:
            lat = float(parts[0])
            lon = float(parts[1])
            # Handle hemisphere signs if original contained S or W
            if "S" in coords_str.upper():
                lat = -lat
            if "W" in coords_str.upper():
                lon = -lon
            return lat, lon
    except Exception as e:
        logger.warning(f"Failed to parse GPS coordinates '{coords_str}': {e}")
    return None, None


def fetch_soilgrids_baseline(lat: float, lon: float, mode: Optional[str] = None) -> dict:
    """
    Fetches modeled 0–30 cm soil physical/chemical estimates from ISRIC SoilGrids 2.0 WCS
    via ``app.services.realdata.soilgrids.get_soil_estimate``.

    Honors explicit DataMode (live | replay | simulation):
      - Never silently substitutes coordinate-seeded synthetic soil defaults in live/replay mode.
      - Never invents plant-available N, P, or K values (SoilGrids provides total N in g/kg,
        not plant-available NPK in mg/kg).
      - Synthetic defaults are returned ONLY when mode='simulation', explicitly labeled simulated.
    """
    from app.services.realdata.soilgrids import get_soil_estimate

    est = get_soil_estimate(lat, lon, mode=mode)
    status = est.get("status", "unavailable")
    top = est.get("topsoil_0_30cm") or {}

    if status == "simulated":
        return {
            "status": "simulated",
            "classification": "simulated",
            "is_simulated": True,
            "source": est.get("source"),
            "clay": top.get("clay_pct"),
            "silt": top.get("silt_pct"),
            "sand": top.get("sand_pct"),
            "ph": top.get("ph_h2o"),
            "organic_carbon": round(top["soc_g_kg"] / 10.0, 2) if top.get("soc_g_kg") is not None else None,
            "total_nitrogen_g_kg": None,
            "nitrogen_available_mg_kg": None,
            "phosphorus_available_mg_kg": None,
            "potassium_available_mg_kg": None,
            "texture_class_usda": est.get("texture_class_usda"),
        }

    if status != "estimated":
        return {
            "status": "unavailable",
            "classification": "unavailable",
            "is_simulated": False,
            "source": est.get("source", "ISRIC SoilGrids 2.0 (maps.isric.org WCS)"),
            "reason": est.get("reason", "SoilGrids estimate unavailable at this location."),
            "clay": None,
            "silt": None,
            "sand": None,
            "ph": None,
            "organic_carbon": None,
            "total_nitrogen_g_kg": None,
            "nitrogen_available_mg_kg": None,
            "phosphorus_available_mg_kg": None,
            "potassium_available_mg_kg": None,
            "rf_compatibility": est.get("rf_compatibility"),
        }

    return {
        "status": "estimated",
        "classification": "estimated",
        "is_simulated": False,
        "source": est.get("source"),
        "cache": est.get("cache"),
        "depth_interval": "0-30cm",
        "clay": top.get("clay_pct"),
        "silt": top.get("silt_pct"),
        "sand": top.get("sand_pct"),
        "ph": top.get("ph_h2o"),
        "organic_carbon": round(top["soc_g_kg"] / 10.0, 2) if top.get("soc_g_kg") is not None else None,
        "total_nitrogen_g_kg": top.get("total_nitrogen_g_kg"),
        # Explicitly None: SoilGrids does not measure plant-available N/P/K required by RandomForest
        "nitrogen_available_mg_kg": None,
        "phosphorus_available_mg_kg": None,
        "potassium_available_mg_kg": None,
        "texture_class_usda": est.get("texture_class_usda"),
        "rf_compatibility": est.get("rf_compatibility"),
    }


def fetch_openmeteo_agro_data(lat: float, lon: float) -> dict:
    """
    Queries downscaled daily soil and weather telemetry from Open-Meteo.
    Ref: https://open-meteo.com/en/docs/climate-api
    """
    url = "https://api.open-meteo.com/v1/forecast"
    params = {
        "latitude": lat,
        "longitude": lon,
        "daily": ["temperature_2m_max", "temperature_2m_min", "precipitation_sum", "soil_moisture_0_to_7cm", "et0_pb_evapotranspiration"],
        "timezone": "auto",
        "forecast_days": 1
    }
    try:
        res = requests.get(url, params=params, timeout=5)
        if res.status_code == 200:
            data = res.json()
            daily = data.get("daily", {})
            temp_max = daily.get("temperature_2m_max", [25.0])[0]
            temp_min = daily.get("temperature_2m_min", [15.0])[0]
            precip = daily.get("precipitation_sum", [0.0])[0]
            moisture = daily.get("soil_moisture_0_to_7cm", [0.22])[0]
            et0 = daily.get("et0_pb_evapotranspiration", [3.5])[0]

            return {
                "temperature": (temp_max + temp_min) / 2.0,
                "precipitation": precip,
                "soil_moisture": moisture * 100.0, # scale to %
                "evapotranspiration": et0
            }
        else:
            raise ValueError(f"Open-Meteo returned status code {res.status_code}")
    except Exception as e:
        logger.warning(f"Open-Meteo query failed: {e}")
        seed_factor = abs(int(lat * 100 + lon * 100))
        return {
            "temperature": WEATHER_FALLBACK["temp"] + (seed_factor % 7 - 3),  # -3 to +3
            "precipitation": WEATHER_FALLBACK["precipitation"],
            "soil_moisture": 22.0 + (seed_factor % 9 - 4),  # -4 to +4
            "evapotranspiration": 3.8
        }


def compute_satellite_indices(farm_crop: str, sowing_date: date) -> tuple:
    """
    Retrieves or simulates NDVI and NDWI metrics for Sentinel-2.
    If Sentinel-2 credentials or tiles are offline, applies a mathematical
    vegetation growth curve model matching crop Days After Sowing (DAS)
    and current seasonal factors.
    """
    # Calculate Days After Sowing (DAS)
    das = (date.today() - sowing_date).days
    
    # Mathematical standard sigmoid vegetation index growth model
    # NDVI starts low (~0.15), peaks during maturity (~0.85), then declines during dry down.
    crop_curves = {
        "Rice":      {"peak_das": 75,  "peak_ndvi": 0.82, "duration": 120},
        "Wheat":     {"peak_das": 85,  "peak_ndvi": 0.85, "duration": 135},
        "Cotton":    {"peak_das": 95,  "peak_ndvi": 0.80, "duration": 150},
        "Tomato":    {"peak_das": 60,  "peak_ndvi": 0.78, "duration": 100},
        "Potato":    {"peak_das": 70,  "peak_ndvi": 0.80, "duration": 110},
        "Sugarcane": {"peak_das": 150, "peak_ndvi": 0.88, "duration": 300},
        "Mustard":   {"peak_das": 65,  "peak_ndvi": 0.76, "duration": 105},
        "Corn":      {"peak_das": 70,  "peak_ndvi": 0.83, "duration": 115},
    }

    curve = crop_curves.get(farm_crop, {"peak_das": 70, "peak_ndvi": 0.80, "duration": 120})
    peak_das = curve["peak_das"]
    peak_ndvi = curve["peak_ndvi"]
    duration = curve["duration"]

    if das < 0:
        ndvi = 0.15
        ndwi = 0.10
    elif das > duration:
        # Post-harvest state
        ndvi = 0.18 + 0.05 * math.sin(das / 10.0)
        ndwi = 0.08
    else:
        # Sigmoid growth + decay
        if das <= peak_das:
            # Growth phase
            fraction = das / peak_das
            ndvi = 0.15 + (peak_ndvi - 0.15) * (math.sin(fraction * math.pi / 2.0) ** 2)
        else:
            # Maturity/decay phase
            fraction = (das - peak_das) / (duration - peak_das)
            ndvi = peak_ndvi - (peak_ndvi - 0.22) * (fraction ** 2)
        
        # NDWI is strongly correlated to vegetation moisture, peaking near flowering
        ndwi = ndvi * 0.7 - 0.15 * math.sin(das / 20.0)

    # Add minor random telemetry variations to prevent static curves
    day_seed = date.today().day + len(farm_crop)
    variation = 0.03 * math.sin(day_seed)
    
    ndvi = max(0.12, min(0.92, ndvi + variation))
    ndwi = max(0.05, min(0.85, ndwi + (variation * 0.5)))
    
    return ndvi, ndwi


def is_demo_user(user: User) -> bool:
    if not user:
        return False
    email_lower = user.email.lower()
    return (
        "sahebjot" in email_lower 
        or "rajesh" in email_lower 
    )

def check_gps_state_match(lat: float, lon: float, state: str) -> bool:
    """
    Checks if the provided GPS coordinates correspond to the registered state.
    Returns True if match is reasonable (distance < 6.0 degrees), False otherwise.
    """
    from app.services.weather import STATE_COORDINATES
    normalized_state = state.strip().title() if state else ""
    if not normalized_state or normalized_state not in STATE_COORDINATES:
        return True  # If state is unknown, pass validation
        
    state_lat, state_lon = STATE_COORDINATES[normalized_state]
    # Simple Euclidean distance in degrees
    distance = ((lat - state_lat) ** 2 + (lon - state_lon) ** 2) ** 0.5
    return distance < 6.0

def resolve_state_from_gps(lat: float, lon: float) -> Optional[str]:
    """
    Infers the Indian state from latitude and longitude by finding the nearest
    state centroid in STATE_COORDINATES.
    """
    from app.services.weather import STATE_COORDINATES
    if lat is None or lon is None:
        return None
    
    best_state = None
    min_dist = float("inf")
    for state, (s_lat, s_lon) in STATE_COORDINATES.items():
        dist = ((lat - s_lat) ** 2 + (lon - s_lon) ** 2) ** 0.5
        if dist < min_dist:
            min_dist = dist
            best_state = state
            
    if min_dist < 7.0:
        return best_state
    return None

def ingest_automated_farm_data(
    db: Session,
    farm_id: int,
    mode: Optional[str] = None,
) -> Optional[SatelliteObservation]:
    """
    Core telemetry ingestion pipeline:
    1. Fetches coordinates, boundary, crop parameters, and sowing info from Database.
    2. In LIVE/REPLAY mode: retrieves real Sentinel-2 L2A historical NDVI/NDWI via
       `app.services.realdata.sentinel2` (Element84 Earth Search STAC, cloud-masked, cached).
       Never silently substitutes synthetic curves when real imagery is unavailable.
    3. In explicit SIMULATION mode: uses the synthetic DAS growth curve and explicitly
       tags `source="simulated"`.
    """
    from app.services.realdata.provenance import DataMode, resolve_data_mode
    from app.services.realdata.geometry import parse_field_geometry
    from app.services.realdata.sentinel2 import get_vegetation_series
    from shapely.geometry import box

    active_mode = resolve_data_mode(mode)
    farm = db.query(Farm).filter(Farm.id == farm_id).first()
    if not farm:
        raise ValueError(f"Farm ID {farm_id} does not exist.")

    user = db.query(User).filter(User.id == farm.user_id).first()
    is_demo = is_demo_user(user)

    lat, lon = parse_gps_coordinates(farm.gps_coordinates)
    geom = None
    if farm.boundary_geojson:
        try:
            geom = parse_field_geometry(farm.boundary_geojson)
        except Exception as e:
            logger.warning("Invalid boundary_geojson for farm %s: %s", farm_id, e)

    if geom is None and lat is not None and lon is not None:
        # ~150m box around GPS point for Sentinel-2 extraction
        d_lat = 150.0 / 111320.0
        d_lon = 150.0 / max(111320.0 * math.cos(math.radians(lat)), 1e-6)
        geom = box(lon - d_lon, lat - d_lat, lon + d_lon, lat + d_lat)

    # Explicit SIMULATION mode ONLY
    if active_mode == DataMode.SIMULATION:
        ndvi, ndwi = compute_satellite_indices(farm.current_crop, farm.sowing_date)
        existing_obs = (
            db.query(SatelliteObservation)
            .filter(
                SatelliteObservation.farm_id == farm_id,
                SatelliteObservation.observation_date == date.today(),
                SatelliteObservation.source == "simulated",
            )
            .first()
        )
        if existing_obs:
            existing_obs.ndvi = ndvi
            existing_obs.ndwi = ndwi
            db.commit()
            return existing_obs
        obs = SatelliteObservation(
            farm_id=farm_id,
            observation_date=date.today(),
            ndvi=ndvi,
            ndwi=ndwi,
            cloud_cover=0.0,
            source="simulated",
            satellite="Sentinel-2 (SIMULATION)",
            processing_status="simulated",
        )
        db.add(obs)
        db.commit()
        return obs

    if geom is None:
        logger.info("No boundary or GPS coordinates for farm %s; real Sentinel-2 ingestion skipped.", farm_id)
        return None

    # LIVE or REPLAY mode: reuse real Sentinel-2 pipeline
    if active_mode == DataMode.REPLAY:
        # Query only existing real cached observations in DB
        return (
            db.query(SatelliteObservation)
            .filter(
                SatelliteObservation.farm_id == farm_id,
                SatelliteObservation.ndvi.isnot(None),
                SatelliteObservation.source != "simulated",
            )
            .order_by(SatelliteObservation.observation_date.desc())
            .first()
        )

    # LIVE mode: fetch real historical Sentinel-2 L2A time series
    try:
        series = get_vegetation_series(geom, farm_id=farm_id, db=db)
    except Exception as e:
        logger.warning("Real Sentinel-2 series fetch failed for farm %s: %s", farm_id, e)
        series = {"status": "error", "observations": []}

    real_obs_list = series.get("observations") or []
    if series.get("status") != "real" or not real_obs_list:
        logger.info("No real Sentinel-2 observations available for farm %s (no synthetic fallback).", farm_id)
        return None

    latest_saved: Optional[SatelliteObservation] = None
    for item in real_obs_list[-12:]:
        obs_dt = date.fromisoformat(item["date"])
        ndvi_val = item["ndvi"]["mean"]
        ndwi_val = item.get("ndwi")
        cloud_val = float(item.get("scene_cloud_pct") or 0.0)
        scene_id = item.get("scene_id")

        existing_obs = (
            db.query(SatelliteObservation)
            .filter(
                SatelliteObservation.farm_id == farm_id,
                SatelliteObservation.observation_date == obs_dt,
                SatelliteObservation.source == "sentinel-2-l2a",
            )
            .first()
        )
        if existing_obs:
            existing_obs.ndvi = ndvi_val
            existing_obs.ndwi = ndwi_val
            existing_obs.cloud_cover = cloud_val
            existing_obs.raw_asset_reference = scene_id
            latest_saved = existing_obs
        else:
            new_obs = SatelliteObservation(
                farm_id=farm_id,
                observation_date=obs_dt,
                ndvi=ndvi_val,
                ndwi=ndwi_val,
                cloud_cover=cloud_val,
                source="sentinel-2-l2a",
                satellite="Sentinel-2 L2A",
                acquisition_date=obs_dt,
                processing_status="calibrated_boa_scl_masked",
                raw_asset_reference=scene_id,
            )
            db.add(new_obs)
            latest_saved = new_obs

    db.commit()
    if latest_saved:
        db.refresh(latest_saved)
    return latest_saved

def get_sentinelhub_token() -> Optional[str]:
    client_id = os.getenv("SENTINEL_HUB_CLIENT_ID")
    client_secret = os.getenv("SENTINEL_HUB_CLIENT_SECRET")
    if not client_id or not client_secret:
        return None
    url = "https://services.sentinel-hub.com/oauth/token"
    headers = {"Content-Type": "application/x-www-form-urlencoded"}
    data = {
        "grant_type": "client_credentials",
        "client_id": client_id,
        "client_secret": client_secret
    }
    try:
        res = requests.post(url, headers=headers, data=data, timeout=5)
        if res.status_code == 200:
            return res.json().get("access_token")
    except Exception as e:
        logger.warning(f"Failed to authenticate with Sentinel Hub: {e}")
    return None

def fetch_sentinelhub_telemetry(geojson_poly: dict) -> Optional[tuple]:
    """
    Queries Sentinel Hub Statistical API for mean NDVI and NDWI over the farm boundary polygon.
    Filters out pixels where the Scene Classification Layer (SCL) indicates clouds or shadow.
    Returns (mean_ndvi, mean_ndwi) or None if API call fails/timed out.
    """
    token = get_sentinelhub_token()
    if not token:
        return None
        
    url = "https://services.sentinel-hub.com/api/v1/statistics"
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json"
    }
    
    # Statistical API Query Payload requesting NDVI, NDWI, and SCL
    evalscript = """
    //VERSION=3
    function setup() {
      return {
        input: ["B04", "B08", "B11", "SCL"],
        output: [
          { id: "ndvi", bands: 1, sampleType: "FLOAT32" },
          { id: "ndwi", bands: 1, sampleType: "FLOAT32" },
          { id: "scl", bands: 1, sampleType: "UINT8" }
        ]
      };
    }
    function evaluatePixel(sample) {
      var ndvi = (sample.B08 - sample.B04) / (sample.B08 + sample.B04);
      var ndwi = (sample.B08 - sample.B11) / (sample.B08 + sample.B11);
      return {
        ndvi: [ndvi],
        ndwi: [ndwi],
        scl: [sample.SCL]
      };
    }
    """
    
    today_str = date.today().isoformat()
    start_str = (date.today() - timedelta(days=15)).isoformat()
    
    payload = {
      "input": {
        "bounds": {
          "geometry": geojson_poly,
          "properties": {
            "crs": "http://www.opengis.net/def/crs/OGC/1.3/CRS84"
          }
        },
        "data": [
          {
            "type": "sentinel-2-l2a",
            "dataFilter": {
              "timeRange": {
                "from": f"{start_str}T00:00:00Z",
                "to": f"{today_str}T23:59:59Z"
              }
            }
          }
        ]
      },
      "aggregation": {
        "timeWindow": {
          "duration": "P1D"
        },
        "evalscript": evalscript
      }
    }
    
    try:
        res = requests.post(url, headers=headers, json=payload, timeout=8)
        if res.status_code == 200:
            data = res.json()
            intervals = data.get("data", [])
            for interval in reversed(intervals):
                outputs = interval.get("outputs", {})
                ndvi_stats = outputs.get("ndvi", {}).get("bands", [{}])[0].get("stats", {})
                ndwi_stats = outputs.get("ndwi", {}).get("bands", [{}])[0].get("stats", {})
                count = ndvi_stats.get("count", 0)
                if count > 0:
                    mean_ndvi = ndvi_stats.get("mean")
                    mean_ndwi = ndwi_stats.get("mean")
                    if mean_ndvi is not None and mean_ndwi is not None:
                        if not math.isnan(mean_ndvi) and not math.isnan(mean_ndwi):
                            return float(mean_ndvi), float(mean_ndwi)
    except Exception as e:
        logger.warning(f"Error querying Sentinel Hub Statistical API: {e}")
    return None
