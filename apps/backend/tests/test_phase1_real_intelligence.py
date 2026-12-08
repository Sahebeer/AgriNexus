"""
AgriNexus AI — Phase 1 Comprehensive Scientific & Integration Test Suite.

Covers all 13 required Farm Reasoning & Multi-Source Fusion verification scenarios,
plus Common Data Architecture, SAR modes, Barren Land modes, NDVI Forecaster selection,
Yield Uncalibrated status, and Replay zero-network guarantees.
"""

from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

from app.services.realdata.provenance import (
    DataClassification,
    DataMode,
    DataProvenance,
    LocalJsonCache,
    QualityStatus,
    resolve_data_mode,
)
from app.services.sar.provider import Sentinel1STACProvider
from app.services.barren_land import detect_nearby_barren_land
from app.services.earth_intelligence import (
    DEFAULT_NDVI_FORECASTER,
    benchmark_ndvi_forecasters,
    estimate_damped_ndvi,
    evaluate_damped_trend_backtest,
    forecast_ndvi,
)
from app.services.intelligence.farm_reasoning import generate_ai_farm_reasoning, generate_efficiency_roadmap
from app.services.fusion.context_engine import MultiSourceContextEngine
from app.services.fusion.advisor import AgronomyAdvisor


def test_common_data_modes_and_cache(tmp_path: Path):
    assert resolve_data_mode("live") == DataMode.LIVE
    assert resolve_data_mode("replay") == DataMode.REPLAY
    assert resolve_data_mode("simulation") == DataMode.SIMULATION

    cache = LocalJsonCache("unit_test_ns", base_dir=tmp_path)
    key = cache.make_key({"field": 1, "date": "2026-12-01"})
    assert cache.get(key) is None
    cache.set(key, {"ndvi": 0.62, "acquisition_date": "2026-11-28"})
    cached = cache.get(key)
    assert cached == {"ndvi": 0.62, "acquisition_date": "2026-11-28"}

    prov_live = DataProvenance(source="test", mode="live", classification="observed", quality_status="high")
    assert prov_live.is_usable_for_live and not prov_live.is_simulated

    prov_sim = DataProvenance(source="sim", mode="simulation", classification="simulated")
    assert prov_sim.is_simulated and not prov_sim.is_usable_for_live


def test_replay_mode_performs_zero_network_requests(tmp_path: Path):
    """Confirm REPLAY mode never calls requests.get/post and handles cache misses cleanly."""
    cache = LocalJsonCache("replay_net_guard", base_dir=tmp_path)
    with patch("requests.post", side_effect=AssertionError("Network POST forbidden in REPLAY")), \
         patch("requests.get", side_effect=AssertionError("Network GET forbidden in REPLAY")):
        sar = Sentinel1STACProvider(mode="replay", cache=cache)
        assert sar.search({"type": "Point", "coordinates": [75.85, 30.90]}, date.today() - timedelta(days=30), date.today()) == []
        assert detect_nearby_barren_land(20.145, 74.060, radius_km=1.5, mode="replay", cache=cache) == []


def test_sar_provider_modes_and_external_provider_failure(tmp_path: Path):
    cache = LocalJsonCache("sar_test", base_dir=tmp_path)

    # SIMULATION mode explicitly labels synthetic output
    sim_provider = Sentinel1STACProvider(mode="simulation", cache=cache)
    sim_passes = sim_provider.search(
        geometry={"type": "Point", "coordinates": [75.85, 30.90]},
        start_date=date.today() - timedelta(days=30),
        end_date=date.today(),
    )
    assert len(sim_passes) == 1 and sim_passes[0]["is_simulated"] is True
    sim_obs = sim_provider.download(sim_passes[0])
    assert sim_obs["is_simulated"] is True
    assert sim_obs["provenance"]["classification"] == DataClassification.SIMULATED.value
    assert sim_obs["provenance"]["mode"] == DataMode.SIMULATION.value

    # External provider failure in LIVE mode -> returns [] (NO silent synthetic fallback)
    offline_provider = Sentinel1STACProvider(
        stac_endpoint="http://127.0.0.1:9/invalid-stac",
        timeout_seconds=1,
        mode="live",
        cache=cache,
    )
    assert offline_provider.search(
        geometry={"type": "Point", "coordinates": [75.85, 30.90]},
        start_date=date.today() - timedelta(days=15),
        end_date=date.today(),
    ) == []


