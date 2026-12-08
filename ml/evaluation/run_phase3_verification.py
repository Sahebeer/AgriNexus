#!/usr/bin/env python3
"""
AgriNexus AI — Phase 3 Reproducible Verification Harness
Verifies and records reproducible metrics for all 6 comparatively mature components
without retraining models or overwriting existing trained checkpoints:
  1. ConvNeXt-Base Plant Disease Classification
  2. Soil RandomForest Crop Recommendation
  3. Real Sentinel-2 Pipeline
  4. Intelligent Crop Calendar
  5. Government Scheme Recommendation
  6. Agricultural Shopping Recommendation

Outputs:
  ml/runs/phase3_verification/phase3_verification_results.json
"""
from __future__ import annotations

import csv
import hashlib
import json
import math
import sys
import time
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List

import joblib
import numpy as np
from PIL import Image
from shapely.geometry import box, mapping
from sklearn.metrics import accuracy_score, precision_recall_fscore_support
from sklearn.model_selection import train_test_split

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "apps" / "backend"
for p in (str(REPO_ROOT), str(BACKEND_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

OUT_DIR = REPO_ROOT / "ml" / "runs" / "phase3_verification"
OUT_DIR.mkdir(parents=True, exist_ok=True)
OUT_PATH = OUT_DIR / "phase3_verification_results.json"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def compute_ece_15bin(probs: np.ndarray, labels: np.ndarray) -> float:
    confs = probs.max(axis=1)
    preds = probs.argmax(axis=1)
    corr = (preds == labels).astype(float)
    bins = np.linspace(0.0, 1.0, 16)
    ece = 0.0
    n = len(labels)
    for i in range(15):
        mask = (confs > bins[i]) & (confs <= bins[i + 1]) if i > 0 else (confs >= bins[i]) & (confs <= bins[i + 1])
        if mask.sum() > 0:
            ece += (mask.sum() / n) * abs(float(corr[mask].mean()) - float(confs[mask].mean()))
    return round(float(ece), 4)


# ─────────────────────────────────────────────────────────────────────────────
# 1. ConvNeXt-Base Plant Disease Classification
# ─────────────────────────────────────────────────────────────────────────────
def verify_convnext() -> Dict[str, Any]:
    import torch
    import torch.nn.functional as F
    import yaml
    from torchvision import transforms as T
    from ml.disease.model import build_model
    from ml.disease.inference import DiseaseInferenceEngine

    t0 = time.time()
    best_path = REPO_ROOT / "models" / "disease" / "best_model.pth"
    gate1_path = REPO_ROOT / "models" / "disease" / "gate1_model.pth"
    mapping_path = REPO_ROOT / "models" / "disease" / "class_mapping.json"
    config_path = REPO_ROOT / "ml" / "disease" / "config.yaml"
    eval_path = REPO_ROOT / "ml" / "runs" / "final_eval_best_clean_disease" / "eval_metrics.json"
    manifest_path = REPO_ROOT / "ml" / "runs" / "clean_split" / "manifest.csv"

    hashes = {
        "best_model.pth": sha256_file(best_path),
        "gate1_model.pth": sha256_file(gate1_path),
        "class_mapping.json": sha256_file(mapping_path),
    }
    eval_recorded = json.loads(eval_path.read_text(encoding="utf-8"))
    cfg = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    ckpt = torch.load(best_path, map_location="cpu", weights_only=False)
    ckpt_meta = {
        k: ckpt.get(k)
        for k in ("epoch", "image_size", "val_acc", "val_macro_f1", "temperature", "num_classes")
        if isinstance(ckpt, dict)
    }

    # Manifest & leakage check
    rows = list(csv.DictReader(manifest_path.open(encoding="utf-8")))
    split_counts = dict(Counter(r["split"] for r in rows))
    source_counts = dict(Counter(r["source"] for r in rows))
    by_split_sha: Dict[str, set] = defaultdict(set)
    by_split_grp: Dict[str, set] = defaultdict(set)
    for r in rows:
        by_split_sha[r["split"]].add(r["sha256"])
        by_split_grp[r["split"]].add(r["group_id"])
    splits = sorted(by_split_sha.keys())
    max_sha_overlap = 0
    max_grp_overlap = 0
    for i in range(len(splits)):
        for j in range(i + 1, len(splits)):
            max_sha_overlap = max(max_sha_overlap, len(by_split_sha[splits[i]] & by_split_sha[splits[j]]))
            max_grp_overlap = max(max_grp_overlap, len(by_split_grp[splits[i]] & by_split_grp[splits[j]]))

    # Inference reproduction on MPS / CPU
    device = torch.device("mps" if hasattr(torch.backends, "mps") and torch.backends.mps.is_available() else "cpu")
    model = build_model(
        backbone=cfg["model"]["backbone"],
        num_classes=int(cfg["model"]["num_classes"]),
        pretrained=False,
        drop_path_rate=float(cfg["model"]["drop_path_rate"]),
        checkpoint_path=str(best_path),
    ).to(device)
    model.eval()
    total_params = sum(p.numel() for p in model.parameters())

    tf = T.Compose([
        T.Resize((384, 384)),
        T.ToTensor(),
        T.Normalize(mean=(0.485, 0.456, 0.406), std=(0.229, 0.224, 0.225)),
    ])
    T_cal = float(cfg["model"]["temperature"])

    def eval_rows(subset: List[Dict[str, str]]) -> Dict[str, Any]:
        y_true, y_pred, raw_ps, cal_ps = [], [], [], []
        batch_x, batch_y = [], []

        def flush():
            if not batch_x:
                return
            x = torch.stack(batch_x).to(device)
            with torch.no_grad():
                logits = 0.5 * (model(x) + model(torch.flip(x, dims=[-1])))
                rp = F.softmax(logits.float(), dim=-1).cpu().numpy()
                cp = F.softmax(logits.float() / T_cal, dim=-1).cpu().numpy()
            y_true.extend(batch_y)
            y_pred.extend(cp.argmax(axis=1).tolist())
            raw_ps.append(rp)
            cal_ps.append(cp)
            batch_x.clear()
            batch_y.clear()

        for r in subset:
            im = Image.open(REPO_ROOT / r["target_rel"]).convert("RGB")
            batch_x.append(tf(im))
            batch_y.append(int(r["class_idx"]))
            if len(batch_x) >= 16:
                flush()
        flush()
        yt = np.array(y_true)
        yp = np.array(y_pred)
        rp = np.concatenate(raw_ps, axis=0)
        cp = np.concatenate(cal_ps, axis=0)
        present = sorted(set(yt.tolist()))
        mp, mr, mf1, _ = precision_recall_fscore_support(yt, yp, labels=present, average="macro", zero_division=0)
        return {
            "n": int(len(yt)),
            "num_present_classes": len(present),
            "accuracy": round(float(accuracy_score(yt, yp)), 4),
            "macro_precision": round(float(mp), 4),
            "macro_recall": round(float(mr), 4),
            "macro_f1": round(float(mf1), 4),
            "raw_ece_15bin": compute_ece_15bin(rp, yt),
            "cal_ece_15bin": compute_ece_15bin(cp, yt),
            "temperature": T_cal,
        }

    # 1) Full field_test (N=233)
    field_test_rows = [r for r in rows if r["split"] == "field_test"]
    repro_field_test = eval_rows(field_test_rows)

    # 2) Deterministic stratified subset of held-out test (up to 10 images per class across all 59 classes)
    rng = np.random.default_rng(42)
    test_by_cls: Dict[int, List[Dict[str, str]]] = defaultdict(list)
    for r in rows:
        if r["split"] == "test":
            test_by_cls[int(r["class_idx"])].append(r)
    strat_test_rows: List[Dict[str, str]] = []
    for cls_idx in sorted(test_by_cls.keys()):
        cls_rows = test_by_cls[cls_idx]
        if len(cls_rows) <= 10:
            strat_test_rows.extend(cls_rows)
        else:
            idxs = rng.choice(len(cls_rows), size=10, replace=False)
            strat_test_rows.extend([cls_rows[int(i)] for i in sorted(idxs)])
    repro_test_stratified = eval_rows(strat_test_rows)

    # 3) OOD sample images evaluation via DiseaseInferenceEngine
    engine = DiseaseInferenceEngine(
        checkpoint_path=str(best_path),
        gate1_checkpoint_path=str(gate1_path),
        config_path=str(config_path),
        class_mapping_path=str(mapping_path),
        device=str(device),
    )
    sample_dir = REPO_ROOT / "sample images"
    ood_records = []
    for p in sorted(sample_dir.iterdir()):
        if p.suffix.lower() not in {".jpg", ".jpeg", ".png", ".webp"}:
            continue
        im = Image.open(p).convert("RGB")
        res = engine.predict(im)
        ood_records.append({
            "file": p.name,
            "is_ood": res.get("is_ood"),
            "rejection_reason": res.get("rejection_reason"),
            "class_name": res.get("class_name"),
            "confidence": res.get("confidence"),
            "energy_score": res.get("energy_score"),
            "entropy_bits": res.get("entropy_bits"),
            "inference_ms": res.get("inference_ms"),
        })

    return {
        "device": str(device),
        "total_parameters": total_params,
        "sha256": hashes,
        "deployed_matches_eval_sha256": hashes["best_model.pth"] == eval_recorded["best_model_sha256"],
        "checkpoint_metadata": ckpt_meta,
        "production_config": {
            "backbone": cfg["model"]["backbone"],
            "image_size": cfg["model"]["image_size"],
            "num_classes": cfg["model"]["num_classes"],
            "temperature": cfg["model"]["temperature"],
            "tta_mode": cfg["model"]["tta_mode"],
            "gate1_enabled": cfg["ood"]["gate1_enabled"],
            "energy_threshold": cfg["ood"]["energy_threshold"],
            "entropy_threshold_bits": cfg["ood"]["entropy_threshold_bits"],
            "confidence_threshold": cfg["ood"]["confidence_threshold"],
        },
        "manifest_audit": {
            "total_images": len(rows),
            "splits": split_counts,
            "sources": source_counts,
            "cross_split_sha256_overlap": max_sha_overlap,
            "cross_split_group_overlap": max_grp_overlap,
        },
        "recorded_eval_metrics": {
            "stage3_test": {
                k: eval_recorded["stage3_test"][k]
                for k in ("n", "acc", "macro_p", "macro_r", "macro_f1", "raw_ece", "cal_ece", "temperature", "lab_summary", "field_summary")
            },
            "stage3_field_test": {
                k: eval_recorded["stage3_field_test"][k]
                for k in ("n", "acc", "macro_p", "macro_r", "macro_f1", "raw_ece", "cal_ece", "temperature")
            },
            "gate1_val_calibration": eval_recorded["gate1_val_calibration"],
        },
        "reproduced_field_test_full": repro_field_test,
        "reproduced_test_stratified_10_per_class": repro_test_stratified,
        "ood_sample_images_check": {
            "n_images": len(ood_records),
            "gate1_enabled_runtime": engine.gate1_enabled,
            "n_rejected_ood": sum(1 for r in ood_records if r["is_ood"]),
            "records": ood_records,
        },
        "elapsed_s": round(time.time() - t0, 2),
    }


# ─────────────────────────────────────────────────────────────────────────────
# 2. Soil RandomForest Crop Recommendation
# ─────────────────────────────────────────────────────────────────────────────
def verify_soil_rf() -> Dict[str, Any]:
    from app.schemas.soil import SoilPredictionRequest
    from app.services.soil_model import FEATURE_NAMES, GATE_FEATURE_NAMES, MAHALANOBIS_THRESHOLD
    from app.services.soil_predictor import predict_soil

    csv_path = REPO_ROOT / "datasets" / "soil recommendation" / "Crop_recommendation.csv"
    deployed_path = BACKEND_DIR / "app" / "services" / "artifacts" / "soil_crop_classifier.joblib"
    report_path = BACKEND_DIR / "app" / "services" / "artifacts" / "soil_crop_classifier.report.json"
    candidate_path = REPO_ROOT / "models" / "candidates" / "soil_rf_20261207" / "soil_crop_classifier.joblib"

    rows = list(csv.DictReader(csv_path.open(encoding="utf-8")))
    class_counts = dict(Counter(r["label"].strip().lower() for r in rows))
    X = np.array([[float(r[c]) for c in FEATURE_NAMES] for r in rows], dtype=float)
    y = np.array([r["label"].strip().lower() for r in rows])

    X_train, X_temp, y_train, y_temp = train_test_split(X, y, test_size=0.30, random_state=42, stratify=y)
    X_val, X_test, y_val, y_test = train_test_split(X_temp, y_temp, test_size=0.50, random_state=42, stratify=y_temp)

    deployed = joblib.load(deployed_path)
    clf = deployed["model"]
    classes = [str(c).lower() for c in deployed["classes"]]
    class_to_idx = {c: i for i, c in enumerate(classes)}

    def eval_split(X_s: np.ndarray, y_s: np.ndarray) -> Dict[str, Any]:
        probs = clf.predict_proba(X_s)
        preds = [classes[i] for i in probs.argmax(axis=1)]
        y_idx = np.array([class_to_idx[c] for c in y_s])
        p, r, f1, _ = precision_recall_fscore_support(y_s, preds, average="macro", zero_division=0)
        top3_idx = np.argsort(probs, axis=1)[:, -3:]
        top3_acc = float(np.mean([y_s[i] in [classes[j] for j in top3_idx[i]] for i in range(len(y_s))]))
        return {
            "n": int(len(y_s)),
            "accuracy": round(float(accuracy_score(y_s, preds)), 6),
            "macro_precision": round(float(p), 6),
            "macro_recall": round(float(r), 6),
            "macro_f1": round(float(f1), 6),
            "top_3_accuracy": round(top3_acc, 6),
            "ece_15bin": compute_ece_15bin(probs, y_idx),
        }

    # OOD scenarios through predict_soil()
    ood_scenarios = [
        ("in_distribution_rice", SoilPredictionRequest(crop="rice", texture="Loamy", nitrogen=90, phosphorus=42, potassium=43, ph=6.5, moisture=45, temperature=24.0, humidity=82.0, rainfall=220.0)),
        ("missing_weather_safe_defaults", SoilPredictionRequest(crop="rice", texture="Loamy", nitrogen=90, phosphorus=42, potassium=43, ph=6.5, moisture=45)),
        ("extreme_hard_ood", SoilPredictionRequest(crop="rice", texture="Loamy", nitrogen=450, phosphorus=250, potassium=350, ph=11.0, moisture=95, temperature=25.0, humidity=80.0, rainfall=200.0)),
        ("mahalanobis_soft_ood", SoilPredictionRequest(crop="rice", texture="Loamy", nitrogen=280, phosphorus=190, potassium=280, ph=3.6, moisture=15, temperature=25.0, humidity=10.0, rainfall=50.0)),
    ]
    ood_results = {}
    for name, req in ood_scenarios:
        resp = predict_soil(req)
        ood_results[name] = {
            "predicted_crop": resp.predicted_crop,
            "classifier_confidence": resp.classifier_confidence,
            "classifier_status": resp.classifier_status,
            "ood_distance": round(float(resp.ood_distance), 4),
            "ood_reason": resp.ood_reason,
            "weather_source": resp.weather_source,
        }

    rep = json.loads(report_path.read_text(encoding="utf-8"))
    return {
        "deployed_sha256": sha256_file(deployed_path),
        "candidate_sha256": sha256_file(candidate_path) if candidate_path.is_file() else None,
        "deployed_equals_candidate": sha256_file(deployed_path) == sha256_file(candidate_path) if candidate_path.is_file() else False,
        "model_version": deployed.get("model_version"),
        "hyperparameters": {
            "n_estimators": clf.n_estimators,
            "max_depth": clf.max_depth,
            "min_samples_leaf": clf.min_samples_leaf,
            "random_state": clf.random_state,
        },
        "dataset_audit": {
            "rows": len(rows),
            "classes": len(class_counts),
            "min_per_class": min(class_counts.values()),
            "max_per_class": max(class_counts.values()),
            "npk_integer_fraction": {
                c: round(float(np.mean(X[:, i] == np.round(X[:, i]))), 4)
                for i, c in enumerate(("N", "P", "K"))
            },
            "provenance_classification": "Augmented / Derived Benchmark Dataset (Atharva Ingle Kaggle Crop_recommendation.csv, Apache-2.0)",
        },
        "mahalanobis_gate": {
            "gate_features": list(GATE_FEATURE_NAMES),
            "df": len(GATE_FEATURE_NAMES),
            "threshold_chi2_099": MAHALANOBIS_THRESHOLD,
            "ungated_features": [f for f in FEATURE_NAMES if f not in GATE_FEATURE_NAMES],
        },
        "reported_metrics": {
            "val": {k: v for k, v in rep["metrics"]["validation"].items() if k != "confusion_matrix"},
            "test": {k: v for k, v in rep["metrics"]["test"].items() if k != "confusion_matrix"},
        },
        "reproduced_metrics": {
            "val": eval_split(X_val, y_val),
            "test": eval_split(X_test, y_test),
        },
        "ood_scenario_checks": ood_results,
    }


# ─────────────────────────────────────────────────────────────────────────────
# 3. Real Sentinel-2 Pipeline
# ─────────────────────────────────────────────────────────────────────────────
def verify_sentinel2() -> Dict[str, Any]:
    import rasterio
    from rasterio.enums import Resampling
    from rasterio.features import geometry_mask
    from rasterio.windows import bounds as window_bounds, from_bounds as window_from_bounds
    from pyproj import Transformer
    from shapely.ops import transform as shp_transform

    from app.services.realdata.sentinel2 import (
        SCL_INVALID_CLASSES,
        _asset,
        compute_indices,
        effective_offset,
        process_scene,
        scl_valid_mask,
        search_stac,
        select_scenes,
        to_reflectance,
    )

    # Pure math reference verification
    red = np.array([0.08, 0.15, 0.25, 0.05], dtype=np.float32)
    nir = np.array([0.42, 0.35, 0.25, 0.02], dtype=np.float32)
    green = np.array([0.10, 0.14, 0.20, 0.09], dtype=np.float32)
    blue = np.array([0.05, 0.09, 0.15, 0.04], dtype=np.float32)

    got = compute_indices(red, nir, green, blue)
    ref_ndvi = np.clip((nir - red) / (nir + red), -1.0, 1.0)
    ref_ndwi = np.clip((green - nir) / (green + nir), -1.0, 1.0)
    ref_savi = np.clip(((nir - red) / (nir + red + 0.5)) * 1.5, -1.5, 1.5)
    ref_evi = np.clip(2.5 * (nir - red) / (nir + 6.0 * red - 7.5 * blue + 1.0), -1.0, 1.0)

    math_max_abs_err = {
        "ndvi": float(np.max(np.abs(got["ndvi"] - ref_ndvi))),
        "ndwi": float(np.max(np.abs(got["ndwi"] - ref_ndwi))),
        "savi": float(np.max(np.abs(got["savi"] - ref_savi))),
        "evi": float(np.max(np.abs(got["evi"] - ref_evi))),
    }
    boa_guard_ok = (
        effective_offset({"earthsearch:boa_offset_applied": True}, -0.1) == 0.0
        and effective_offset({"earthsearch:boa_offset_applied": False}, -0.1) == -0.1
    )

    # Live STAC + independent COG pixel recomputation on Ludhiana Irrigated Cropland
    field = box(75.7835, 30.8235, 75.7865, 30.8265)
    end = date.today()
    start = end - timedelta(days=90)
    t0 = time.time()
    feats = search_stac(field, start, end)
    chosen = select_scenes(feats, field, max_scenes=5)
    latest = chosen[-1]
    feat = latest["feature"]
    pipe_res = process_scene(feat, field)
    elapsed = round(time.time() - t0, 2)

    # Independent pixel-level recomputation directly from COG hrefs
    red_href, red_scale, red_off, red_nd = _asset(feat, "red")
    with rasterio.open(red_href) as src:
        crs = src.crs
        to_utm = Transformer.from_crs("EPSG:4326", crs, always_xy=True).transform
        field_utm = shp_transform(to_utm, field)
        minx, miny, maxx, maxy = field_utm.buffer(20).bounds
        win = window_from_bounds(minx, miny, maxx, maxy, transform=src.transform).round_offsets().round_lengths()
        win_tf = src.window_transform(win)
        hw = (int(win.height), int(win.width))
        minx, miny, maxx, maxy = window_bounds(win, src.transform)

    fmask = geometry_mask([mapping(field_utm)], out_shape=hw, transform=win_tf, invert=True)
    bands_raw = {}
    for b in ("red", "nir", "green", "blue"):
        href, scale, off, nd = _asset(feat, b)
        with rasterio.open(href) as src:
            w = window_from_bounds(minx, miny, maxx, maxy, transform=src.transform)
            dn = src.read(1, window=w, out_shape=hw, boundless=True, fill_value=0, resampling=Resampling.nearest)
        bands_raw[b] = to_reflectance(dn, scale, off, nd)
    with rasterio.open(feat["assets"]["scl"]["href"]) as src:
        w = window_from_bounds(minx, miny, maxx, maxy, transform=src.transform)
        scl = src.read(1, window=w, out_shape=hw, boundless=True, fill_value=0, resampling=Resampling.nearest)

    valid = scl_valid_mask(scl) & np.isfinite(bands_raw["red"]) & np.isfinite(bands_raw["nir"]) & np.isfinite(bands_raw["green"]) & np.isfinite(bands_raw["blue"]) & (bands_raw["red"] > 0) & (bands_raw["nir"] > 0)
    use = fmask & valid
    r_v, n_v, g_v, b_v = bands_raw["red"][use], bands_raw["nir"][use], bands_raw["green"][use], bands_raw["blue"][use]
    indep_means = {
        "ndvi": round(float(np.clip((n_v - r_v) / (n_v + r_v), -1, 1).mean()), 4),
        "ndwi": round(float(np.clip((g_v - n_v) / (g_v + n_v), -1, 1).mean()), 4),
        "savi": round(float(np.clip(((n_v - r_v) / (n_v + r_v + 0.5)) * 1.5, -1.5, 1.5).mean()), 4),
        "evi": round(float(np.clip(2.5 * (n_v - r_v) / (n_v + 6.0 * r_v - 7.5 * b_v + 1.0), -1, 1).mean()), 4),
    }

    return {
        "pure_math_max_abs_err": math_max_abs_err,
        "boa_offset_guard_verified": boa_guard_ok,
        "scl_invalid_classes": list(SCL_INVALID_CLASSES),
        "live_stac_verification": {
            "site": "Ludhiana Irrigated Cropland (Punjab, ~10 ha)",
            "features_found_90d": len(feats),
            "scenes_selected": len(chosen),
            "scene_id": feat["id"],
            "acquisition_date": latest["date"].isoformat(),
            "scene_cloud_pct": latest["cloud"],
            "boa_offset_applied": feat["properties"].get("earthsearch:boa_offset_applied"),
            "crs": str(crs),
            "pipeline_result": pipe_res,
            "independent_recomputation": indep_means,
            "exact_match": (
                pipe_res["ndvi"]["mean"] == indep_means["ndvi"]
                and pipe_res["ndwi_mean"] == indep_means["ndwi"]
                and pipe_res["savi_mean"] == indep_means["savi"]
                and pipe_res["evi_mean"] == indep_means["evi"]
            ),
            "elapsed_s": elapsed,
        },
    }


# ─────────────────────────────────────────────────────────────────────────────
# 4. Intelligent Crop Calendar
# ─────────────────────────────────────────────────────────────────────────────
def verify_crop_calendar() -> Dict[str, Any]:
    from app.services.calendar_gen import (
        CROP_SCHEDULES,
        CROP_SCHEDULE_METADATA,
        generate_calendar_events,
        get_schedule_metadata,
    )

    scenarios = [
        ("Rice", date(2026, 6, 15)),
        ("Wheat", date(2026, 11, 10)),
        ("Cotton", date(2026, 5, 20)),
        ("Tomato", date(2026, 9, 1)),
        ("Potato", date(2026, 10, 20)),
        ("maize", date(2026, 6, 25)),        # alias -> Corn
        ("Apple", date(2024, 2, 29)),        # leap-year date check
        ("Quinoa", date(2026, 7, 1)),        # fallback schedule
    ]
    results = []
    for crop, sow in scenarios:
        evs = generate_calendar_events(crop, sow)
        meta = get_schedule_metadata(crop)
        das_list = [e["das"] for e in evs]
        dates_ok = all(e["scheduled_date"] == sow + timedelta(days=e["das"]) for e in evs)
        sorted_ok = das_list == sorted(das_list)
        results.append({
            "input_crop": crop,
            "resolved_crop": meta["crop"],
            "is_fallback": meta["is_fallback"],
            "sow_date": sow.isoformat(),
            "event_count": len(evs),
            "min_das": min(das_list),
            "max_das": max(das_list),
            "chronological_ok": sorted_ok,
            "date_arithmetic_ok": dates_ok,
            "season": meta["season"],
            "source_reference": meta["source_reference"],
        })

    return {
        "curated_crop_count": len(CROP_SCHEDULES),
        "metadata_coverage_count": len(CROP_SCHEDULE_METADATA),
        "all_curated_have_metadata": set(CROP_SCHEDULES.keys()) == set(CROP_SCHEDULE_METADATA.keys()),
        "scenario_results": results,
        "all_passed": all(r["chronological_ok"] and r["date_arithmetic_ok"] for r in results),
    }


# ─────────────────────────────────────────────────────────────────────────────
# 5. Government Scheme Recommendation
# ─────────────────────────────────────────────────────────────────────────────
def verify_schemes() -> Dict[str, Any]:
    from app.services.schemes import SCHEMES_DATABASE, SCHEMES_LAST_VERIFIED, get_recommended_schemes

    profiles = [
        ("punjab_small_rice_wheat", "Punjab", 1.5, ["Rice", "Wheat"]),
        ("punjab_large_rice_wheat", "Punjab", 6.0, ["Rice", "Wheat"]),
        ("maharashtra_cotton_sugarcane", "Maharashtra", 2.5, ["Cotton", "Sugarcane"]),
        ("hp_apple_orchard", "Himachal Pradesh", 1.5, ["Apple"]),
        ("ambiguous_empty_profile", "", 1.0, []),
    ]
    profile_results = {}
    for name, st, sz, crops in profiles:
        recs = get_recommended_schemes(st, sz, crops)
        profile_results[name] = {
            "count": len(recs),
            "scheme_ids": [r["id"] for r in recs],
            "all_marked_potentially_eligible": all(r["eligibility_status"] == "potentially_eligible" for r in recs),
            "all_have_disclaimer": all(bool(r["disclaimer"]) for r in recs),
            "all_have_last_verified": all(r["last_verified"] == SCHEMES_LAST_VERIFIED for r in recs),
        }

    # Verify negative farm size rejected
    neg_rejected = False
    try:
        get_recommended_schemes("Punjab", -1.0, ["Wheat"])
    except ValueError:
        neg_rejected = True

    return {
        "total_schemes": len(SCHEMES_DATABASE),
        "national_schemes": sum(1 for s in SCHEMES_DATABASE if s.get("scope") == "National"),
        "state_schemes": sum(1 for s in SCHEMES_DATABASE if s.get("scope") == "State"),
        "last_verified": SCHEMES_LAST_VERIFIED,
        "negative_farm_size_rejected": neg_rejected,
        "profile_results": profile_results,
    }


# ─────────────────────────────────────────────────────────────────────────────
# 6. Agricultural Shopping Recommendation
# ─────────────────────────────────────────────────────────────────────────────
def verify_shopping() -> Dict[str, Any]:
    from app.services.shopping import CROP_RECIPES, PRICE_REFERENCE_DATE, generate_shopping_list

    scenarios = [
        ("Wheat", 1.0, "Clayey", "Rabi"),
        ("Wheat", 2.5, "Clayey", "Rabi"),
        ("Rice", 0.5, "Sandy", "Kharif"),
        ("maize", 3.0, "Peaty", "Kharif"),
        ("Quinoa", 2.0, "", ""),
    ]
    results = []
    for crop, size, soil, season in scenarios:
        res = generate_shopping_list(crop, size, soil, season)
        item_cost_ok = all(
            abs(i["total_cost"] - round(i["quantity"] * i["unit_cost"], 2)) < 1e-6
            for i in res["items"]
        )
        total_ok = abs(res["estimated_total_cost"] - round(sum(i["total_cost"] for i in res["items"]), 2)) < 1e-6
        results.append({
            "input": {"crop": crop, "farm_size": size, "soil_type": soil, "season": season},
            "resolved_crop": res["crop"],
            "is_fallback_recipe": res["is_fallback_recipe"],
            "item_count": len(res["items"]),
            "estimated_total_cost_inr": res["estimated_total_cost"],
            "price_basis": res["price_basis"],
            "price_reference_date": res["price_reference_date"],
            "item_cost_formula_ok": item_cost_ok,
            "sum_total_ok": total_ok,
        })

    # Invalid input handling
    invalid_cases = [
        ("zero_size", lambda: generate_shopping_list("Wheat", 0.0)),
        ("negative_size", lambda: generate_shopping_list("Wheat", -2.0)),
        ("nan_size", lambda: generate_shopping_list("Wheat", float("nan"))),
        ("inf_size", lambda: generate_shopping_list("Wheat", float("inf"))),
        ("empty_crop", lambda: generate_shopping_list("   ", 1.0)),
    ]
    invalid_rejected = {}
    for name, fn in invalid_cases:
        try:
            fn()
            invalid_rejected[name] = False
        except ValueError:
            invalid_rejected[name] = True

    return {
        "curated_recipe_count": len(CROP_RECIPES),
        "price_reference_date": PRICE_REFERENCE_DATE,
        "scenario_results": results,
        "invalid_input_rejected": invalid_rejected,
        "all_passed": all(r["item_cost_formula_ok"] and r["sum_total_ok"] for r in results) and all(invalid_rejected.values()),
    }


def main() -> None:
    t0 = time.time()
    report = {
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "phase": "Phase 3 — Existing Model and Curated Intelligence Verification",
        "components": {
            "1_convnext_plant_disease": verify_convnext(),
            "2_soil_random_forest": verify_soil_rf(),
            "3_real_sentinel2_pipeline": verify_sentinel2(),
            "4_intelligent_crop_calendar": verify_crop_calendar(),
            "5_government_scheme_recommendation": verify_schemes(),
            "6_agricultural_shopping_recommendation": verify_shopping(),
        },
        "total_elapsed_s": round(time.time() - t0, 2),
    }
    OUT_PATH.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"Phase 3 verification complete in {report['total_elapsed_s']}s -> {OUT_PATH}")


if __name__ == "__main__":
    main()
