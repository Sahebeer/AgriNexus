"""
AI Farm Reasoning & Agronomic Efficiency Engine for AgriNexus Farm OS.

Generates explainable agricultural insights strictly partitioned into
Observed, Inferred, and Recommended categories with zero fabricated metrics:
  - No arbitrary calibrated confidence scores (uses evidence_completeness,
    evidence_agreement, and data_quality indicators instead).
  - No unsupported yield-improvement percentages or hardcoded compass directions.
  - Robust handling of unavailable, stale, conflicting, and simulated observations.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional


def _ndvi_phrase(ndvi: Optional[float]) -> str:
    """Plain-language NDVI band (aligned with satellite health thresholds)."""
    if ndvi is None:
        return "unmeasured canopy status (no clear optical observation)"
    if ndvi >= 0.65:
        return "dense, healthy canopy"
    if ndvi >= 0.50:
        return "moderate canopy cover"
    if ndvi >= 0.30:
        return "sparse or developing vegetation"
    return "very low vegetation cover (bare soil, fallow, early growth, or severe stress)"


def _assess_evidence(
    ndvi_current: Optional[float],
    moisture_score: Optional[float],
    zones: List[Dict[str, Any]],
    barren_parcels: List[Dict[str, Any]],
    provenance: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Compute transparent evidence_completeness, evidence_agreement, and data_quality
    indicators from actual available observations (never a fabricated ML probability).
    """
    prov = provenance or {}
    is_simulated = bool(
        prov.get("is_simulated")
        or prov.get("mode") == "simulation"
        or any(str(v).lower() in ("demo", "simulated", "simulation") for v in prov.values() if isinstance(v, str))
        or any(p.get("is_simulated") for p in barren_parcels)
    )
    is_stale = str(prov.get("quality_status", "")).lower() == "stale"

    # Completeness across 4 core spatial/spectral modalities
    present = 0
    total = 4
    if ndvi_current is not None:
        present += 1
    if moisture_score is not None:
        present += 1
    if zones:
        present += 1
    if barren_parcels is not None:
        present += 1
    completeness = round(present / total, 2)

    # Check internal agreement across observed signals
    conflicts: List[str] = []
    stressed_zones = [z for z in zones if z.get("status") == "stressed" or z.get("risk_level") == "high"]
    healthy_zones = [z for z in zones if z.get("status") == "healthy" or z.get("risk_level") == "low"]

    if ndvi_current is not None and moisture_score is not None:
        if ndvi_current >= 0.65 and moisture_score < 25.0:
            conflicts.append("High canopy NDVI (>=0.65) alongside low moisture index (<25%); verify irrigation/sensor status.")
        elif ndvi_current < 0.30 and moisture_score > 75.0:
            conflicts.append("Very low canopy NDVI (<0.30) alongside high moisture index (>75%); possible waterlogging or wet bare soil.")
    if ndvi_current is not None and zones:
        if ndvi_current >= 0.65 and len(stressed_zones) > len(healthy_zones):
            conflicts.append("Field-mean NDVI is high, but majority of micro-zones are flagged stressed.")

    if ndvi_current is None and not zones:
        agreement = "insufficient"
    elif conflicts:
        agreement = "conflicting"
    elif stressed_zones and healthy_zones:
        agreement = "mixed_spatial_variability"
    else:
        agreement = "consistent"

    if is_simulated:
        quality = "simulated"
    elif ndvi_current is None:
        quality = "unavailable"
    elif is_stale:
        quality = "stale"
    elif completeness >= 0.75 and not conflicts:
        quality = "high"
    elif completeness >= 0.50:
        quality = "moderate"
    else:
        quality = "low"

    return {
        "evidence_completeness": completeness,
        "evidence_agreement": agreement,
        "data_quality": quality,
        "is_simulated": is_simulated,
        "is_stale": is_stale,
        "conflicts": conflicts,
    }


