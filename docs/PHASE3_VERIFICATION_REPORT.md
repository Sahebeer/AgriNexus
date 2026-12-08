# AgriNexus AI — Phase 3: Existing Model & Curated Intelligence Verification Report

**Date:** 2026-12-08  
**Objective:** Preserve working implementations, verify existing metrics against actual artifacts, improve data provenance and accuracy of curated knowledge, and produce reproducible academic documentation without unnecessary retraining or redevelopment.

**Supporting Reproducible Artifacts:**
- Reproducible Verification Script: [run_phase3_verification.py](file:///Users/sahebjotsb/Downloads/AgriNexus-main-2/ml/evaluation/run_phase3_verification.py)
- Raw Verification Output (JSON): [phase3_verification_results.json](file:///Users/sahebjotsb/Downloads/AgriNexus-main-2/ml/runs/phase3_verification/phase3_verification_results.json)
- Automated Unit & Contract Tests: [test_phase3_verification.py](file:///Users/sahebjotsb/Downloads/AgriNexus-main-2/apps/backend/tests/test_phase3_verification.py) (`5 passed` in `1.87 s`; full application regression testing deferred until Phases 1–3 complete)

---

## Executive Summary

| # | Component | Verification Status | Preserved / Updated | Key Verified Finding |
|---|---|---|---|---|
| 1 | **ConvNeXt-Base Plant Disease** | Verified & Reproduced (MPS) | Model & config preserved untouched | Deployed checkpoint SHA-256 matches `iter2_clean_384_progft`; `field_test` reproduced (`68.24%` on `N=233` vs recorded `69.26%` on `N=231`); stratified `test` reproduced (`94.84%` Acc, `94.75%` Macro F1 on `N=581`); Gate-1 MobileNetV3 remains disabled (`0.0%` real-leaf acceptance at `0.80`). |
| 2 | **Soil RandomForest Crop Rec.** | Verified & Reproduced (Exact) | Deployed `.joblib` preserved untouched | Deployed `soil-crop-rf-v1` (`8efc28b2...`) matches `report.json` to 6 decimals (`99.09%` val / `100.0%` test); distinct from unpromoted candidate (`eb104f08...`); dataset classified as **augmented/derived benchmark** (not raw field surveys). |
| 3 | **Real Sentinel-2 Pipeline** | Verified Live (STAC + COG) | Preserved; reused across modules | `0.0` max error vs independent formulas for NDVI/NDWI/EVI/SAVI; live Ludhiana scene (`S2B_43REQ_20261207_0_L2A`) independently recomputed to exact match (`NDVI=0.2951`, `100%` valid pixels). |
| 4 | **Intelligent Crop Calendar** | Verified + Provenance Added | DAS architecture preserved | Added ICAR/SAU source references, seasonal/regional metadata (`13/13` crops), alias lookup, and explicit `[Generic Fallback Recommendation]` labeling for unsupported crops; `8/8` scenarios passed. |
| 5 | **Government Scheme Engine** | Verified + 2026–27 Updates | Deterministic engine preserved | Updated 4 outdated figures (KCC `₹2L`, PKVY `₹31,500/ha`, Cotton MSP `₹8,267/₹8,667`, Sugarcane FRP `₹365/qtl`), added `last_verified`, statutory `additional_conditions`, and explicit `potentially_eligible` non-approval disclaimer. |
| 6 | **Agricultural Shopping Rec.** | Verified + Closure Fixes | Per-hectare engine preserved | Added approximate-price labeling (`2024–25` INR estimates), ICAR source metadata, discrete-equipment whole-unit rounding (`math.ceil`, consumables remain fractional), explicit `generic_fallback` labeling, and strict invalid-input rejection. |

---

## 1. ConvNeXt-Base Plant Disease Classification

### Architecture & Algorithms
- **Primary Classifier:** `torchvision.models.convnext_base` (`IMAGENET1K_V1`, `stochastic_depth_prob=0.3`) with custom head `Flatten(1) -> LayerNorm(1024) -> Dropout(0.3) -> Linear(1024, 61)` ([ml/disease/model.py](file:///Users/sahebjotsb/Downloads/AgriNexus-main-2/ml/disease/model.py)).
- **Total Parameters:** `87,628,989` (87.63M).
- **Input Preprocessing:** `384 × 384` RGB, ImageNet mean `(0.485, 0.456, 0.406)` and std `(0.229, 0.224, 0.225)` normalization.
- **Inference Enhancements (Preserved):** 2-view horizontal-flip Test-Time Augmentation (`tta_mode: "hflip"`) + post-hoc Temperature Scaling (`T = 0.8234`) configured in [ml/disease/config.yaml](file:///Users/sahebjotsb/Downloads/AgriNexus-main-2/ml/disease/config.yaml) and executed in [ml/disease/inference.py](file:///Users/sahebjotsb/Downloads/AgriNexus-main-2/ml/disease/inference.py).
- **Training Recipe (Verified from [config_colab_clean.yaml](file:///Users/sahebjotsb/Downloads/AgriNexus-main-2/ml/disease/config_colab_clean.yaml)):** Composite loss `0.6 × CE(label_smoothing=0.05) + 0.4 × Focal(gamma=2.0)`, sqrt-inverse balanced sampling (`power=0.5`), MixUp (`alpha=0.2`) / CutMix (`alpha=1.0, p=0.3`), layer-wise LR decay (`0.85`), progressive resolution fine-tuning (`224 -> 384`, `iter2_clean_384_progft`, best epoch `1`).
- **Disabled & Legacy Architectures (Accurately Documented):**
  - **MobileNetV3-Small Binary Leaf Gate (`models/disease/gate1_model.pth`, 1.53M params):** Currently **disabled** (`gate1_enabled: false` in `config.yaml`). Validation audit on `6,430` real leaves ([eval_metrics.json](file:///Users/sahebjotsb/Downloads/AgriNexus-main-2/ml/runs/final_eval_best_clean_disease/eval_metrics.json)) confirmed `0.0%` acceptance at threshold `0.80` (`35.32%` at `0.50`, mean `P(leaf)=0.4601`). Kept disabled to prevent rejecting genuine crop photos.
  - **Legacy EfficientNet-B0 ([apps/backend/train_disease_model.py](file:///Users/sahebjotsb/Downloads/AgriNexus-main-2/apps/backend/train_disease_model.py), [ml/crop_gate/model.py](file:///Users/sahebjotsb/Downloads/AgriNexus-main-2/ml/crop_gate/model.py)):** Legacy / experimental fallback implementations. `ml/crop_gate` training is recorded as `BLOCKED` ([crop_gate_training_report.json](file:///Users/sahebjotsb/Downloads/AgriNexus-main-2/ml/crop_gate/checkpoints/crop_gate_training_report.json)) due to unavailable negative/positive gate datasets; not used as the primary production classifier.

### Dataset, Splits & Provenance
- **Manifest:** [ml/runs/clean_split/manifest.csv](file:///Users/sahebjotsb/Downloads/AgriNexus-main-2/ml/runs/clean_split/manifest.csv) (`41,586` deduplicated images across `61` classes: `60` crop/disease/healthy classes + `1` background class).
- **Sources & Classification:**
  - `image_data` (`39,114` images, `94.06%`): Controlled/lab foliar photography (PlantVillage-derived + Cassava/Rice subsets) — **Real Public Benchmark Imagery (Lab Domain)**.
  - `PlantDoc` (`2,472` images, `5.94%`): Unconstrained internet/field leaf photography — **Real Public Benchmark Imagery (In-the-Wild Domain)**.
- **Deduplication & Leakage Prevention (Independently Audited):**
  - Deduplicated from `50,044` resolved symlinks; `4` exact-SHA cross-class label conflicts dropped; `1,453` perceptual near-duplicate (`dHash` Hamming ≤ 4) merges grouped into `40,022` source groups ([audit_summary.json](file:///Users/sahebjotsb/Downloads/AgriNexus-main-2/ml/runs/clean_split/audit_summary.json)).
  - **Independent Cross-Split Overlap Check:** `0` shared SHA-256 hashes and `0` shared `group_id`s across all pairs of `train` (`28,817`), `val` (`6,436`), `test` (`6,100`), and `field_test` (`233`). (Contrast with legacy `unified/val`, which suffered `94.08%` exact byte leakage.)

### Artifact Integrity & Metrics (Recorded vs. Reproduced)
- **SHA-256 Verification:** Deployed `models/disease/best_model.pth` (`bfdcb25824bf5dcf52f4eaff9d6bdeec6ba6dc2261ebc480283af9496967673a`) matches [sha256.txt](file:///Users/sahebjotsb/Downloads/AgriNexus-main-2/ml/runs/final_eval_best_clean_disease/sha256.txt) and `eval_metrics.json["best_model_sha256"]` identically.

| Evaluation Split | Source | $N$ | Accuracy | Macro P / R / F1 | Raw ECE | Calibrated ECE ($T=0.8234$) |
|---|---|---:|---:|---|---:|---:|
| **Held-Out `test` (Full)** | Recorded Colab A100 (`eval_metrics.json`) | `5,963` | `96.61%` | `91.70% / 92.51% / 91.70%` | `0.0358` | `0.0059` |
| — *Lab subset (`image_data`)* | Recorded Colab A100 | `5,616` | `97.74%` | `95.62% / 95.85% / 95.70%` | — | — |
| — *Field subset (`PlantDoc`)* | Recorded Colab A100 | `347` | `78.39%` | `78.94% / 76.44% / 76.12%` | — | — |
| **Held-Out `test` (Stratified 10/cls)** | **Reproduced Local MPS** | `581` | `94.84%` | `95.14% / 94.69% / 94.75%` | `0.0477` | `0.0245` |
| **Separate `field_test` (PlantDoc)** | Recorded Colab A100 | `231` | `69.26%` | `70.18% / 68.45% / 67.68%` | `0.1079` | `0.1585` |
| **Separate `field_test` (Full)** | **Reproduced Local MPS** | `233` | `68.24%` | `69.60% / 67.76% / 67.00%` | `0.1176` | `0.1766` |

*Metrics Not Fully Re-Run Locally & Resolution of Count Discrepancies (`6,100 vs 5,963` and `233 vs 231`):*  
Full `N=5,963` held-out `test` pass and NVIDIA A100 CUDA latency (`p50=30.24 ms`, `p95=31.56 ms`) were not re-executed on A100; instead, a deterministic stratified `N=581` subset (all 59 present classes) and the complete local `N=233` `field_test` split were reproduced on Apple Silicon MPS (`~130–167 ms/image` single-image latency). Forensic comparison of [manifest.csv](file:///Users/sahebjotsb/Downloads/AgriNexus-main-2/ml/runs/clean_split/manifest.csv), [per_class_test.csv](file:///Users/sahebjotsb/Downloads/AgriNexus-main-2/ml/runs/final_eval_best_clean_disease/per_class_test.csv), [per_class_field_test.csv](file:///Users/sahebjotsb/Downloads/AgriNexus-main-2/ml/runs/final_eval_best_clean_disease/per_class_field_test.csv), and [ml/TRAINING.md](file:///Users/sahebjotsb/Downloads/AgriNexus-main-2/ml/TRAINING.md#L300) resolved both count deltas completely:
- **Local repository manifest (`41,586` images):** Built from local `leaf_dataset/` plus `677` extra unseen Cassava images from `leaf_dataset/image data/test` (`4` SHA-256 label conflicts dropped) → `train=28,817`, `val=6,436`, `test=6,100`, `field_test=233`.
- **Colab training/eval manifest (`40,988` images):** Built directly on Colab from `MyDrive/AgriNexus/agrinexus_dataset.zip` (which excluded the `677` extra unseen Cassava files — `107` of which landed in local `test`, accounting for `103` of the `137` missing test samples across the 5 Cassava classes — and dropped `9` SHA conflicts instead of `4`, shifting group-stratified split boundaries slightly across classes) → `train=28,364`, `val=6,430`, `test=5,963`, `field_test=231`.
- Both manifests enforce `0` cross-split SHA-256 and `0` `group_id` leakage. The `2`-image difference in `field_test` (`233` local vs `231` Colab, with small per-class shifts such as `Corn___Blight` `12 vs 10` and `Apple___Rust` `9 vs 10`) accounts for the minor `1.02 pp` accuracy delta (`68.24%` vs `69.26%`); no re-evaluation or retraining is required.

### OOD Evaluation & Limitations
- **OOD Check (`sample images/`, `N=11` supported formats):** With `gate1_enabled: false` and relaxed Gate-2 thresholds (`energy_threshold=-2.0`, `entropy_threshold_bits=4.5`, `confidence_threshold=0.25`), `0/11` sample images triggered Gate-2 hard rejection (`Screenshot...png` yielded `Peach___Healthy` at `conf=0.2366`, `H=4.02 bits`, `E=-5.28`). Production OOD safety therefore relies primarily on [pipeline.py](file:///Users/sahebjotsb/Downloads/AgriNexus-main-2/apps/backend/app/services/vision/pipeline.py)'s Gemini second-opinion threshold (`GEMINI_VERIFY_BELOW=0.95`) and `MIN_DIAGNOSIS_CONFIDENCE=0.30`.
- **Domain Shift & Calibration Limitation:** Temperature scaling (`T=0.8234 < 1.0`) improves in-domain lab calibration (`0.0358 -> 0.0059`), but sharpens logits under wild domain shift, increasing `field_test` ECE (`0.1176 -> 0.1766`).
- **Field Generalization Gap:** `~29 pp` accuracy drop between lab (`97.74%`) and wild `field_test` (`68.24–69.26%`).

---

## 2. Soil RandomForest Crop Recommendation

### Architecture & Algorithms
- **Deployed Model:** `scikit-learn` `RandomForestClassifier` (`n_estimators=300`, `max_depth=None`, `min_samples_leaf=1`, `random_state=42`, `model_version="soil-crop-rf-v1"`) bundled at [soil_crop_classifier.joblib](file:///Users/sahebjotsb/Downloads/AgriNexus-main-2/apps/backend/app/services/artifacts/soil_crop_classifier.joblib).
- **Input Features (7):** `N`, `P`, `K`, `temperature`, `humidity`, `ph`, `rainfall` ([soil_model.py](file:///Users/sahebjotsb/Downloads/AgriNexus-main-2/apps/backend/app/services/soil_model.py)).
- **OOD Detection Mechanism ([soil_model.py](file:///Users/sahebjotsb/Downloads/AgriNexus-main-2/apps/backend/app/services/soil_model.py), [soil_predictor.py](file:///Users/sahebjotsb/Downloads/AgriNexus-main-2/apps/backend/app/services/soil_predictor.py)):**
  - **Mahalanobis Distance Gate:** Squared Mahalanobis distance $D_M^2(x) = (x - \mu)^\top \Sigma^{-1} (x - \mu)$ over `5` features (`N, P, K, ph, humidity`), thresholded at $\chi^2_{5, 0.99} = 15.0863$.
  - **Hard Physiological Bounds:** Flags `hard_ood` if `pH ∉ [3.5, 9.5]`, `N > 300`, `P > 200`, `K > 300`, or `moisture ∉ [5, 90]`.
  - **Soft OOD Triggers:** Missing weather features (substituted with `SAFE_WEATHER_DEFAULTS = {temp: 28.0, humidity: 65.0, rainfall: 100.0}`), classifier confidence `< 0.40`, or $D_M^2 > 15.0863$.

### Artifact Identity & Dataset Provenance
- **Deployed vs. Candidate Verification:**
  - Deployed artifact (`apps/backend/app/services/artifacts/soil_crop_classifier.joblib`): SHA-256 `8efc28b246f6add5693c6c1b46e6f442c7d752290ec02993a74c76cd1a4a3dc3`.
  - Unpromoted candidate (`models/candidates/soil_rf_20261207/soil_crop_classifier.joblib`): SHA-256 `eb104f08281287488cd1991195957c0adfdc4e1273b4a0393e9332fb698d13d8` (trained on 85/15 split; **not deployed**).
- **Dataset Audit (`datasets/soil recommendation/Crop_recommendation.csv`):**
  - `2,200` rows, `22` crop classes, perfectly balanced (`100` rows/class), `0` nulls, `0` exact duplicates.
  - **Statistical & External Provenance:** Authored by Atharva Ingle on Kaggle (*Crop Recommendation Dataset*, Apache-2.0), constructed by **augmenting** Indian rainfall, climate, and fertilizer/soil recommendation tables into uniform synthetic-like samples (`100.0%` of `N`, `P`, `K` values are integers drawn from narrow per-crop intervals).
  - **Data Classification:** **Augmented / Derived Benchmark Dataset** — explicitly **not** raw real-world agricultural field survey measurements.

### Performance Metrics (Reported vs. Reproduced on Exact 70/15/15 Split, `seed=42`)

| Split | $N$ | Reported Acc ([report.json](file:///Users/sahebjotsb/Downloads/AgriNexus-main-2/apps/backend/app/services/artifacts/soil_crop_classifier.report.json)) | Reproduced Acc | Reported Macro F1 | Reproduced Macro F1 | Top-3 Acc | ECE (15-bin) |
|---|---:|---:|---:|---:|---:|---:|---:|
| **Validation** | `330` | `99.0909%` | `99.0909%` | `99.0899%` | `99.0899%` | `100.00%` | `0.0478` (rep `0.0476`) |
| **Held-Out Test** | `330` | `100.0000%` | `100.0000%` | `100.0000%` | `100.0000%` | `100.00%` | `0.0485` (rep `0.0485`) |

### OOD Scenario Verification Results
| Scenario | Predicted Crop | Confidence | Status | $D_M^2$ | Weather Source |
|---|---|---:|---|---:|---|
| In-Distribution Rice (`N=90, P=42, K=43, pH=6.5, H=82, T=24, R=220`) | `Rice` | `0.9400` | `confident` | `1.2292` | `manual_inputs` |
| Missing Weather (`T/H/R` omitted) | `Coffee` | `0.3367` | `soft_ood` | `1.5995` | `safe_defaults` |
| Extreme Hard OOD (`N=450, P=250, K=350, pH=11.0, M=95`) | `Grapes` | `0.3567` | `hard_ood` | `234.7044` | `manual_inputs` |
| Mahalanobis Soft OOD (`N=280, P=190, K=280, pH=3.6, H=10`) | `Grapes` | `0.3800` | `soft_ood` | `109.6128` | `manual_inputs` |

### Limitations
1. **Benchmark vs. Field Deployment Accuracy:** The `99.09%–100.0%` score reflects separation of cleanly augmented benchmark clusters, **not** expected real-world Indian field recommendation accuracy (which depends on soil texture, irrigation availability, cultivar, market economics, and seasonal weather).
2. **Ungated Climate Features:** `temperature` and `rainfall` are not included in the 5-feature Mahalanobis covariance gate (`N, P, K, ph, humidity`), though missing weather triggers `safe_defaults` soft-OOD.
3. **Missing Major Crops:** The 22-crop benchmark omits major Indian staples such as `wheat`, `mustard`, and `sugarcane`.

---

## 3. Real Sentinel-2 Pipeline

### Architecture & Implementation
- **Module:** [apps/backend/app/services/realdata/sentinel2.py](file:///Users/sahebjotsb/Downloads/AgriNexus-main-2/apps/backend/app/services/realdata/sentinel2.py) (adapted from OpenFarm BSD-3-Clause, with reflectance scaling, BOA offset guard, SCL pixel masking, and native-UTM windowed COG reads).
- **Data Source & Provenance:** Element84 Earth Search STAC API (`https://earth-search.aws.element84.com/v1`, collection `sentinel-2-l2a`, Copernicus Open Access) — **Real Observed Optical Satellite Telemetry**.
- **Processing Steps:**
  1. STAC search over field bounding box (`MAX_SCENE_CLOUD_PCT = 70%`), deduplicated into 7-day bins (`select_scenes`), prioritizing tiles that fully contain the field polygon and minimizing scene cloud cover.
  2. Reproject WGS84 (`EPSG:4326`) polygon into the scene's native UTM CRS (`pyproj.Transformer(..., always_xy=True)`), snap 10 m window bounds, and perform windowed HTTP range reads for `red` (B04), `nir` (B08), `green` (B03), `blue` (B02), and 20 m `scl` (nearest-neighbor).
  3. Convert DN to BOA surface reflectance (`to_reflectance`) with `effective_offset()` guard preventing double-subtraction when `earthsearch:boa_offset_applied == True`.
  4. Mask invalid SCL classes `(0, 1, 3, 8, 9, 10, 11)` and non-physical reflectances (`red <= 0` or `nir <= 0`), requiring `valid_pixel_pct >= 60.0%` over the exact rasterized field polygon.
  5. Compute zonal statistics (`mean, median, p10, p90, std`) for NDVI and means for NDWI, SAVI ($L=0.5$), and EVI, cached per `(geom_key, scene_id)` in `vegetation_index_observations`.
- **Reuse Verified (Zero Redundant Services):** Reused across [farms.py](file:///Users/sahebjotsb/Downloads/AgriNexus-main-2/apps/backend/app/api/farms.py), [satellite.py](file:///Users/sahebjotsb/Downloads/AgriNexus-main-2/apps/backend/app/services/satellite.py), [satellite_provider.py](file:///Users/sahebjotsb/Downloads/AgriNexus-main-2/apps/backend/app/services/satellite_provider.py), [barren_land.py](file:///Users/sahebjotsb/Downloads/AgriNexus-main-2/apps/backend/app/services/barren_land.py), and [alerts.py](file:///Users/sahebjotsb/Downloads/AgriNexus-main-2/apps/backend/app/services/realdata/alerts.py).

### Verification Results
- **Pure-Math Reference Check:** Max absolute error vs. independently coded formulas = `0.0` for `NDVI`, `NDWI`, `SAVI`, and `EVI`; `effective_offset()` guard verified `True`.
- **Live STAC + Independent Raw COG Recomputation (Ludhiana Cropland, `~10 ha`):**
  - Retrieved `19` scenes (90-day window), selected `5` weekly scenes; latest scene `S2B_43REQ_20261207_0_L2A` (`2026-12-07`, `EPSG:32643`, scene cloud `20.51%`, `boa_offset_applied=True`).
  - Valid field pixels: `953 / 953` (`100.0%`).
  - Pipeline vs. Independent Recomputation: **Exact Match** (`NDVI=0.2951`, `NDWI=-0.3692`, `SAVI=0.1639`, `EVI=0.1682`; total latency `9.72 s`).

### Limitations
- Optical imagery is unavailable during persistent monsoon cloud cover (mitigated by `MIN_VALID_PIXEL_PCT=60%` rejection and Phase 1 Sentinel-1 SAR integration).
- Cold-start multi-scene backfill (up to 40 scenes/year) is bounded by `TIME_BUDGET_S=120s` and resumes incrementally from SQLite/DB cache.

---

## 4. Intelligent Crop Calendar

### Architecture & Knowledge Provenance
- **Module:** [apps/backend/app/services/calendar_gen.py](file:///Users/sahebjotsb/Downloads/AgriNexus-main-2/apps/backend/app/services/calendar_gen.py).
- **Algorithm:** Deterministic Days-After-Sowing (DAS) offset scheduling (`event_date = sow_date + timedelta(days=das)`), with negative DAS for pre-sowing/nursery operations and DAS `0` for sowing/transplanting/bud-break. No unnecessary ML training.
- **Knowledge Classification:** **Curated Agronomic Rule Base** verified against Indian Council of Agricultural Research (ICAR) crop institutes and State Agricultural University (SAU) Packages of Practices (`ICAR-NRRI`, `ICAR-IIWBR`, `ICAR-CICR`, `ICAR-IIHR`, `ICAR-CPRI`, `ICAR-DRMR`, `ICAR-IIMR`, `ICAR-IISR`, `ICAR-IIPR`, `ICAR-DGR`, `ICAR-DOGR`, `ICAR-CITH`, `PAU`, `TNAU`, `YSPUHF`).
- **Phase 3 Enhancements:** Added `CROP_SCHEDULE_METADATA` (season, regional applicability, duration, authoritative source reference, `last_verified="2026-12-08"`) for all `13` curated crops + fallback, `resolve_schedule_crop()` for case-insensitive/alias matching (`maize -> Corn`, `paddy -> Rice`, `gram -> Chickpeas (Gram)`), and explicit generic fallback labeling (`is_fallback=True`, `recommendation_type="generic_fallback"`, and `[Generic Fallback Recommendation]` prefix on generated event descriptions) for unsupported crops.

### Evaluation Results (`8 / 8` Scenarios Passed)
| Scenario | Input Crop | Resolved | Sow Date | Events | DAS Range | Date & Order Check |
|---|---|---|---|---:|---|---|
| Kharif Rice | `Rice` | `Rice` | `2026-06-15` | `24` | `-14 .. 140` | Pass |
| Rabi Wheat | `Wheat` | `Wheat` | `2026-11-10` | `22` | `-14 .. 140` | Pass (CRI at 21 DAS) |
| Kharif Cotton | `Cotton` | `Cotton` | `2026-05-20` | `20` | `-21 .. 180` | Pass |
| Transplanted Tomato | `Tomato` | `Tomato` | `2026-09-01` | `22` | `-35 .. 120` | Pass |
| Rabi Potato | `Potato` | `Potato` | `2026-10-20` | `20` | `-14 .. 115` | Pass |
| Alias Resolution | `maize` | `Corn` | `2026-06-25` | `20` | `-14 .. 120` | Pass |
| Leap-Year Perennial | `Apple` | `Apple` | `2024-02-29` | `20` | `-30 .. 185` | Pass |
| Unsupported Fallback | `Quinoa` | `Quinoa` (fallback) | `2026-07-01` | `10` | `-14 .. 115` | Pass |

### Limitations
- Fixed DAS offsets do not dynamically adjust for cultivar maturity groups (short- vs. long-duration varieties) or real-time growing degree days (GDD) / rainfall delays.

---

## 5. Government Scheme Recommendation

### Architecture & Knowledge Verification
- **Modules:** [apps/backend/app/services/schemes.py](file:///Users/sahebjotsb/Downloads/AgriNexus-main-2/apps/backend/app/services/schemes.py), [apps/backend/app/api/schemes.py](file:///Users/sahebjotsb/Downloads/AgriNexus-main-2/apps/backend/app/api/schemes.py).
- **Algorithm:** Deterministic rule-based eligibility filter over `31` schemes (`19` National, `12` State) evaluating `(state, farm_size, active_crops)` and ranking by specificity (`match_score ∈ {70, 80, 90, 100}`).
- **Knowledge Classification:** **Curated Government Policy Registry** (`last_verified: 2026-12-08`, sourced from `agriwelfare.gov.in`, `pmkisan.gov.in`, `rbi.org.in`, `pib.gov.in`, `myscheme.gov.in`, and official state portals).
- **Outdated Information Corrected in Phase 3:**
  1. **KCC (`kcc`):** Updated collateral-free loan limit from outdated `₹1.6 Lakh` to **`₹2 Lakh`** per RBI circular (effective Jan 1, 2025; up to `₹3 Lakh` with formal recovery tie-ups), preserving 4% effective interest subvention on prompt repayment up to `₹3 Lakh`.
  2. **PKVY (`pkvy_organic`):** Updated assistance from outdated `₹50,000/ha` to revised MoA&FW/PIB guideline **`₹31,500/ha` over 3 years** (`₹15,000/ha` direct DBT for inputs + `₹9,000` training + `₹4,500` marketing/packaging + `₹3,000` PGS-India certification).
  3. **Cotton MSP (`cotton_msp_cci`):** Updated from FY2024–25 (`₹7,121 / ₹7,521`) to CCEA-approved **Cotton Season 2026–27** (`₹8,267/qtl` Medium Staple, `₹8,667/qtl` Long Staple, approved May 13, 2026).
  4. **Sugarcane FRP (`sugarcane_frp`):** Updated from FY2024–25 (`₹340/qtl`) to CCEA-approved **Sugar Season 2026–27** (`₹365/qtl` at 10.25% recovery; `₹338.30/qtl` floor below 9.5% recovery, approved May 5, 2026).
- **Potential Eligibility vs. Official Approval:** Every recommendation now includes `eligibility_status: "potentially_eligible"`, `disclaimer` stating preliminary screening is not official approval or guaranteed benefit, `last_verified`, `source_reference`, and `additional_conditions` documenting statutory exclusions not captured by the 3 profile fields (e.g., PM-KISAN income-tax/institutional exclusions, PM-KMY 18–40 entry age, Namo Drone Didi DAY-NRLM women SHG requirement, PMDDKY 100-district targeting).

### Evaluation Results (`6 / 6` Profile & Validation Checks Passed)
| Profile | State / Size / Crops | Matched Schemes | Rule Correctness Check |
|---|---|---:|---|
| Small Punjab Farmer | `Punjab`, `1.5 ha`, `[Rice, Wheat]` | `14` | Includes `smam_punjab`, `pm_kisan_maan_dhan` (≤ 2 ha), `pkvy_organic` (≤ 2 ha), `pmfby`, `pm_kisan`, `kcc` |
| Large Punjab Farmer | `Punjab`, `6.0 ha`, `[Rice, Wheat]` | `12` | Correctly excludes `pm_kisan_maan_dhan` and `pkvy_organic` (`> 2 ha`), retains `pm_kisan`, `smam_punjab` |
| Maharashtra Cash-Crop | `Maharashtra`, `2.5 ha`, `[Cotton, Sugarcane]` | `15` | Includes `mahadbt_maharashtra`, `cotton_msp_cci` (2026–27), `sugarcane_frp` (2026–27), `pmksy_drip` (≤ 5 ha) |
| Himachal Apple Orchard | `Himachal Pradesh`, `1.5 ha`, `[Apple]` | `14` | Includes `apple_hp_midh`, `midh_horticulture`, `pmksy_drip`, `pm_kisan_maan_dhan` |
| Ambiguous Empty Profile | `""`, `1.0 ha`, `[]` | `10` | Returns only universal national schemes (no crop/state-restricted schemes leaked) |
| Invalid Negative Size | `Punjab`, `-1.0 ha`, `[Wheat]` | Raises `ValueError` | Rejected cleanly |

### Limitations
- Farmer age, gender, SHG/FPO membership, caste category, income-tax status, and district-level PMDDKY/PMFBY notification lists are not collected in the profile schema; therefore, results must remain labeled **potentially eligible** pending portal verification.

---

## 6. Agricultural Shopping Recommendation

### Architecture & Verification
- **Modules:** [apps/backend/app/services/shopping.py](file:///Users/sahebjotsb/Downloads/AgriNexus-main-2/apps/backend/app/services/shopping.py), [apps/backend/app/api/shopping.py](file:///Users/sahebjotsb/Downloads/AgriNexus-main-2/apps/backend/app/api/shopping.py).
- **Algorithm:** Deterministic per-hectare agronomic input recipes (`14` curated crops + `DEFAULT_RECIPE`) combined with `SOIL_ADDONS` (`Clay`, `Sandy`, `Peat`) and `SEASON_ADDONS` (`Rabi`, `Kharif`), scaled by `farm_size` (hectares): divisible consumables (`kg`, `L`, `MT`, `quintals`, `m²`, `labour-days`, `pkt`) preserve fractional scaling $\text{qty}_i = \operatorname{round}(q_{i,\text{ha}} \cdot A, 2)$, whereas discrete equipment/count units (`unit`, `set`, `pcs`, `session`, `plants`) round up to whole integers $\text{qty}_i = \max(1, \lceil q_{i,\text{ha}} \cdot A - 10^{-9} \rceil)$. Total cost per item is $\text{cost}_i = \operatorname{round}(\text{qty}_i \cdot p_i, 2)$.
- **Knowledge Classification:** **Curated Agronomic Recipes + Approximate 2024–25 INR Reference Estimates** (ICAR/SAU Package of Practices dosages; no live commercial pricing API or unnecessary ML).
- **Phase 3 Enhancements:**
  - Added explicit approximate-price metadata (`price_basis: "approximate_inr_estimate"`, `price_reference_date: "2024-25"`, `price_disclaimer`, `agronomic_source`).
  - Corrected discrete agricultural equipment scaling (`DISCRETE_EQUIPMENT_UNITS`) to prevent fractional sprayers, pipe sets, or hire sessions while preserving fractional consumable quantities.
  - Explicitly labeled unsupported crops as generic fallback recommendations (`recommendation_type: "generic_fallback"`, `(Generic Fallback)` suffix in list name, `fallback_notice`, and item-level `notes` persisted to DB).
  - Added alias normalization (`maize -> Corn`, `paddy -> Rice`, `Clayey -> Clay`, `Peaty -> Peat`) aligning with `soil_predictor.py`.
  - Added strict invalid-input validation (`farm_size` must be finite and `> 0`; `crop` must be non-empty; API returns HTTP `422`).

### Evaluation Results (`11 / 11` Scenarios & Invalid-Input Checks Passed)
| Scenario | Resolved Crop | Soil / Season | Items | Est. Total (INR, 2024–25) | Formula & Labeling Check |
|---|---|---|---:|---:|---|
| `Wheat`, `1.0 ha` | `Wheat` | `Clay` (`Clayey`) / `Rabi` | `11` | `₹20,635.00` | Exact (`curated_crop_recipe`) |
| `Wheat`, `2.5 ha` | `Wheat` | `Clay` (`Clayey`) / `Rabi` | `11` | `₹57,085.50` | Exact (discrete tools rounded to `3`) |
| `Rice`, `0.5 ha` | `Rice` | `Sandy` / `Kharif` | `12` | `₹12,415.00` | Exact (tools=`1`, Tricyclazole=`0.3 kg`, Cartap=`0.25 kg`) |
| `maize`, `3.0 ha` | `Corn` | `Peat` (`Peaty`) / `Kharif` | `10` | `₹60,705.00` | Exact (`curated_crop_recipe`) |
| `Quinoa`, `2.0 ha` | `Quinoa` (fallback) | — | `7` | `₹27,000.00` | Exact (`generic_fallback` labeled) |
| `Quinoa`, `0.5 ha` | `Quinoa` (fallback) | — | `7` | `₹8,650.00` | Exact (`generic_fallback`, Sprayer=`1`, Tractor=`1`) |
| Invalid inputs (`0`, `-2`, `NaN`, `Inf`, `""`) | — | — | — | All 5 rejected (`ValueError`) | Pass |

### Limitations
- **Approximate Pricing:** Unit prices are static `2024–25` INR estimates and do not reflect regional dealer fluctuations or state input subsidies.
- **Generic Fallback Dosages:** Unsupported crops rely on a baseline template (`DEFAULT_RECIPE`) explicitly marked `generic_fallback` and require local KVK/agronomist verification.
