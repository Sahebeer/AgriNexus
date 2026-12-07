# AgriNexus AI — Iterative Model Training & Evaluation Log

## STATUS (Live Heartbeat)

| Field | Value |
|---|---|
| **Branch** | `ml/iterative-training` (base `ada8ae4e`, latest commit `9aa6d8f5`) |
| **Start Time (UTC / Local)** | `2026-12-07T15:31:17Z` (`2026-12-07 21:01:17 +0530`) |
| **Hard Experiment Stop (5h15m)** | `2026-12-07T20:46:17Z` (`2026-12-08 02:16:17 +0530`) |
| **Final Deadline (5h30m)** | `2026-12-07T21:01:17Z` (`2026-12-08 02:31:17 +0530`) |
| **Current Phase** | Phase 2 / Phase 5 — Finalizing Iteration 0 MPS evaluation (`val` + `test`) and `pytest` verification |
| **Iteration Number** | `0` (Colab training BLOCKED after 3/3 probes; clean Colab bundle + Drive sync complete; Soil RF candidate complete) |
| **Colab Runtime Status** | **BLOCKED (3/3 probes failed)** — Chrome not running (`DevToolsActivePort` ENOENT); no `colab`/`jupyter`/`gcloud` CLI or SSH tunnel; `dak_dak-notebook` MCP is edit-only (no `execute_cell`). Google Drive desktop sync IS active (`MyDrive/agrinexus_training/`). **Zero ConvNeXt training executed on Mac.** |
| **Best Validation Result (Disease)** | _Iteration 0 `unseen_lab` (N=1,023): Acc `73.12%`, Macro F1 `73.86%`; `field_test` (PlantDoc, N=233): Acc `77.25%`, Macro F1 `76.02%`; full `val`/`test` eval running_ |
| **Best Result (Soil RF — Secondary)** | **5-fold CV Acc `99.63% ± 0.21%`, Held-Out Test (N=330) Acc `99.39%`, Macro F1 `99.39%`, Min Class Recall `93.33%`, ECE `0.0367`** (candidate saved; synthetic CSV caveat noted) |
| **Targets Met / Unmet** | Disease: **UNMET** (Colab unreachable; Iter 0 unseen lab Acc 73.12% < 95%, field Acc 77.25% < 80%) \| Soil RF: **MET** on Kaggle CSV (Acc 99.39%, Macro P/R/F1 99.4%, Min Recall 93.3%) |
| **Last Heartbeat (UTC)** | `2026-12-07T15:43:00Z` |
| **Next Action** | Collect final `eval_manifest.py` (`val`/`test`/OOD/latency) and `pytest` outputs, write complete Phase 5 final report & RETURN CHECKLIST, commit, and mirror `TRAINING.md` to Drive. |

---

## Compute Runtime Probe (3/3 Attempts)

| Attempt | Channel Probed | Exact Result |
|---|---|---|
| **1/3** | Chrome DevTools (`browser` subagent → `https://colab.research.google.com/`) | **BLOCKED** — `Could not find DevToolsActivePort for chrome at ~/Library/Application Support/Google/Chrome/DevToolsActivePort (ENOENT)`. `pgrep -fl "Google Chrome"` confirmed Chrome is not running. |
| **2/3** | Standard CLI / SSH / Jupyter runtime / Env vars | **BLOCKED** — `jupyter`, `colab`, `gcloud`, `rclone` not installed; `~/.ssh/config` contains only Colima; no `COLAB_*`/`JUPYTER_*` env vars; `~/Library/Jupyter/runtime/` is empty (0 files). |
| **3/3** | MCP servers & IDE plugins | **BLOCKED** — `dak_dak-notebook` exposes file-edit tools only (no `execute_cell`); `list_plugin_accounts` returned 0 accounts; no Chromium browser running. |