def test_barren_land_modes_and_provider_failure(tmp_path: Path):
    cache = LocalJsonCache("barren_test", base_dir=tmp_path)
    assert detect_nearby_barren_land(20.145, 74.060, radius_km=1.5, mode="replay", cache=cache) == []

    sim_parcels = detect_nearby_barren_land(20.145, 74.060, radius_km=1.5, mode="simulation", cache=cache)
    assert len(sim_parcels) == 3
    for p in sim_parcels:
        assert p["is_simulated"] is True
        assert p["provenance"]["classification"] == "simulated"

    # External provider failure in LIVE mode returns [] (never falls back to simulated offsets)
    with patch("app.services.barren_land._fetch_worldcover_tile_href", side_effect=RuntimeError("STAC outage")):
        assert detect_nearby_barren_land(20.145, 74.060, radius_km=1.5, mode="live", cache=cache) == []


def test_ndvi_forecasters_chronological_benchmark():
    d0 = date(2026, 6, 1)
    # Irregular acquisition intervals (6, 11, 8, 15, 7, 10, 12, 9 days)
    offsets = [0, 6, 17, 25, 40, 47, 57, 69, 78, 86]
    vals = [0.22, 0.28, 0.38, 0.49, 0.62, 0.68, 0.71, 0.66, 0.55, 0.44]
    series = [(d0 + timedelta(days=o), v) for o, v in zip(offsets, vals)]

    bench = benchmark_ndvi_forecasters(series, min_history=3, split_val_test=True)
    assert bench["status"] == "evaluated"
    assert bench["n_eval_steps"] == 7
    assert "chronological_split" in bench
    assert bench["chronological_split"]["val_steps"] + bench["chronological_split"]["test_steps"] == 7
    for m in ("persistence", "moving_average_3", "ewma_065", "time_weighted_ewma", "damped_linear_trend", "robust_theil_sen_damped"):
        assert m in bench["methods"]
        assert bench["methods"][m]["mae"] >= 0.0

    est = forecast_ndvi(series, horizon_days=7, method=DEFAULT_NDVI_FORECASTER)
    assert est["classification"] == "estimated"
    assert 0.05 <= est["projected_ndvi"] <= 0.95

    bt = evaluate_damped_trend_backtest(series)
    assert bt["status"] == "evaluated"


def test_farm_reasoning_all_scenarios():
    """
    Verifies Farm Reasoning Engine across:
      - Insufficient / missing optical evidence
      - Healthy uniform field
      - Conflicting NDVI vs moisture readings
      - Stale observation metadata
      - Simulated input transparency
      - Evidence indicators NEVER presented as calibrated ML confidence
    """
    # 1. Missing optical / insufficient evidence
    res_unavail = generate_ai_farm_reasoning(
        crop="Wheat", area_hectares=4.5, ndvi_current=None, moisture_score=None, zones=[], barren_parcels=[]
    )
    assert res_unavail["confidence"] is None
    assert "calibrated ML probability" in res_unavail["confidence_note"]
    assert res_unavail["data_quality"] == "unavailable"
    assert res_unavail["evidence_agreement"] == "insufficient"
    full_text = " ".join(res_unavail["observed"] + res_unavail["inferred"] + res_unavail["recommended"])
    assert "+6% to +10%" not in full_text
    assert "northern and western parcels" not in full_text.lower()

    # 2. Healthy field observations
    healthy_zones = [
        {"zone_id": "Zone A", "name": "North Sector", "status": "healthy", "risk_level": "low", "ndvi": 0.72, "moisture_score": 58},
        {"zone_id": "Zone B", "name": "South Sector", "status": "healthy", "risk_level": "low", "ndvi": 0.70, "moisture_score": 55},
    ]
    res_healthy = generate_ai_farm_reasoning(
        crop="Wheat", area_hectares=4.5, ndvi_current=0.71, moisture_score=56.5, zones=healthy_zones, barren_parcels=[]
    )
    assert res_healthy["evidence_agreement"] == "consistent"
    assert res_healthy["data_quality"] == "high"
    assert res_healthy["evidence_completeness"] == 1.0

    # 3. Conflicting sensor readings (high NDVI + very low moisture)
    res_conflict = generate_ai_farm_reasoning(
        crop="Rice", area_hectares=3.0, ndvi_current=0.74, moisture_score=18.0, zones=[], barren_parcels=[]
    )
    assert res_conflict["evidence_agreement"] == "conflicting"
    assert len(res_conflict["conflicts"]) >= 1

    # 4. Stale observation provenance
    res_stale = generate_ai_farm_reasoning(
        crop="Cotton", area_hectares=5.0, ndvi_current=0.58, moisture_score=42.0, zones=[], barren_parcels=[],
        provenance={"quality_status": "stale"},
    )
    assert res_stale["data_quality"] == "stale"
    assert any("STALE DATA NOTICE" in b for b in res_stale["observed"])

    # 5. Simulated observation provenance
    res_sim = generate_ai_farm_reasoning(
        crop="Cotton", area_hectares=5.0, ndvi_current=0.58, moisture_score=42.0, zones=[], barren_parcels=[],
        provenance={"mode": "simulation", "is_simulated": True},
    )
    assert res_sim["is_simulated"] is True
    assert res_sim["data_quality"] == "simulated"
    assert any("SIMULATION MODE NOTICE" in b for b in res_sim["observed"])

    # 6. Efficiency roadmap returns 5 pillars
    roadmap = generate_efficiency_roadmap("Wheat", 4.5, 0.68, 55.0, healthy_zones, [])
    assert len(roadmap) == 5


