"""
AgriNexus AI - Multi-Source Farm Intelligence Fusion Engine

Deterministic cross-modal fusion integrating:
  1. Ground Visual Foliar Scan (leaf pathogen identification)
  2. Sentinel-1 RTC SAR Radar Observations (VV/VH backscatter, RVI, temporal deltas)
  3. Sentinel-2 L2A Optical Observations (NDVI, NDWI, cloud/valid pixel coverage)
  4. Weather Forecast (relative humidity, rainfall, temperature)
  5. Soil IoT / Lab Telemetry (soil moisture %, temperature, NPK, pH)
  6. Farm Profile (crop, acreage, irrigation)

Enforces:
  - Strict synthetic isolation: simulated observations are quarantined and NEVER
    silently trigger real-world agricultural alerts in LIVE or REPLAY mode.
  - Temporal consistency checking (staleness & cross-modality acquisition skew).
  - Spatial consistency checking (field_id / coordinate mismatch detection).
  - Cross-modal conflict detection & explicit uncertainty reporting.
"""

from __future__ import annotations

from datetime import date
from typing import Any, Dict, List, Optional

from app.services.realdata.provenance import (
    DataClassification,
    DataMode,
    compute_age_days,
    resolve_data_mode,
)

MAX_CROSS_MODAL_SKEW_DAYS = 14
STALE_THRESHOLD_DAYS = 21


def _is_simulated_payload(obs: Optional[Dict[str, Any]]) -> bool:
    """Detect whether an observation payload is marked as synthetic/simulated."""
    if not obs or not isinstance(obs, dict):
        return False
    if obs.get("is_simulated") or obs.get("is_demo"):
        return True
    if str(obs.get("source", "")).lower() in ("demo", "simulated", "simulation"):
        return True
    prov = obs.get("provenance")
    if isinstance(prov, dict):
        if prov.get("classification") == DataClassification.SIMULATED.value:
            return True
        if prov.get("mode") == DataMode.SIMULATION.value:
            return True
    return False


def _extract_timestamp(obs: Optional[Dict[str, Any]]) -> Optional[str]:
    if not obs or not isinstance(obs, dict):
        return None
    prov = obs.get("provenance")
    if isinstance(prov, dict) and prov.get("acquisition_timestamp"):
        return str(prov["acquisition_timestamp"])
    for key in ("acquisition_timestamp", "observation_date", "acquisition_date", "date", "test_date"):
        if obs.get(key):
            return str(obs[key])
    return None