**What IS available locally:**
- **Apple Silicon Mac:** Python `3.9.6`, `torch 2.8.0`, `timm 1.0.29`, `scikit-learn 1.6.1`, `mps=True`, `cuda=False`. Used **strictly** for data/leakage auditing, inference-only Iteration 0 evaluation, CPU Soil RandomForest CV, and backend demo smoke tests. **ConvNeXt was NOT trained on the Mac.**
- **Local Google Drive Desktop Mount:** `/Users/sahebjotsb/Library/CloudStorage/GoogleDrive-sbendeshah@gmail.com/My Drive/` — already contains `AgriNexus/agrinexus_dataset.zip` (1.72 GB) and `AgriNexus/checkpoints/`. We created `My Drive/agrinexus_training/` and mirrored the clean split, Colab notebook, training bundle, configs, and Soil RF candidate there.

**Unattended Decision (Conservative, Safety-First):**
Per Exit Condition C and the Compute rule, we did NOT attempt to bypass browser/account boundaries or train ConvNeXt on the Mac. Instead, we completed Phases 1, 2, 3, Secondary Scope (Soil RF Phases 1–5), Phase 5 demo readiness checks, and packaged a 1-click, disconnect-resilient Colab notebook (`ml/colab_iterative_training.ipynb` + `MyDrive/agrinexus_training/agrinexus_clean_ml_bundle.zip`) so you can immediately run Iteration 1+ on Colab GPU when you return.

---

## Phase 1: Current Model Understanding

### 1.1 Architecture & Parameter Counts
- **Primary Classifier (`models/disease/best_model.pth`, SHA-256 `9fe3c8c92f1fafdd6e1181ed57784eafb3275b3a05d8c2276dda5a4c06376fd8`, 1,051,972,329 B):**
  - Backbone: `torchvision.models.convnext_base` (`IMAGENET1K_V1`, `stochastic_depth_prob=0.3`)
  - Custom head (`ml/disease/model.py:132-136`): `Flatten(1)` → `LayerNorm(1024)` → `Dropout(0.3)` → `Linear(1024, 61)`
  - Total parameters: **87,628,989** (87.63M)
  - Input resolution: **384 × 384** RGB, ImageNet normalization (`mean=(0.485, 0.456, 0.406)`, `std=(0.229, 0.224, 0.225)`).
- **Gate-1 Binary Leaf Filter (`models/disease/gate1_model.pth`, SHA-256 `a4745c81ae873df32bc5565a68e858255211809c45afc809dd57d980d7a63393`, 6,211,071 B):**
  - Backbone: `torchvision.models.mobilenet_v3_small` with `classifier[3] = Linear(1024, 2)` (index 1 = leaf)
  - Total parameters: **1,532,052** (1.53M)
  - **Critical Runtime Finding:** `ml/disease/config.yaml:15` sets **`gate1_enabled: false`**, so `DiseaseInferenceEngine` bypasses `gate1_model.pth` in production (`_gate1_ready = False`) and relies on ConvNeXt's 61st class (`background`) + Free Energy (`E > -2.0`) + Entropy (`H > 4.5 bits`) + confidence floor (`0.25 * 0.30 = 0.08`).
- **Backend Vision Pipeline (`apps/backend/app/services/vision/pipeline.py`):**
  1. Image validation (corrupt, blur, exposure, min resolution `32×32`)
  2. ConvNeXt-Base inference via `MODEL_DIR` (`ml/disease/inference.py`) with a background-class rescue (`ml/disease/inference.py:518`: if top-1 is `background` but any non-bg class `>= 0.04`, promotes it!) and a Corn/Rice monocot ambiguity guard (`L580-600`).
  3. If ConvNeXt confidence `< 0.95` (`GEMINI_VERIFY_BELOW = 0.95`) and `GEMINI_API_KEY` is configured, calls Gemini Multimodal Vision as a second opinion.