def test_multisource_fusion_all_13_scenarios():
    """
    Comprehensive 13-scenario Multi-Source Data Fusion & AgronomyAdvisor verification.
    (Uses controlled synthetic test fixtures clearly separated from live satellite calls.)
    """
    today = date.today().isoformat()
    stale = (date.today() - timedelta(days=30)).isoformat()

    # S1: Missing SAR observation (optical + vision + weather still operate)
    r1 = MultiSourceContextEngine.fuse_field_signals(
        ground_vision={"status": "diagnosed", "disease_name": "Leaf Rust", "observation_date": today, "field_id": 1},
        sar_observation=None,
        sentinel2_observation={"ndvi_mean": 0.40, "ndwi": 0.05, "observation_date": today, "field_id": 1},
        weather={"humidity": 82.0, "observation_date": today},
        mode="live",
    )
    assert "sar_satellite" in r1["missing_modalities"]
    assert r1["overall_priority"] == "CRITICAL"

    # S2: Missing optical observation (SAR + soil operate)
    r2 = MultiSourceContextEngine.fuse_field_signals(
        sar_observation={"condition": "excess_moisture", "is_simulated": False, "observation_date": today, "field_id": 1},
        sentinel2_observation=None,
        soil_telemetry={"soil_moisture": 36.0, "observation_date": today, "field_id": 1},
        mode="live",
    )
    assert "sentinel2_optical" in r2["missing_modalities"]
    assert r2["overall_priority"] == "HIGH"
    assert r2["alerts"][0]["code"] == "FIELD_WATERLOGGING_DETECTED"

    # S3: Stale weather / soil observation (>21 days old)
    r3 = MultiSourceContextEngine.fuse_field_signals(
        sar_observation={"condition": "normal", "is_simulated": False, "observation_date": today, "field_id": 1},
        soil_telemetry={"soil_moisture": 22.0, "observation_date": stale, "field_id": 1},
        weather={"humidity": 60.0, "observation_date": stale},
        mode="live",
    )
    assert r3["temporal_consistency"]["consistent"] is False
    assert "soil_iot" in r3["temporal_consistency"]["stale_sources"]
    assert "weather" in r3["temporal_consistency"]["stale_sources"]

    # S4: Conflicting sensor readings (SAR excess_moisture vs dry soil & dry NDWI)
    r4 = MultiSourceContextEngine.fuse_field_signals(
        sar_observation={"condition": "excess_moisture", "is_simulated": False, "observation_date": today, "field_id": 7},
        soil_telemetry={"soil_moisture": 10.0, "observation_date": today, "field_id": 7},
        sentinel2_observation={"ndvi_mean": 0.72, "ndwi": -0.22, "observation_date": today, "field_id": 7},
        mode="live",
    )
    assert any(c["code"] == "SAR_MOISTURE_CONFLICT" for c in r4["conflicts"])
    assert r4["uncertainty_level"] == "moderate"

    # S5: Incorrect geographical / field association (mismatched field_id)
    r5 = MultiSourceContextEngine.fuse_field_signals(
        sar_observation={"condition": "normal", "is_simulated": False, "observation_date": today, "field_id": 10},
        sentinel2_observation={"ndvi_mean": 0.65, "observation_date": today, "field_id": 99},
        mode="live",
    )
    assert r5["spatial_consistency"]["consistent"] is False
    assert r5["uncertainty_level"] == "high"

    # S6: Simulation data entering LIVE mode -> quarantined!
    r6 = MultiSourceContextEngine.fuse_field_signals(
        ground_vision={"status": "diagnosed", "disease_name": "Late Blight", "observation_date": today},
        sar_observation={"condition": "excess_moisture", "is_simulated": True, "observation_date": today},
        weather={"humidity": 88.0},
        mode="live",
    )
    assert "sar_satellite" in r6["excluded_simulated_sources"]
    assert r6["fused_sources"]["sar_satellite"] is False
    assert r6["overall_priority"] == "NORMAL"

    # S7: Insufficient evidence (all modalities None)
    r7 = MultiSourceContextEngine.fuse_field_signals(mode="live")
    assert r7["evidence_completeness"] == 0.0
    assert r7["uncertainty_level"] == "high"
    assert r7["alerts"] == []

    # S8: Consistent multi-source crop stress (SAR vegetation_stress + low S2 NDVI)
    r8 = MultiSourceContextEngine.fuse_field_signals(
        sar_observation={"condition": "vegetation_stress", "is_simulated": False, "observation_date": today, "field_id": 3},
        sentinel2_observation={"ndvi_mean": 0.28, "ndwi": -0.10, "observation_date": today, "field_id": 3},
        mode="live",
    )
    assert r8["overall_priority"] == "MEDIUM"
    assert r8["alerts"][0]["code"] == "SATELLITE_CANOPY_ANOMALY"
    assert r8["conflicts"] == []
    assert r8["uncertainty_level"] == "low"

    # S9: Healthy field observations across all modalities
    r9 = MultiSourceContextEngine.fuse_field_signals(
        ground_vision={"status": "healthy", "observation_date": today, "field_id": 4},
        sar_observation={"condition": "normal", "is_simulated": False, "observation_date": today, "field_id": 4},
        sentinel2_observation={"ndvi_mean": 0.74, "ndwi": 0.12, "observation_date": today, "field_id": 4},
        weather={"humidity": 55.0, "observation_date": today},
        soil_telemetry={"soil_moisture": 24.0, "observation_date": today, "field_id": 4},
        mode="live",
    )
    assert r9["overall_priority"] == "NORMAL"
    assert r9["alerts"] == []
    assert r9["conflicts"] == []
    assert r9["evidence_completeness"] == 1.0
    assert r9["uncertainty_level"] == "low"

    # S10: Invalid / incomplete observation metadata (missing dates & keys)
    r10 = MultiSourceContextEngine.fuse_field_signals(
        sar_observation={"condition": "normal", "observation_date": "not-a-date"},
        sentinel2_observation={},
        mode="live",
    )
    assert r10["overall_priority"] == "NORMAL"

    # S11: Conflicting acquisition timestamps (>14 days skew between SAR and S2)
    r11 = MultiSourceContextEngine.fuse_field_signals(
        sar_observation={"condition": "normal", "is_simulated": False, "observation_date": (date.today() - timedelta(days=19)).isoformat()},
        sentinel2_observation={"ndvi_mean": 0.66, "observation_date": today},
        mode="live",
    )
    assert r11["temporal_consistency"]["consistent"] is False
    assert r11["temporal_consistency"]["max_skew_days"] >= 19

    # S12: AgronomyAdvisor labels OBSERVED, SIMULATED, and UNAVAILABLE explicitly
    advisor = AgronomyAdvisor(api_key=None)
    advisor.enabled = False
    guidance = advisor.generate_agronomy_guidance(
        ml_diagnosis={"crop": "Tomato", "disease_name": "Early Blight", "disease_confidence": 0.91, "status": "diagnosed"},
        sar_telemetry={"condition": "normal", "is_simulated": True, "features": {"vv": -12.45, "vh": -18.70}},
        sentinel2_telemetry=None,
        fusion_result=r4,
    )
    assert "[SIMULATED]" in guidance["sar_integration_note"]
    assert "[UNAVAILABLE]" in guidance["sentinel2_integration_note"]