class MultiSourceContextEngine:
    """Deterministic cross-modal context engine with provenance, conflict, and consistency checks."""

    @staticmethod
    def fuse_field_signals(
        ground_vision: Optional[Dict[str, Any]] = None,
        sar_observation: Optional[Dict[str, Any]] = None,
        weather: Optional[Dict[str, Any]] = None,
        soil_telemetry: Optional[Dict[str, Any]] = None,
        farm_profile: Optional[Dict[str, Any]] = None,
        sentinel2_observation: Optional[Dict[str, Any]] = None,
        mode: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Evaluates cross-modal field correlations while enforcing data provenance,
        temporal/spatial consistency, missing-modality handling, and conflict detection.
        """
        active_mode = resolve_data_mode(mode)
        alerts: List[Dict[str, Any]] = []
        conflicts: List[Dict[str, Any]] = []
        excluded_simulated: List[str] = []
        priority = "NORMAL"

        raw_modalities = {
            "ground_vision": ground_vision,
            "sar_satellite": sar_observation,
            "sentinel2_optical": sentinel2_observation,
            "weather": weather,
            "soil_iot": soil_telemetry,
        }

        # 1. Quarantine simulated observations in LIVE / REPLAY mode
        clean_modalities: Dict[str, Optional[Dict[str, Any]]] = {}
        provenance_summary: Dict[str, Dict[str, Any]] = {}

        for name, obs in raw_modalities.items():
            if obs is None:
                clean_modalities[name] = None
                provenance_summary[name] = {"status": "unavailable", "classification": DataClassification.UNAVAILABLE.value}
                continue

            is_sim = _is_simulated_payload(obs)
            if is_sim and active_mode != DataMode.SIMULATION:
                excluded_simulated.append(name)
                clean_modalities[name] = None
                provenance_summary[name] = {
                    "status": "excluded_simulated",
                    "classification": DataClassification.SIMULATED.value,
                    "note": "Quarantined: simulated observations cannot influence live/replay assessments.",
                }
                continue

            clean_modalities[name] = obs
            ts = _extract_timestamp(obs)
            age_days = compute_age_days(ts)
            provenance_summary[name] = {
                "status": "active",
                "classification": (
                    DataClassification.SIMULATED.value
                    if is_sim
                    else (obs.get("provenance", {}).get("classification") if isinstance(obs.get("provenance"), dict) else DataClassification.OBSERVED.value)
                ),
                "source": (obs.get("provenance", {}).get("source") if isinstance(obs.get("provenance"), dict) else obs.get("source", name)),
                "acquisition_timestamp": ts,
                "age_days": age_days,
                "is_stale": (age_days is not None and age_days > STALE_THRESHOLD_DAYS),
            }

        gv = clean_modalities["ground_vision"]
        sar = clean_modalities["sar_satellite"]
        s2 = clean_modalities["sentinel2_optical"]
        wx = clean_modalities["weather"]
        soil = clean_modalities["soil_iot"]

        # 2. Temporal consistency check
        dated_sources: Dict[str, date] = {}
        stale_sources: List[str] = []
        for name, info in provenance_summary.items():
            if info.get("status") != "active":
                continue
            if info.get("is_stale"):
                stale_sources.append(name)
            ts = info.get("acquisition_timestamp")
            if ts:
                try:
                    dated_sources[name] = date.fromisoformat(str(ts)[:10])
                except Exception:
                    pass

        max_skew_days = 0
        if len(dated_sources) >= 2:
            dates = list(dated_sources.values())
            max_skew_days = (max(dates) - min(dates)).days

        temporal_consistent = (max_skew_days <= MAX_CROSS_MODAL_SKEW_DAYS) and (len(stale_sources) == 0)
        temporal_consistency = {
            "consistent": temporal_consistent,
            "max_skew_days": max_skew_days,
            "stale_sources": stale_sources,
        }

        # 3. Spatial consistency check (field_id match when supplied)
        field_ids = set()
        for name, obs in clean_modalities.items():
            if obs and obs.get("field_id") is not None:
                field_ids.add(str(obs["field_id"]))
        if farm_profile and farm_profile.get("field_id") is not None:
            field_ids.add(str(farm_profile["field_id"]))
        spatial_consistent = len(field_ids) <= 1
        spatial_consistency = {
            "consistent": spatial_consistent,
            "distinct_field_ids": sorted(field_ids),
        }

        # 4. Extract structured signals
        has_disease = bool(gv and gv.get("status") == "diagnosed")
        disease_name = gv.get("disease_name", "Pathogen detected") if has_disease else None
        is_healthy_vision = bool(gv and gv.get("status") == "healthy")

        sar_condition = sar.get("condition") if sar else None
        sar_anomaly = bool(sar.get("temporal", {}).get("anomaly_detected", False)) if sar else False

        s2_ndvi = None
        s2_ndwi = None
        if s2:
            s2_ndvi = s2.get("ndvi_mean") if s2.get("ndvi_mean") is not None else (
                s2.get("ndvi", {}).get("mean") if isinstance(s2.get("ndvi"), dict) else s2.get("ndvi")
            )
            s2_ndwi = s2.get("ndwi")

        high_humidity = bool(wx and float(wx.get("humidity", 0.0)) >= 75.0)
        soil_moisture = float(soil["soil_moisture"]) if (soil and soil.get("soil_moisture") is not None) else None
        high_soil_moisture = bool(soil_moisture is not None and soil_moisture >= 30.0)
        dry_soil = bool(soil_moisture is not None and soil_moisture < 15.0)

        # 5. Cross-modal conflict detection
        if sar_condition == "excess_moisture" and (dry_soil or (s2_ndwi is not None and s2_ndwi < -0.15)):
            conflicts.append({
                "code": "SAR_MOISTURE_CONFLICT",
                "modalities": ["sar_satellite", "soil_iot" if dry_soil else "sentinel2_optical"],
                "detail": "Sentinel-1 SAR indicates excess surface moisture, but soil/optical telemetry indicates dry conditions. Verify drainage or recent rainfall timing.",
            })
        if sar_condition == "vegetation_stress" and (s2_ndvi is not None and s2_ndvi >= 0.65):
            conflicts.append({
                "code": "SAR_OPTICAL_CANOPY_CONFLICT",
                "modalities": ["sar_satellite", "sentinel2_optical"],
                "detail": f"Sentinel-1 SAR indicates vegetation stress, while Sentinel-2 optical NDVI is high ({s2_ndvi:.2f}). Check acquisition date skew or structural lodging.",
            })
        if is_healthy_vision and (s2_ndvi is not None and s2_ndvi < 0.30):
            conflicts.append({
                "code": "VISION_OPTICAL_HEALTH_CONFLICT",
                "modalities": ["ground_vision", "sentinel2_optical"],
                "detail": f"Ground leaf scan appears healthy, but field-wide Sentinel-2 NDVI is very low ({s2_ndvi:.2f}). Sampled leaf may not represent the entire plot.",
            })

        # 6. Deterministic Cross-Modal Fusion Rules
        # Rule 1: High Fungal Risk (Ground disease + SAR moisture/anomaly or low optical vigor + high humidity)
        if has_disease and (sar_condition in ("excess_moisture", "vegetation_stress") or sar_anomaly or (s2_ndvi is not None and s2_ndvi < 0.45)) and high_humidity:
            priority = "CRITICAL"
            alerts.append({
                "severity": "CRITICAL",
                "code": "ACCELERATED_PATHOGEN_SPREAD_RISK",
                "title": f"High Priority Alert: Rapid {disease_name} Expansion Risk",
                "rationale": (
                    f"Ground scan confirmed '{disease_name}'. Corroborated by remote-sensing stress/moisture "
                    f"(SAR: {sar_condition or 'N/A'}, S2 NDVI: {f'{s2_ndvi:.2f}' if s2_ndvi is not None else 'N/A'}) "
                    f"and high ambient humidity ({wx.get('humidity')}%)."
                ),
                "action": "Initiate targeted fungicide/pathogen management within 24 hours and suspend overhead irrigation.",
            })

        # Rule 2: Soil Waterlogging / Standing Water (SAR excess moisture + corroborating soil/optical moisture)
        elif sar_condition == "excess_moisture" and (high_soil_moisture or (s2_ndwi is not None and s2_ndwi > 0.25)):
            priority = "HIGH"
            alerts.append({
                "severity": "HIGH",
                "code": "FIELD_WATERLOGGING_DETECTED",
                "title": "Soil Saturation & Waterlogging Risk",
                "rationale": "Sentinel-1 dielectric backscatter surge is corroborated by high soil moisture or positive optical NDWI.",
                "action": "Inspect field drainage channels and postpone scheduled irrigation cycles.",
            })

        # Rule 3: Canopy Stress Anomaly (SAR vegetation stress OR Sentinel-2 severe NDVI drop without confirmed disease)
        elif (sar_condition == "vegetation_stress" or (s2_ndvi is not None and s2_ndvi < 0.35)) and not has_disease:
            priority = "MEDIUM"
            alerts.append({
                "severity": "MEDIUM",
                "code": "SATELLITE_CANOPY_ANOMALY",
                "title": "Vegetation Density Reduction Observed",
                "rationale": (
                    f"Remote sensing detected reduced canopy density "
                    f"(SAR: {sar_condition or 'N/A'}, S2 NDVI: {f'{s2_ndvi:.2f}' if s2_ndvi is not None else 'N/A'})."
                ),
                "action": "Perform ground scouting across the plot to inspect for localized water stress, lodging, or pest/disease activity.",
            })

        # 7. Evidence completeness & uncertainty summary
        active_count = sum(1 for v in clean_modalities.values() if v is not None)
        missing_modalities = [k for k, v in clean_modalities.items() if v is None]
        evidence_completeness = round(active_count / len(clean_modalities), 2)

        if active_count == 0 or not spatial_consistent:
            uncertainty = "high"
        elif conflicts or not temporal_consistent or active_count < 2:
            uncertainty = "moderate"
        else:
            uncertainty = "low"

        return {
            "mode": active_mode.value,
            "overall_priority": priority,
            "alerts": alerts,
            "conflicts": conflicts,
            "excluded_simulated_sources": excluded_simulated,
            "missing_modalities": missing_modalities,
            "evidence_completeness": evidence_completeness,
            "uncertainty_level": uncertainty,
            "temporal_consistency": temporal_consistency,
            "spatial_consistency": spatial_consistency,
            "provenance_summary": provenance_summary,
            "fused_sources": {
                "ground_vision": bool(gv),
                "sar_satellite": bool(sar),
                "sentinel2_optical": bool(s2),
                "weather": bool(wx),
                "soil_iot": bool(soil),
            },
        }
