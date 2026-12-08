"""
Automated verification tests for AgriNexus AI — Phase 3:
Existing Model & Curated Intelligence Verification.
"""
from datetime import date, timedelta
import math
from pathlib import Path

import numpy as np
import pytest

from app.schemas.soil import SoilPredictionRequest
from app.services.calendar_gen import (
    CROP_SCHEDULES,
    CROP_SCHEDULE_METADATA,
    generate_calendar_events,
    get_schedule_metadata,
)
from app.services.realdata.sentinel2 import (
    compute_indices,
    effective_offset,
    scl_valid_mask,
    to_reflectance,
    zonal_stats,
)
from app.services.schemes import SCHEMES_DATABASE, SCHEMES_LAST_VERIFIED, get_recommended_schemes
from app.services.shopping import (
    CROP_RECIPES,
    DISCRETE_EQUIPMENT_UNITS,
    PRICE_REFERENCE_DATE,
    generate_shopping_list,
)
from app.services.soil_model import FEATURE_NAMES, GATE_FEATURE_NAMES, MAHALANOBIS_THRESHOLD, load_soil_model
from app.services.soil_predictor import predict_soil


# ── 1. Soil RandomForest & Mahalanobis OOD ───────────────────────────────────

def test_soil_model_contract_and_ood():
    art = load_soil_model()
    assert art["artifact_type"] == "soil_crop_classifier"
    assert tuple(art["feature_names"]) == FEATURE_NAMES
    assert tuple(art["gate_feature_names"]) == GATE_FEATURE_NAMES
    assert abs(float(art["mahalanobis_threshold"]) - MAHALANOBIS_THRESHOLD) < 1e-4

    in_dist = predict_soil(
        SoilPredictionRequest(
            crop="rice", texture="Loamy", nitrogen=90, phosphorus=42, potassium=43,
            ph=6.5, moisture=45, temperature=24.0, humidity=82.0, rainfall=220.0,
        )
    )
    assert in_dist.predicted_crop.lower() == "rice"
    assert in_dist.classifier_status == "confident"
    assert in_dist.weather_source == "manual_inputs"

    missing_weather = predict_soil(
        SoilPredictionRequest(crop="rice", texture="Loamy", nitrogen=90, phosphorus=42, potassium=43, ph=6.5, moisture=45)
    )
    assert missing_weather.weather_source == "safe_defaults"
    assert "safe defaults" in (missing_weather.ood_reason or "").lower()

    hard_ood = predict_soil(
        SoilPredictionRequest(
            crop="rice", texture="Loamy", nitrogen=450, phosphorus=250, potassium=350,
            ph=11.0, moisture=95, temperature=25.0, humidity=80.0, rainfall=200.0,
        )
    )
    assert hard_ood.classifier_status == "hard_ood"
    assert hard_ood.ood_distance > MAHALANOBIS_THRESHOLD


# ── 2. Real Sentinel-2 Pure-Math & BOA Offset Guard ──────────────────────────

def test_sentinel2_indices_and_boa_offset_guard():
    dn = np.array([[0, 1000, 2000]], dtype=np.uint16)
    refl = to_reflectance(dn, scale=0.0001, offset=0.0, nodata=0)
    assert np.isnan(refl[0, 0])
    assert abs(float(refl[0, 1]) - 0.1) < 1e-6

    assert effective_offset({"earthsearch:boa_offset_applied": True}, -0.1) == 0.0
    assert effective_offset({"earthsearch:boa_offset_applied": False}, -0.1) == -0.1

    red = np.array([0.10], dtype=np.float32)
    nir = np.array([0.40], dtype=np.float32)
    green = np.array([0.12], dtype=np.float32)
    blue = np.array([0.05], dtype=np.float32)
    idx = compute_indices(red, nir, green, blue)
    assert abs(float(idx["ndvi"][0]) - 0.6) < 1e-5
    assert abs(float(idx["ndwi"][0]) - ((0.12 - 0.40) / (0.12 + 0.40))) < 1e-5
    assert abs(float(idx["savi"][0]) - (((0.40 - 0.10) / (0.40 + 0.10 + 0.5)) * 1.5)) < 1e-5
    assert abs(float(idx["evi"][0]) - (2.5 * (0.40 - 0.10) / (0.40 + 0.60 - 0.375 + 1.0))) < 1e-5

    scl = np.array([0, 3, 4, 5, 8, 9, 10, 11])
    mask = scl_valid_mask(scl)
    assert mask.tolist() == [False, False, True, True, False, False, False, False]


# ── 3. Intelligent Crop Calendar ─────────────────────────────────────────────

