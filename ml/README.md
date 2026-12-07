# AgriNexus AI — Machine Learning Pipelines (`ml/`)

This directory contains the offline training, evaluation, and inference code for AgriNexus AI's four ML modules. Large datasets and binary model weights are intentionally excluded from Git; this guide documents every expected local path and how to produce or fetch each artifact.

---

## 1. Environment & Dependencies

- **Runtime inference** (used by the FastAPI backend):
  ```bash
  .venv/bin/pip install -r apps/backend/requirements.txt
  ```
- **Training & evaluation** (adds `albumentations`, `torchmetrics`, `tqdm`):
  ```bash
  .venv/bin/pip install -r ml/requirements-train.txt
  ```

---

## 2. Canonical Runtime Weights (`MODEL_DIR`)

The backend resolves disease-detection checkpoints via the `MODEL_DIR` environment variable (defaulting to `./models` → `./models/disease/`):

| Artifact | Canonical Path | Purpose |
|---|---|---|
| `best_model.pth` | `models/disease/best_model.pth` | 61-class ConvNeXt-Base leaf disease classifier |
| `gate1_model.pth` | `models/disease/gate1_model.pth` | Binary Gate-1 crop-vs-non-crop filter |
| `class_mapping.json` | `models/disease/class_mapping.json` | Class index → `(crop, disease)` mapping |

On a fresh clone, download and SHA-256 verify the canonical artifacts with:

```bash
python scripts/fetch_models.py --base-url <MODEL_HOST_BASE_URL>
# Or verify existing local weights without downloading:
python scripts/fetch_models.py --verify-only
```

---

## 3. Pipelines & Missing Local Paths

### A. Crop Disease Classification (`ml/disease/`)
- **Configs:**
  - `ml/disease/config.yaml` — canonical runtime/evaluation config (`MODEL_DIR` / `models/disease/`)
  - `ml/disease/config_fast.yaml` — Stage 1 Colab training (epochs 1–19)
  - `ml/disease/config_full.yaml` — Stage 2 Colab fine-tuning (epochs 19–50)
- **Expected local datasets (gitignored):**
  - `leaf_dataset/unified/` — class-structured training/validation leaf images
  - `sample images/` — out-of-distribution (OOD) distractor images used by `ml/disease/evaluate.py`
- **How to train & evaluate:**
  - Use the Google Drive-backed notebook `colab_train_v2.ipynb` (recommended), or run locally:
    ```bash
    python ml/disease/train.py --config ml/disease/config_fast.yaml --output-dir models/disease --device cuda
    python ml/disease/evaluate.py \
      --checkpoint models/disease/best_model.pth \
      --gate1-checkpoint models/disease/gate1_model.pth \
      --config ml/disease/config.yaml
    ```
  - **NVIDIA T4 GPU note:** T4 GPUs do not support native `bfloat16`. If training with `ml/disease/config.yaml` on a T4, switch `"bfloat16"` to `"float16"` before launching `train.py`.

### B. Binary Crop Gate (`ml/crop_gate/`)
- **Missing dataset paths** (referenced by `ml/crop_gate/config.yaml`, `train.py`, `evaluate.py`):
  - `ml/datasets/crop_gate/positive/` — real crop leaf images (e.g., sampled from `leaf_dataset/unified/`)
  - `ml/datasets/crop_gate/negative/` — non-crop distractor images (objects, people, buildings, indoor scenes)
  - `ml/datasets/test/positive/` and `ml/datasets/test/ood/` — held-out test splits for `ml/crop_gate/evaluate.py`
- **Missing checkpoint path:**
  - `ml/crop_gate/checkpoints/best_crop_gate.pt` (only `crop_gate_training_report.json` is tracked in git)
- **How to produce:**
  1. Populate `ml/datasets/crop_gate/{positive,negative}` (and optional `ml/datasets/test/{positive,ood}`).
  2. Run:
     ```bash
     python ml/crop_gate/train.py --config ml/crop_gate/config.yaml
     python ml/crop_gate/evaluate.py --checkpoint ml/crop_gate/checkpoints/best_crop_gate.pt
     ```
  3. To deploy the newly trained Gate-1 weights for backend inference, export/copy them to `models/disease/gate1_model.pth` (matching the format expected by `ml/disease/inference.py`).

### C. Sentinel-1 SAR Satellite Analytics (`ml/satellite/`)
- **Runtime usage:** `ml/satellite/preprocessing/calibration.py` (`calculate_sar_indices`) and `ml/satellite/features.py` are imported directly at runtime by `apps/backend/app/services/sar/processor.py`.
- **Missing training CSV & checkpoint paths** (referenced by `ml/satellite/train.py`):
  - `ml/datasets/processed/sar_features.csv`
  - `ml/satellite/checkpoints/sar_training_report.json`
- **How to produce:**
  1. Extract per-field Sentinel-1 backscatter series and compute calibrated features using `ml/satellite/preprocessing/calibration.py` and `ml/satellite/features.py`.
  2. Export a CSV at `ml/datasets/processed/sar_features.csv` containing the feature columns defined in `ml/satellite/config.yaml`:
     - Spatial backscatter metrics: `vv_mean_db`, `vh_mean_db`, `vv_vh_ratio`, `cross_ratio_vh_vv`, `vv_std`, `vh_std`, `radar_vegetation_index`
     - Temporal metrics: `delta_vv`, `delta_vh`, `delta_ratio`, `rolling_mean_30d`, `anomaly_z_score`
     - Ground-truth anomaly/health label column
  3. Run `python ml/satellite/train.py --config ml/satellite/config.yaml --data-file ml/datasets/processed/sar_features.csv`. *(Note: `ml/satellite/train.py` is currently a scaffold that writes a `BLOCKED` report to `ml/satellite/checkpoints/sar_training_report.json` until labeled SAR CSV data is supplied.)*

### D. Soil-to-Crop Classifier (`ml/soil/`)
- **Expected local dataset (gitignored):**
  - `datasets/soil recommendation/Crop_recommendation.csv` (columns: `N`, `P`, `K`, `temperature`, `humidity`, `ph`, `rainfall`, `label`)
- **How to produce the backend artifact:**
  ```bash
  python ml/soil/train.py
  ```
  This writes `apps/backend/app/services/artifacts/soil_crop_classifier.joblib` and `soil_crop_classifier.report.json`, which are loaded at runtime by `apps/backend/app/services/soil_prediction.py`.