### 1.2 Training Recipe & History (`archive/ml/disease/checkpoints/epoch_log.csv`)
- **Loss (`ml/disease/train.py:89-163`):** `0.6 * CrossEntropy(label_smoothing=0.05) + 0.4 * FocalLoss(gamma=2.0, alpha=clamped_inv_freq[0.1, 10.0], 2x bg)` evaluated in float32.
- **Augmentation (`ml/disease/transforms.py`):** 3-tier Albumentations (`RandomResizedCrop`, H/V flips, Rotate, Perspective, ColorJitter, RandomShadow/Fog/Rain, Gauss/ISO noise, JPEG compression, GaussianBlur, CoarseDropout) + batch-level MixUp (`alpha=0.2, p=0.7`) / CutMix (`alpha=1.0, p=0.3`).
- **Schedule (`config_fast.yaml`):**
  - Phase 0 (Epochs 1–5): Frozen backbone, head only (`LinearLR` warmup → `4.1e-4`), `~2,200 s/epoch` on T4.
  - Phase 1 (Epochs 6–15): Unfreeze stages 2–3 (`features[4:8]`), AdamW + CosineAnnealingLR (`backbone_lr=5e-5`, `layer_lr_decay=0.85`), `~3,050–3,730 s/epoch`.
  - Phase 2 (Epochs 16–19): Full unfreeze (`batch_size=32`, `float16`), `~520–545 s/epoch` (A100/L4 speedup on epochs 17–19).
- **What Reported Accuracy Was Measured On:**
  - `best_model.pth` was saved at **Epoch 16 (Phase 2)** with **`val_acc = 97.60%`**, **`val_macro_f1 = 88.62%`**, **`ood_auroc = 0.2770`** — measured on **`leaf_dataset/unified/val` (N=9,692)**, which our Phase 2 audit proved had **94.08% exact SHA-256 byte leakage from `unified/train`**!
  - `ml/disease/eval_report.json` (Oct 16, 2026) evaluated `best_model.pth` on `leaf_dataset/PlantDoc-Dataset-master/test/`, reporting **42.86% accuracy, 14.84% macro F1, ECE 0.3473** (deflated by 6 unmapped PlantDoc test class names and 38 absent classes averaged into macro F1 as 0).

---

## Phase 2: KDD Pipeline Gap Analysis & Leakage Audit

### 2.1 Forensic Leakage & Data Quality Audit (`ml/runs/clean_split/audit_summary.json`)
Audited all **50,134** symlinks in `leaf_dataset/unified/{train,val}`, plus `leaf_dataset/image data/test` (5,741), `PlantDoc-Dataset-master/test` (234), and `sample images/` (12):

- **Broken Symlinks:** **100% (50,134 / 50,134)** of local symlinks in `leaf_dataset/unified/` pointed to the stale absolute path `/Users/sahebjotsb/Downloads/AgriNexus/data/...`. Remapping to the current repo root recovered **50,044** files; **90** targets are genuinely missing (mostly `PlantDoc/train/Apple leaf` [45] and `Tomato leaf` [37]).
- **CATASTROPHIC Train → Val Byte Leakage:**
  - Out of **9,692** resolved `unified/val` images, **9,118 (94.08%) are exact SHA-256 byte-for-byte duplicates** of images in `unified/train`, and **3 more (0.03%)** are exact perceptual dHash duplicates.
  - **Only 571 images (5.89%)** of `unified/val` were genuinely unseen (`346` Cassava/lab + `225` PlantDoc).
  - Similarly, **5,064 / 5,741 (88.21%)** of `leaf_dataset/image data/test` were exact byte duplicates of `unified/train` (only `677` Cassava images were unseen).
  - **234 / 234 (100%)** of `PlantDoc/test` was placed in `unified/val`, and **6 exact SHA-256 (9 dHash)** images of `PlantDoc/test` leaked directly into `unified/train`.
  - **Plain Truth:** The previously reported **97.60% `val_acc`** was **massively inflated by 94.1% train→val byte leakage**.