def test_crop_calendar_schedules_and_metadata():
    assert set(CROP_SCHEDULES.keys()) == set(CROP_SCHEDULE_METADATA.keys())

    sow = date(2026, 11, 10)
    wheat_events = generate_calendar_events("wheat", sow)
    assert len(wheat_events) == len(CROP_SCHEDULES["Wheat"])
    assert any(e["das"] == 21 and "CRI" in e["title"] for e in wheat_events)
    assert all(e["scheduled_date"] == sow + timedelta(days=e["das"]) for e in wheat_events)

    maize_meta = get_schedule_metadata("Maize")
    assert maize_meta["crop"] == "Corn" and maize_meta["is_fallback"] is False

    fallback_meta = get_schedule_metadata("Quinoa")
    assert fallback_meta["is_fallback"] is True
    assert fallback_meta["recommendation_type"] == "generic_fallback"

    fallback_events = generate_calendar_events("Quinoa", sow)
    assert all(e["is_fallback"] is True for e in fallback_events)
    assert all(e["recommendation_type"] == "generic_fallback" for e in fallback_events)
    assert all("Generic Fallback Recommendation" in e["description"] for e in fallback_events)


# ── 4. Government Scheme Recommendation ──────────────────────────────────────

def test_schemes_updated_rules_and_disclaimers():
    by_id = {s["id"]: s for s in SCHEMES_DATABASE}
    assert "₹2 Lakh" in by_id["kcc"]["benefits"]
    assert "₹31,500" in by_id["pkvy_organic"]["benefits"]
    assert "₹8,267" in by_id["cotton_msp_cci"]["benefits"]
    assert "₹365" in by_id["sugarcane_frp"]["benefits"]

    small_pb = get_recommended_schemes("Punjab", 1.5, ["Rice", "Wheat"])
    small_ids = {s["id"] for s in small_pb}
    assert {"pm_kisan", "pm_kisan_maan_dhan", "kcc", "smam_punjab"}.issubset(small_ids)
    assert all(s["eligibility_status"] == "potentially_eligible" for s in small_pb)
    assert all(s["last_verified"] == SCHEMES_LAST_VERIFIED for s in small_pb)
    assert all("not official approval" in s["disclaimer"].lower() for s in small_pb)

    large_pb = get_recommended_schemes("Punjab", 6.0, ["Rice", "Wheat"])
    large_ids = {s["id"] for s in large_pb}
    assert "pm_kisan_maan_dhan" not in large_ids
    assert "pkvy_organic" not in large_ids
    assert "pm_kisan" in large_ids

    with pytest.raises(ValueError):
        get_recommended_schemes("Punjab", -1.0, ["Wheat"])


# ── 5. Agricultural Shopping Recommendation ──────────────────────────────────

def test_shopping_scaling_estimates_and_validation():
    s1 = generate_shopping_list("Wheat", 1.0, "Clayey", "Rabi")
    s2 = generate_shopping_list("Wheat", 2.5, "Clay", "Rabi")
    s_half = generate_shopping_list("Rice", 0.5, "Sandy", "Kharif")
    assert s1["crop"] == "Wheat" and s1["soil_type"] == "Clay"
    assert s1["recommendation_type"] == "curated_crop_recipe"
    assert s1["fallback_notice"] is None
    assert s1["price_basis"] == "approximate_inr_estimate"
    assert s1["price_reference_date"] == PRICE_REFERENCE_DATE
    assert "not live commercial quotes" in s1["price_disclaimer"].lower()
    assert len(s1["items"]) == len(s2["items"])
    assert abs(s2["estimated_total_cost"] - round(sum(i["total_cost"] for i in s2["items"]), 2)) < 1e-6

    # Discrete equipment units must be whole integers (>= 1), while consumables keep fractional scaling
    for result in (s2, s_half):
        for item in result["items"]:
            if item["unit"].lower() in DISCRETE_EQUIPMENT_UNITS:
                assert item["quantity"] >= 1
                assert item["quantity"] == int(item["quantity"])
    # Verify divisible consumables retain fractional precision (e.g. Rice 0.5 ha -> Tricyclazole 0.3 kg, Cartap 0.25 kg)
    half_by_name = {i["name"]: i for i in s_half["items"]}
    assert half_by_name["Tricyclazole 75WP (Blast)"]["quantity"] == 0.3
    assert half_by_name["Cartap Hydrochloride 50SP"]["quantity"] == 0.25
    assert half_by_name["Paddy Transplanter (Hire)"]["quantity"] == 1.0

    # Unsupported crop must be explicitly labeled as a generic fallback recommendation
    fb = generate_shopping_list("Quinoa", 0.5)
    assert fb["is_fallback_recipe"] is True
    assert fb["recommendation_type"] == "generic_fallback"
    assert "Generic Fallback" in fb["name"]
    assert fb["fallback_notice"] and "generic fallback" in fb["fallback_notice"].lower()
    assert all("generic fallback" in i["notes"].lower() for i in fb["items"])
    fb_by_name = {i["name"]: i for i in fb["items"]}
    assert fb_by_name["Knapsack Sprayer (16L)"]["quantity"] == 1.0
    assert fb_by_name["Tractor Ploughing (Hire)"]["quantity"] == 1.0

    for bad_size in (0, -1.5, float("nan"), float("inf")):
        with pytest.raises(ValueError):
            generate_shopping_list("Wheat", bad_size)

    with pytest.raises(ValueError):
        generate_shopping_list("   ", 1.0)
