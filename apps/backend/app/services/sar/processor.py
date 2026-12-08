"""
AgriNexus AI - Field-Based SAR Processing Service
Orchestrates Sentinel-1 RTC observation acquisition, field geometry clipping,
polarimetric radar index calculation, temporal delta tracking, and condition classification.
"""

from __future__ import annotations

import json
import logging
from datetime import date, timedelta
from typing import Any, Dict, List, Optional
from sqlalchemy.orm import Session

from app.models.farm import Farm
from app.models.satellite import SatelliteObservation
from app.services.sar.provider import Sentinel1STACProvider
from app.services.realdata.provenance import (
    DataClassification,
    DataMode,
    DataProvenance,
    QualityStatus,
    resolve_data_mode,
)
from ml.satellite.preprocessing.calibration import calculate_sar_indices
from ml.satellite.features import extract_temporal_features
from ml.satellite.model import AgriculturalSARModel

logger = logging.getLogger(__name__)


def _extract_farm_geometry(farm: Farm) -> Optional[Dict[str, Any]]:
    """Extract GeoJSON Polygon/Point from farm.boundary_geojson or farm.gps_coordinates."""
    if farm.boundary_geojson:
        try:
            geom = json.loads(farm.boundary_geojson)
            if geom.get("type") == "FeatureCollection":
                feats = geom.get("features") or []
                if feats:
                    geom = feats[0].get("geometry")
            elif geom.get("type") == "Feature":
                geom = geom.get("geometry")
            if geom and geom.get("type") in ("Polygon", "MultiPolygon", "Point"):
                return geom
        except Exception:
            pass

    if getattr(farm, "gps_coordinates", None):
        from app.services.satellite import parse_gps_coordinates
        lat, lon = parse_gps_coordinates(farm.gps_coordinates)
        if lat is not None and lon is not None:
            return {"type": "Point", "coordinates": [lon, lat]}

    return None