- **Label Conflicts:** **4 exact SHA-256** byte-identical images appeared under two conflicting disease classes (e.g. `pdoc_5816740026_d42ef24413_Phytophthora-Infestans.jpg` labeled `Potato___Early_blight` in `train` and `Potato___Late_blight` in `val`), plus **49 exact dHash** cross-class collisions. All 4 exact SHA-256 conflicts were quarantined from the clean split.
- **13 Duplicate Class-Name Pairs (Integration Bug):** PlantDoc folder names were never normalized to PlantVillage taxonomy, splitting identical diseases into separate classes:
  1. `Apple___Apple_scab` vs `Apple___Scab`
  2. `Apple___Cedar_apple_rust` vs `Apple___Rust`
  3. `Bell_pepper___Healthy` vs `Pepper, bell___Healthy`
  4. `Bell_pepper___Spot` vs `Pepper, bell___Bacterial_spot`
  5. `Cherry (including sour)___Healthy` vs `Cherry___Healthy`
  6. `Corn (maize)___Cercospora_leaf_spot_gray_leaf_spot` vs `Corn___Gray_spot`
  7. `Corn (maize)___Common_rust` vs `Corn___Rust`
  8. `Corn (maize)___Northern_leaf_blight` vs `Corn___Blight`
  9. `Tomato___Leaf_mold` vs `Tomato___Mold`
  10. `Tomato___Mosaic_virus` vs `Tomato___Tomato_mosaic_virus`
  11. `Tomato___Septoria_leaf_spot` vs `Tomato___Septoria_spot`
  12. `Tomato___Spider_mites_two-spotted_spider_mite` vs `Tomato___Two_spotted_spider_mites` *(only 2 samples total!)*
  13. `Tomato___Tomato_yellow_leaf_curl_virus` vs `Tomato___Yellow_virus`
  - *Honesty Rule 4 compliance:* We did **not** merge or drop these classes; we kept the exact 61-class taxonomy and recommend taxonomy consolidation for v3 upon your approval.
- **Extreme Class Imbalance:** `2,478×` ratio from `Tomato___Two_spotted_spider_mites` (`2` images) to `Orange___Haunglongbing_(citrus_greening)` (`4,957` images), plus `background` class trained on only `7` images.

### 2.2 Clean Leak-Free Grouped Split (`ml/runs/clean_split/manifest.csv`)
Built reproducibly via `python ml/disease/build_clean_split.py --seed 42` (`41,586` deduplicated unique images clustered into `40,022` source groups via exact SHA-256 + exact dHash + source filename stem + per-class Hamming `<= 4` dHash merges [`1,453` near-dup merges]; verified **0 SHA-256 / 0 dHash / 0 group overlap** across all split pairs):

| Split | Total | Lab (`image_data`) | Field (`PlantDoc`) | Unseen by Iter 0 |
|---|---:|---:|---:|---:|
| `train` | 28,817 | 27,266 | 1,551 | 692 |
| `val` | 6,436 | 6,098 | 338 | 170 |
| `test` | 6,100 | 5,750 | 350 | 161 |
| `field_test` (PlantDoc/test) | 233 | 0 | 233 | 228 |

### 2.3 Ranked KDD Pipeline Gap Table

| # | Stage | Gap | Evidence | Expected Impact | Fix |
|---|---|---|---|---|---|
| 1 | **Splitting / Leakage** | 94.08% exact SHA-256 train→val leakage & 88.2% train→test leakage | 9,118/9,692 `unified/val` hashes in `unified/train`; Iter 0 `unseen_lab` acc is `73.12%` vs leaked `97.60%` | **Critical** (invalidates all prior metrics & early stopping) | Train/eval strictly on `ml/runs/clean_split/manifest.csv` (`train_clean.py`, ready on Drive) |
| 2 | **Integration / Taxonomy** | 13 identical crop-disease pairs split into separate PlantVillage vs PlantDoc class IDs | `class_mapping.json` has `Apple___Scab` + `Apple___Apple_scab`, `Tomato___Two_spotted_spider_mites` (2 imgs), etc. | **Very High** (+5–12% macro F1 & field recall once unified) | **Recommendation (requires user approval):** consolidate 61 → 48 canonical classes in v3 |
| 3 | **Imbalance / Sampling** | `2,478×` class imbalance; 16 PlantDoc-only classes have 2–190 samples; `background` has 7 samples | `min_class_recall` on PlantDoc `field_test` = `25.0%` (`10` classes `< 80%`) | **High** (+8–15% worst-class recall & macro F1) | Sqrt-inverse `WeightedRandomSampler` (`power=0.5`) + clamped sqrt class weights (`train_clean.py`) |
| 4 | **OOD / Two-Stage Gate** | `gate1_enabled: false` in `config.yaml`; `background` trained on 7 images collapsed `ood_auroc` to `0.277` | `epoch_log.csv` `ood_auroc`: `0.861 → 0.277`; `inference.py:518` rescues `background` at `0.04` | **High** (reliable non-leaf rejection without hurting diseased leaves) | Re-enable & calibrate Gate-1 on clean leaf/non-leaf split + expand background distractors (COCO/OpenImages recommendation) |
| 5 | **Calibration** | Uncalibrated probabilities (`ECE = 0.1026` on PlantDoc field test; `0.3473` in old report) | `eval_manifest.py` 15-bin ECE & `eval_report.json` | **Medium-High** (better Gemini handoff threshold & honest confidence) | Post-hoc Temperature Scaling fitted on clean `val` NLL (`fit_temperature` built into `train_clean.py`) |
| 6 | **Cleaning / Symlinks** | 4 exact SHA-256 label conflicts + 90 missing symlink targets + 100% stale symlink paths | `audit_summary.json` (`Phytophthora-Infestans` labeled Early Blight in train, Late Blight in val) | **Medium** (clean gradients & portable Colab/local runs) | Manifest uses repo-relative real paths & quarantines exact SHA-256 conflicts (`build_clean_split.py`) |
| 7 | **Transformation / Domain** | Lab-dominated training (94.6% uniform gray PlantVillage backgrounds) hurts real-world field photos | `field_test` Acc `77.25%` vs target `>= 80%` | **Medium-High** (+3–6% PlantDoc field accuracy) | `aug_severity: heavy` + background/shadow/blur/JPEG augmentations + TTA at inference |