def generate_ai_farm_reasoning(
    crop: str,
    area_hectares: float,
    ndvi_current: Optional[float],
    moisture_score: Optional[float],
    zones: List[Dict[str, Any]],
    barren_parcels: List[Dict[str, Any]],
    provenance: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Produces structured agricultural reasoning strictly separating measured facts
    from inferences and recommended actions. Never fabricates yield gains,
    calibrated confidence probabilities, or hardcoded compass directions.
    """
    zones = zones or []
    barren_parcels = barren_parcels or []
    ev = _assess_evidence(ndvi_current, moisture_score, zones, barren_parcels, provenance=provenance)

    stressed_zones = [z for z in zones if z.get("status") == "stressed" or z.get("risk_level") == "high"]
    moderate_zones = [z for z in zones if z.get("status") == "moderate" or z.get("risk_level") == "moderate"]
    healthy_zones = [z for z in zones if z.get("status") == "healthy" or z.get("risk_level") == "low"]

    stressed_names = ", ".join(z.get("name") or z.get("zone_id") or "Unnamed zone" for z in stressed_zones)
    healthy_names = ", ".join(z.get("name") or z.get("zone_id") or "Unnamed zone" for z in healthy_zones)
    total_barren_ha = round(sum(float(p.get("area_hectares", 0.0)) for p in barren_parcels), 2)

    # ── 1. OBSERVED (Direct measurements & provenance flags only) ────────────
    observed_bullets: List[str] = []
    if ev["is_simulated"]:
        observed_bullets.append(
            "SIMULATION MODE NOTICE: One or more input layers are synthetic demonstration data, not live field measurements."
        )
    if ev["is_stale"]:
        observed_bullets.append(
            "STALE DATA NOTICE: Latest satellite observation exceeds freshness threshold; field conditions may have changed."
        )

    if ndvi_current is not None:
        observed_bullets.append(
            f"Mean canopy NDVI across {area_hectares:.2f} hectares is {ndvi_current:.2f}, indicating {_ndvi_phrase(ndvi_current)}."
        )
    else:
        observed_bullets.append(
            f"Optical NDVI across {area_hectares:.2f} hectares is currently unavailable (no recent cloud-free Sentinel-2 scene)."
        )

    if moisture_score is not None:
        observed_bullets.append(
            f"Surface/canopy moisture indicator is {moisture_score:.0f}/100 (optical NDWI-derived index; not a direct root-zone probe)."
        )
    else:
        observed_bullets.append(
            "Surface/canopy moisture indicator is unavailable for the current observation window."
        )

    if zones:
        observed_bullets.append(
            f"Spatial zone analysis across {len(zones)} sector(s) shows {len(healthy_zones)} healthy, "
            f"{len(moderate_zones)} moderate, and {len(stressed_zones)} stressed sector(s)."
        )
        if stressed_zones:
            z0 = stressed_zones[0]
            z0_ndvi = z0.get("ndvi")
            z0_moist = z0.get("moisture_score")
            ndvi_txt = f"NDVI {z0_ndvi:.2f}" if z0_ndvi is not None else "NDVI N/A"
            moist_txt = f", moisture indicator {z0_moist}%" if z0_moist is not None else ""
            observed_bullets.append(
                f"Lowest-vigor sector(s): {stressed_names} ({ndvi_txt}{moist_txt})."
            )
    else:
        observed_bullets.append("Per-zone spatial breakdown is unavailable (no clear pixel coverage per sub-zone).")

    if total_barren_ha > 0:
        real_barren = [p for p in barren_parcels if not p.get("is_simulated")]
        tag = "satellite-screened" if real_barren else "simulated"
        observed_bullets.append(
            f"Identified {total_barren_ha:.2f} hectares across {len(barren_parcels)} nearby {tag} low-vegetation candidate parcel(s)."
        )

    for c in ev["conflicts"]:
        observed_bullets.append(f"Observation conflict detected: {c}")

    # ── 2. INFERRED (Derived agronomic interpretations — no fake % claims) ───
    inferred_bullets: List[str] = []
    if ndvi_current is None:
        inferred_bullets.append(
            f"Canopy condition for {crop} cannot be reliably inferred from optical imagery until a clear satellite pass is acquired."
        )
    elif healthy_zones and not stressed_zones:
        inferred_bullets.append(
            f"Observed vegetation density for {crop} appears spatially uniform across measured sector(s) ({healthy_names}), "
            "consistent with balanced water and nutrient availability."
        )
    elif stressed_zones:
        if healthy_zones:
            inferred_bullets.append(
                f"Higher canopy vigor is concentrated in {healthy_names}, whereas {stressed_names} exhibits localized canopy thinning."
            )
        inferred_bullets.append(
            f"Localized stress in {stressed_names} may reflect uneven irrigation distribution, drainage variation, soil heterogeneity, "
            "or early pest/disease pressure; ground scouting is required to confirm the root cause."
        )
    else:
        inferred_bullets.append(
            f"Overall {crop} canopy ({_ndvi_phrase(ndvi_current)}) warrants routine monitoring across the upcoming satellite revisit cycle."
        )

    if ev["conflicts"]:
        inferred_bullets.append(
            "Because input indicators show partial disagreement, diagnostic certainty is reduced; prioritize physical field verification."
        )

    # ── 3. RECOMMENDED (Concrete, evidence-grounded farmer actions) ──────────
    recommended_bullets: List[str] = []
    if ndvi_current is None:
        recommended_bullets.append(
            "Check Sentinel-1 SAR radar observations (cloud-penetrating) or perform manual field scouting while awaiting a clear optical pass."
        )
    elif stressed_zones:
        recommended_bullets.append(
            f"Perform targeted ground scouting in {stressed_names} to inspect irrigation lines/emitters, soil moisture, and foliar health."
        )
        recommended_bullets.append(
            "Avoid blanket field-wide input increases; prioritize remediation specifically in the affected sector(s) after confirming cause."
        )
    else:
        recommended_bullets.append(
            "Maintain current irrigation and nutrient schedule; verify crop health periodically via ground scouting."
        )

    if total_barren_ha > 0:
        recommended_bullets.append(
            f"Before considering cultivation on nearby candidate low-vegetation land ({total_barren_ha:.2f} ha), "
            "conduct laboratory soil testing, groundwater/irrigation surveys, and land-tenure verification."
        )

    recommended_bullets.append(
        "Re-evaluate field metrics after the next clear Sentinel-2 pass (5–10 days) or Sentinel-1 SAR pass (6–12 days)."
    )

    # ── Summary narrative (strictly grounded in actual data) ─────────────────
    if ndvi_current is not None:
        summary_narrative = (
            f"Your {crop} field ({area_hectares:.2f} ha) shows {_ndvi_phrase(ndvi_current)} with a mean NDVI of {ndvi_current:.2f}. "
            + (f"Localized stress is indicated in {stressed_names}. " if stressed_zones else "No severe spatial stress anomalies are indicated across measured sectors. ")
            + f"Evidence completeness: {int(ev['evidence_completeness'] * 100)}% (data quality: {ev['data_quality']})."
        )
    else:
        summary_narrative = (
            f"Optical vegetation telemetry for your {crop} field ({area_hectares:.2f} ha) is currently unavailable. "
            "Use cloud-penetrating Sentinel-1 SAR or manual field inspection until the next clear satellite pass."
        )

    return {
        "summary": summary_narrative,
        "observed": observed_bullets,
        "inferred": inferred_bullets,
        "recommended": recommended_bullets,
        "evidence_completeness": ev["evidence_completeness"],
        "evidence_agreement": ev["evidence_agreement"],
        "data_quality": ev["data_quality"],
        "is_simulated": ev["is_simulated"],
        "conflicts": ev["conflicts"],
        "confidence": None,
        "confidence_note": "Deterministic agronomic reasoning; evaluated via evidence_completeness and data_quality rather than a calibrated ML probability.",
        "model_version": "AgriNexus-Evidence-Reasoning-v3.0",
    }


def generate_efficiency_roadmap(
    crop: str,
    area_hectares: float,
    ndvi_current: Optional[float],
    moisture_score: Optional[float],
    zones: List[Dict[str, Any]],
    barren_parcels: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """
    Generates 5-pillar efficiency recommendations grounded in actual observations
    (without fabricated percentage savings or uncalibrated yield claims).
    """
    zones = zones or []
    barren_parcels = barren_parcels or []
    stressed_zones = [z for z in zones if z.get("status") == "stressed" or z.get("risk_level") == "high"]
    stressed_names = ", ".join(z.get("name") or z.get("zone_id") or "" for z in stressed_zones)
    total_barren_ha = round(sum(float(p.get("area_hectares", 0.0)) for p in barren_parcels), 2)

    return [
        {
            "pillar": "Irrigation Optimization",
            "priority": "High" if stressed_zones else "Normal",
            "action": (
                f"Inspect irrigation uniformity and delivery pressure in {stressed_names}; apply targeted irrigation where soil deficit is confirmed."
                if stressed_zones
                else "Maintain scheduled irrigation aligned with crop growth stage and local evapotranspiration."
            ),
            "expected_impact": "Reduces localized water stress and avoids over-irrigating healthy sectors.",
        },
        {
            "pillar": "Water Management",
            "priority": "High" if (moisture_score is not None and moisture_score < 35.0) else "Normal",
            "action": (
                "Current optical moisture index is low; verify root-zone soil moisture physically before adjusting irrigation intervals."
                if (moisture_score is not None and moisture_score < 35.0)
                else "Monitor optical NDWI alongside rainfall forecasts and field drainage conditions."
            ),
            "expected_impact": "Aligns water application with measured field moisture status.",
        },
        {
            "pillar": "Crop Health & Nutrition",
            "priority": "High" if (ndvi_current is not None and ndvi_current < 0.45) else "Normal",
            "action": (
                f"Scout {crop} canopy for nutrient deficiency, pest pressure, or foliar disease; pair with a Soil Report before top-dressing."
                if (ndvi_current is not None and ndvi_current < 0.45)
                else f"Continue stage-appropriate nutrient management for {crop} based on soil test recommendations."
            ),
            "expected_impact": "Supports balanced canopy development without unnecessary fertilizer application.",
        },
        {
            "pillar": "Land Utilization",
            "priority": "Medium" if total_barren_ha > 0 else "Low",
            "action": (
                f"Ground-verify nearby screened low-vegetation candidate parcels ({total_barren_ha:.2f} ha) via soil and water surveys before expansion."
                if total_barren_ha > 0
                else "Focus on maximizing productivity within the currently cultivated field boundary."
            ),
            "expected_impact": "Prevents unverified capital expenditure on unsuitable land while highlighting expansion candidates.",
        },
        {
            "pillar": "Monitoring & Verification",
            "priority": "Normal",
            "action": "Cross-check Sentinel-2 optical NDVI, Sentinel-1 SAR backscatter, and ground foliar scans across successive satellite passes.",
            "expected_impact": "Improves early anomaly detection and reduces single-sensor false alarms.",
        },
    ]