class SARFieldProcessor:
    def __init__(self, db: Session, mode: Optional[str] = None):
        self.db = db
        self.mode = resolve_data_mode(mode)
        self.provider = Sentinel1STACProvider(mode=self.mode.value)
        self.sar_model = AgriculturalSARModel()

    def process_field_sar(self, field_id: int, lookback_days: int = 45) -> Dict[str, Any]:
        """
        Executes complete SAR workflow for a specific agricultural field:
        1. Fetch field boundary geometry (or GPS fallback)
        2. Query available Sentinel-1 RTC radar passes
        3. Extract real calibrated VV, VH gamma0 backscatter in dB + RVI + coverage
        4. Load historical database observations (excluding simulated rows in LIVE/REPLAY)
        5. Evaluate field condition using baseline agricultural SAR rules
        6. Persist real observation record in database (never silently persist simulated as live)
        """
        farm = self.db.query(Farm).filter(Farm.id == field_id).first()
        if not farm:
            raise ValueError(f"Field ID {field_id} not found.")

        geometry = _extract_farm_geometry(farm)
        if geometry is None and self.mode != DataMode.SIMULATION:
            prov = DataProvenance(
                source="microsoft-planetary-computer/sentinel-1-rtc",
                mode=self.mode.value,
                classification=DataClassification.UNAVAILABLE.value,
                quality_status=QualityStatus.UNAVAILABLE.value,
                processing_methodology="SAR field geometry validation",
                cache_status="not_applicable",
                notes=["Farm has neither boundary_geojson nor valid gps_coordinates."],
            )
            return {
                "status": "insufficient_data",
                "field_id": field_id,
                "message": "Farm has no boundary polygon or GPS coordinates for Sentinel-1 SAR extraction.",
                "provenance": prov.to_dict(),
            }

        today = date.today()
        start_date = today - timedelta(days=lookback_days)

        passes = self.provider.search(geometry=geometry, start_date=start_date, end_date=today)
        if not passes:
            prov = DataProvenance(
                source="microsoft-planetary-computer/sentinel-1-rtc",
                mode=self.mode.value,
                classification=DataClassification.UNAVAILABLE.value,
                quality_status=QualityStatus.UNAVAILABLE.value,
                processing_methodology="Sentinel-1 RTC STAC search",
                cache_status="miss",
                notes=[f"No Sentinel-1 RTC passes found in the last {lookback_days} days."],
            )
            return {
                "status": "insufficient_data",
                "field_id": field_id,
                "message": "No suitable Sentinel-1 RTC observation is available for this field.",
                "provenance": prov.to_dict(),
            }

        # Try passes newest-first until one has sufficient valid pixel coverage
        obs_data = None
        selected_pass = None
        for p in passes[:4]:
            candidate = self.provider.download(p, geometry=geometry)
            if candidate.get("status") == "calibrated" and candidate.get("vv") is not None and candidate.get("vh") is not None:
                obs_data = candidate
                selected_pass = p
                break

        if not obs_data or not selected_pass:
            prov = DataProvenance(
                source="microsoft-planetary-computer/sentinel-1-rtc",
                mode=self.mode.value,
                classification=DataClassification.UNAVAILABLE.value,
                quality_status=QualityStatus.UNAVAILABLE.value,
                processing_methodology="Sentinel-1 RTC COG windowed extraction",
                cache_status="miss",
                notes=["Passes were found, but none had sufficient valid SAR pixels over the field."],
            )
            return {
                "status": "insufficient_data",
                "field_id": field_id,
                "message": "Sentinel-1 passes found, but raster extraction yielded insufficient valid pixels.",
                "provenance": prov.to_dict(),
            }

        raw_vv = float(obs_data["vv"])
        raw_vh = float(obs_data["vh"])
        indices = calculate_sar_indices(raw_vv, raw_vh)
        # Prefer exact linear-power RVI/NPR computed directly from COG pixels when available
        if obs_data.get("radar_vegetation_index") is not None:
            indices["radar_vegetation_index"] = float(obs_data["radar_vegetation_index"])
        if obs_data.get("normalized_polarization_ratio") is not None:
            indices["normalized_polarization_ratio"] = float(obs_data["normalized_polarization_ratio"])

        # Fetch historical observations for temporal deltas — never fabricate missing VV/VH
        hist_query = (
            self.db.query(SatelliteObservation)
            .filter(SatelliteObservation.farm_id == field_id)
            .filter(SatelliteObservation.vv.isnot(None))
            .filter(SatelliteObservation.vh.isnot(None))
        )
        if self.mode != DataMode.SIMULATION:
            hist_query = hist_query.filter(SatelliteObservation.source != "simulated")
        hist_records = hist_query.order_by(SatelliteObservation.observation_date.asc()).all()

        hist_list = [
            {
                "acquisition_date": r.observation_date.isoformat() if r.observation_date else None,
                "vv": float(r.vv),
                "vh": float(r.vh),
                "vv_vh_ratio": float(r.vv_vh_ratio) if r.vv_vh_ratio is not None else round(float(r.vv) - float(r.vh), 2),
            }
            for r in hist_records
        ]

        temporal = extract_temporal_features(hist_list)
        delta_vv = temporal.get("delta_vv", 0.0)
        delta_vh = temporal.get("delta_vh", 0.0)

        model_res = self.sar_model.predict(
            vv_db=indices["vv_db"],
            vh_db=indices["vh_db"],
            vv_vh_ratio=indices["vv_vh_ratio"],
            rvi=indices["radar_vegetation_index"],
            delta_vv=delta_vv,
            delta_vh=delta_vh,
        )

        obs_date_str = selected_pass.get("acquisition_date", today.isoformat())
        try:
            acq_date = date.fromisoformat(obs_date_str)
        except Exception:
            acq_date = today

        is_sim = bool(obs_data.get("is_simulated", False))
        source_tag = "simulated" if is_sim else "sentinel-1-rtc"

        # Persist observation in SQLite (avoid duplicates for same farm + date + source)
        existing = (
            self.db.query(SatelliteObservation)
            .filter(
                SatelliteObservation.farm_id == field_id,
                SatelliteObservation.observation_date == acq_date,
                SatelliteObservation.source == source_tag,
            )
            .first()
        )
        if not existing:
            new_obs = SatelliteObservation(
                farm_id=field_id,
                observation_date=acq_date,
                source=source_tag,
                satellite=obs_data.get("satellite", "Sentinel-1"),
                acquisition_date=acq_date,
                orbit=selected_pass.get("orbit", "ASCENDING"),
                polarization="VV+VH",
                vv=indices["vv_db"],
                vh=indices["vh_db"],
                vv_vh_ratio=indices["vv_vh_ratio"],
                processing_status="simulated" if is_sim else "calibrated_rtc",
                model_prediction=model_res["condition"],
                model_confidence=model_res["confidence"],
                raw_asset_reference=selected_pass.get("id"),
            )
            self.db.add(new_obs)
            self.db.commit()
            self.db.refresh(new_obs)

        return {
            "status": "success",
            "field_id": field_id,
            "field_name": farm.name,
            "crop": farm.current_crop,
            "satellite": obs_data.get("satellite", "Sentinel-1"),
            "observation_date": acq_date.isoformat(),
            "orbit": selected_pass.get("orbit", "ASCENDING"),
            "polarization": "VV+VH",
            "features": {
                "vv": indices["vv_db"],
                "vh": indices["vh_db"],
                "vv_vh_ratio": indices["vv_vh_ratio"],
                "radar_vegetation_index": indices["radar_vegetation_index"],
                "normalized_polarization_ratio": indices["normalized_polarization_ratio"],
            },
            "temporal": temporal,
            "condition": model_res["condition"],
            "confidence": model_res["confidence"],
            "interpretation": model_res["interpretation"],
            "spatial_coverage_pct": obs_data.get("spatial_coverage_pct"),
            "valid_pixel_count": obs_data.get("valid_pixel_count"),
            "is_simulated": is_sim,
            "provenance": obs_data.get("provenance"),
        }