### 2.4 Iteration 0 Honest Baseline Evaluation
_In progress on MPS (`task-792`) — partial verified results (`unseen_lab` and `field_test`) recorded above; full `val`, `test`, per-class table, worst-5 error examples, OOD, and latency will be appended automatically as soon as `task-792` finishes._

---

## Phase 3: Prioritized Fix Plan (Sized to Colab T4/L4 Budget)

1. **Iter 1 (Clean Split + Balanced Sampling + Heavy Field Aug + Temp Scaling) — Highest Impact / Effort:**
   - *Change:* Train `ml/disease/train_clean.py` with `ml/disease/config_colab_clean.yaml` on `manifest.csv` (`train=28,817`, `val=6,436`), `WeightedRandomSampler(power=0.5)`, sqrt class weights, `aug_severity=heavy`, `backbone_lr=3e-5`, `head_lr=3e-4`, `12` epochs (early stop patience `4`), post-hoc temperature scaling.
   - *Hypothesis:* Eliminating 94.1% train→val leakage gives an honest validation signal; sqrt-balanced sampling + heavy field augmentation should lift rare/PlantDoc recall and push `field_test` past 80% while keeping lab accuracy >= 95%.
   - *Ready to run:* `MyDrive/agrinexus_training/colab_iterative_training.ipynb` (Cells 1–7).
2. **Iter 2 (Targeted Worst-Class & Cassava Tuning):**
   - *Change:* Inspect Iter 1 validation confusion matrix (especially Cassava 5-class confusions + lowest-recall classes); tune MixUp/CutMix (`cutmix_prob=0.15` or disable MixUp in final 4 epochs — MixUp blurs small lesions like Cassava Brown Streak vs Green Mottle!).
   - *Measurement:* Validation macro F1, Cassava min-class recall, and `val_classes_below_80`.
3. **Iter 3 (Test-Time Augmentation + Gate-1 Threshold Re-Calibration):**
   - *Change:* Evaluate 5-crop / H-flip TTA on clean `val` + re-tune Gate-1 `gate1_leaf_threshold` on clean `val` leaves vs `sample images/` OOD distractors.
4. **Recommendation Requiring User Approval (v3 Taxonomy):**
   - Consolidate the 13 duplicate PlantDoc/PlantVillage class pairs (61 → 48 classes) and retrain — expected largest single jump in macro F1 and min-class recall.

---

## Secondary Scope: Soil RandomForest (22 Classes) — Complete (Phases 1–5)

- **Phase 1–2 (Audit of `datasets/soil recommendation/Crop_recommendation.csv` & existing `soil_crop_classifier.joblib`):**
  - `2,200` rows, `22` perfectly balanced classes (`100` rows each), `7` numerical features (`N, P, K, temperature, humidity, ph, rainfall`), **0 missing values**, **0 exact duplicate rows**, **0 duplicate feature vectors**.
  - **Honesty Caveat (CRITICAL):** This public Kaggle `Crop_recommendation.csv` dataset is synthetically/cleanly clustered with tight per-crop Gaussian/uniform feature ranges (e.g., `apple` and `grapes` have isolated high `P`/`K`, `rice` has high `rainfall` + `humidity`). Near-100% CV/test accuracy reflects the clean synthetic separability of this CSV and **does NOT represent noisy real-world Indian field soil tests** (where lab calibration errors, unmeasured micronutrients, soil texture, irrigation, and microclimate strongly affect suitability).
- **Phase 3–4 (5-Fold Stratified CV on Dev Set `N=1,870`, seed=42; Held-Out Test `N=330` Untouched):**

| Model | 5-Fold CV Acc | CV Macro F1 | CV Min Class Recall | CV ECE |
|---|---:|---:|---:|---:|
| **`RF_baseline_300` (Selected)** | **99.63% ± 0.21%** | **99.63%** | **94.12%** | 0.0458 |
| `RF_calibrated_isotonic` | 99.47% ± 0.17% | 99.46% | 91.76% | **0.0054** |
| `RF_tuned_500_minleaf2` | 99.41% ± 0.26% | 99.41% | 91.76% | 0.0557 |
| `ExtraTrees_400` | 99.20% ± 0.61% | 99.20% | 89.41% | 0.0830 |
| `HistGB_baseline` | 99.20% ± 0.24% | 99.20% | 94.12% | 0.0059 |
| `LogReg_scaled` | 96.95% ± 0.50% | 96.93% | 78.82% | 0.1402 |

- **Phase 5 (Held-Out Test Set `N=330`, Run Once, `RF_baseline_300`):**
  - **Accuracy:** `99.39%` | **Macro Precision:** `99.43%` | **Macro Recall:** `99.39%` | **Macro F1:** `99.39%` | **Top-3 Accuracy:** `100.00%` | **ECE:** `0.0367` | **Min Class Recall:** `93.33%` (`blackgram` 14/15, `rice` 14/15; all other 20 classes 100%) | **Latency:** `0.137 ms/sample`.
  - **Candidate Artifact (NOT promoted):**
    - Local: `models/candidates/soil_rf_20261207/soil_crop_classifier.joblib` (`1,523,012 B`, SHA-256 `eb104f0828128748...`)
    - Drive: `MyDrive/agrinexus_training/candidates/soil_rf_20261207/soil_crop_classifier.joblib`
    - Metrics JSON: `ml/runs/soil_rf_20261207/metrics.json`
    - *Note:* If tighter probability calibration is prioritized over a 0.16% CV accuracy margin, `RF_calibrated_isotonic` reduces ECE 8× (`0.0458 → 0.0054`).

---

## Iteration Log (Append-Only)

### Iteration 0 — Honest Baseline Audit (`models/disease/best_model.pth`, Epoch 16)
- **Commit:** `ada8ae4e` | **Seed:** `42` | **Command:** `.venv/bin/python ml/disease/eval_manifest.py --splits unseen_lab field_test val test --batch-size 32 --output-dir ml/runs/iter0_baseline`
- **Status:** `unseen_lab` & `field_test` complete; `val` & `test` finishing on MPS.
- **Verified Partial Metrics:**
  - `unseen_lab` (`N=1,023`, 100% unseen by `best_model.pth`): Acc `73.12%`, Macro P `74.23%`, Macro R `74.30%`, Macro F1 `73.86%`, Min Class Recall `61.39%`, ECE `0.0425`.
  - `field_test` (`PlantDoc/test`, `N=233`, `228` unseen): Acc `77.25%` (`77.19%` on strictly unseen), Macro P `78.02%`, Macro R `76.07%`, Macro F1 `76.02%`, Min Class Recall `25.00%`, `10` classes `< 80%` recall, ECE `0.1026`.
- **Decision:** Keep as honest baseline; do not promote. Blocked on Colab for Iter 1 GPU training; self-contained Colab notebook + Drive bundle prepared.
