#!/usr/bin/env python3
"""
AgriNexus AI — Reproducible Manifest-Based Evaluation Harness (Inference Only)
Evaluates a ConvNeXt-Base checkpoint (+ optional Gate-1 MobileNetV3-Small) against
a clean, leak-free grouped split manifest (ml/runs/clean_split/manifest.csv).

Outputs:
  - Overall, lab-only, field-only, and strictly-unseen metrics
  - Per-class precision / recall / F1 / support (all 61 classes)
  - Full confusion matrix + top confusion pairs + worst-5 class example errors
  - 15-bin Expected Calibration Error (ECE) & Maximum Calibration Error (MCE)
  - Separate PlantDoc field_test report (never merged into lab numbers)
  - OOD evaluation on sample images/ (Gate-1 P(leaf), Gate-2 energy/entropy)
  - Single-image inference latency (ms)
"""

import argparse
import csv
import hashlib
import json
import os
import subprocess
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
from PIL import Image
import torch
import torch.nn.functional as F
from torch.utils.data import DataLoader, Dataset
from torchvision import transforms as T
from sklearn.metrics import (
    accuracy_score,
    confusion_matrix,
    precision_recall_fscore_support,
    roc_auc_score,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from ml.disease.model import (
    build_binary_gate,
    build_model,
    compute_energy_score,
    compute_shannon_entropy,
)
from ml.disease.dataset import load_class_mapping, VALID_IMAGE_EXTENSIONS


class ManifestDataset(Dataset):
    def __init__(self, rows: List[Dict[str, Any]], repo_root: Path, image_size: int = 384):
        self.rows = rows
        self.repo_root = repo_root
        self.tf = T.Compose([
            T.Resize((image_size, image_size)),
            T.ToTensor(),
            T.Normalize(mean=(0.485, 0.456, 0.406), std=(0.229, 0.224, 0.225)),
        ])

    def __len__(self) -> int:
        return len(self.rows)

    def __getitem__(self, idx: int):
        r = self.rows[idx]
        p = self.repo_root / r["target_rel"]
        if not p.is_file() and r.get("colab_rel"):
            p = self.repo_root / r["colab_rel"]
        with Image.open(p) as im:
            x = self.tf(im.convert("RGB"))
        return x, int(r["class_idx"]), idx


def compute_ece_mce(probs: np.ndarray, y_true: np.ndarray, n_bins: int = 15) -> Tuple[float, float]:
    preds = np.argmax(probs, axis=1)
    confs = np.max(probs, axis=1)
    correct = (preds == y_true).astype(np.float64)
    bins = np.linspace(0.0, 1.0, n_bins + 1)
    ece = 0.0
    mce = 0.0
    n = len(y_true)
    if n == 0:
        return 0.0, 0.0
    for i in range(n_bins):
        lo, hi = bins[i], bins[i + 1]
        mask = (confs >= lo) & ((confs < hi) if i < n_bins - 1 else (confs <= hi))
        cnt = int(np.sum(mask))
        if cnt > 0:
            gap = abs(float(np.mean(correct[mask])) - float(np.mean(confs[mask])))
            ece += (cnt / n) * gap
            mce = max(mce, gap)
    return round(float(ece), 4), round(float(mce), 4)


def summarize_subset(
    rows: List[Dict[str, Any]],
    probs: np.ndarray,
    logits: np.ndarray,
    classes: List[str],
    include_cm: bool = False,
) -> Dict[str, Any]:
    if len(rows) == 0:
        return {"n": 0}
    y_true = np.array([int(r["class_idx"]) for r in rows], dtype=np.int64)
    y_pred = np.argmax(probs, axis=1)
    present_labels = sorted(set(y_true.tolist()))
    p_arr, r_arr, f1_arr, sup_arr = precision_recall_fscore_support(
        y_true, y_pred, labels=present_labels, average=None, zero_division=0
    )
    acc = float(accuracy_score(y_true, y_pred))
    macro_p = float(np.mean(p_arr))
    macro_r = float(np.mean(r_arr))
    macro_f1 = float(np.mean(f1_arr))
    ece, mce = compute_ece_mce(probs, y_true, n_bins=15)

    per_class = []
    for idx, pi, ri, f1i, si in zip(present_labels, p_arr, r_arr, f1_arr, sup_arr):
        per_class.append({
            "class_idx": int(idx),
            "class_name": classes[idx],
            "precision": round(float(pi), 4),
            "recall": round(float(ri), 4),
            "f1": round(float(f1i), 4),
            "support": int(si),
        })

    below_80 = [c for c in per_class if c["recall"] < 0.80]
    worst_10 = sorted(per_class, key=lambda d: (d["recall"], d["f1"], -d["support"]))[:10]

    # Top confusion pairs (off-diagonal)
    conf_pairs = Counter()
    errors_by_true = defaultdict(list)
    for i, (yt, yp) in enumerate(zip(y_true, y_pred)):
        if yt != yp:
            conf_pairs[(classes[yt], classes[yp])] += 1
            if len(errors_by_true[classes[yt]]) < 5:
                errors_by_true[classes[yt]].append({
                    "file": rows[i]["target_rel"],
                    "true": classes[yt],
                    "pred": classes[yp],
                    "pred_conf": round(float(probs[i, yp]), 4),
                    "true_prob": round(float(probs[i, yt]), 4),
                })

    worst5_examples = {
        c["class_name"]: errors_by_true[c["class_name"]]
        for c in worst_10[:5]
    }

    out: Dict[str, Any] = {
        "n": int(len(rows)),
        "num_present_classes": int(len(present_labels)),
        "accuracy": round(acc, 4),
        "macro_precision": round(macro_p, 4),
        "macro_recall": round(macro_r, 4),
        "macro_f1": round(macro_f1, 4),
        "min_class_recall": round(float(np.min(r_arr)), 4),
        "classes_below_80_recall_count": len(below_80),
        "classes_below_80_recall": below_80,
        "ece_15bin": ece,
        "mce_15bin": mce,
        "worst_10_classes": worst_10,
        "top_20_confusions": [
            {"true": t, "pred": p, "count": cnt}
            for (t, p), cnt in conf_pairs.most_common(20)
        ],
        "worst_5_error_examples": worst5_examples,
        "per_class": per_class,
    }
    if include_cm:
        out["confusion_matrix_labels"] = [classes[i] for i in present_labels]
        out["confusion_matrix"] = confusion_matrix(y_true, y_pred, labels=present_labels).tolist()
    return out


@torch.no_grad()
def run_inference_on_rows(
    model: torch.nn.Module,
    rows: List[Dict[str, Any]],
    repo_root: Path,
    device: torch.device,
    batch_size: int = 32,
    image_size: int = 384,
    temperature: float = 1.0,
) -> Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    ds = ManifestDataset(rows, repo_root, image_size=image_size)
    loader = DataLoader(ds, batch_size=batch_size, shuffle=False, num_workers=0)
    all_logits = []
    all_probs = []
    all_energy = []
    all_entropy = []
    use_amp = device.type in ("cuda", "mps")
    for x, _, _ in loader:
        x = x.to(device)
        with torch.amp.autocast(device_type=device.type, dtype=torch.float16, enabled=use_amp):
            logits = model(x)
        logits_f32 = logits.float() / float(temperature)
        probs = F.softmax(logits_f32, dim=-1)
        energy = compute_energy_score(logits_f32, T=1.0)
        entropy = compute_shannon_entropy(probs)
        all_logits.append(logits_f32.cpu().numpy())
        all_probs.append(probs.cpu().numpy())
        all_energy.append(energy.cpu().numpy())
        all_entropy.append(entropy.cpu().numpy())
    return (
        np.concatenate(all_probs, axis=0),
        np.concatenate(all_logits, axis=0),
        np.concatenate(all_energy, axis=0),
        np.concatenate(all_entropy, axis=0),
    )


def main():
    parser = argparse.ArgumentParser(description="Evaluate disease model on clean manifest splits")
    parser.add_argument("--checkpoint", type=str, default="models/disease/best_model.pth")
    parser.add_argument("--gate1-checkpoint", type=str, default="models/disease/gate1_model.pth")
    parser.add_argument("--class-mapping", type=str, default="models/disease/class_mapping.json")
    parser.add_argument("--manifest", type=str, default="ml/runs/clean_split/manifest.csv")
    parser.add_argument("--data-root", type=str, default=None)
    parser.add_argument("--ood-dir", type=str, default="sample images")
    parser.add_argument("--splits", nargs="+", default=["val", "test", "field_test", "unseen_lab"])
    parser.add_argument("--batch-size", type=int, default=32)
    parser.add_argument("--temperature", type=float, default=1.0)
    parser.add_argument("--output-dir", type=str, default="ml/runs/iter0_baseline")
    parser.add_argument("--device", type=str, default=None)
    args = parser.parse_args()

    if args.device:
        device = torch.device(args.device)
    elif torch.cuda.is_available():
        device = torch.device("cuda")
    elif hasattr(torch.backends, "mps") and torch.backends.mps.is_available():
        device = torch.device("mps")
    else:
        device = torch.device("cpu")

    data_root = Path(args.data_root).resolve() if args.data_root else REPO_ROOT
    ckpt_path = Path(args.checkpoint).resolve() if os.path.isabs(args.checkpoint) else (REPO_ROOT / args.checkpoint).resolve()
    g1_path = Path(args.gate1_checkpoint).resolve() if os.path.isabs(args.gate1_checkpoint) else (REPO_ROOT / args.gate1_checkpoint).resolve()
    cm_path = Path(args.class_mapping).resolve() if os.path.isabs(args.class_mapping) else (REPO_ROOT / args.class_mapping).resolve()
    manifest_path = Path(args.manifest).resolve() if os.path.isabs(args.manifest) else (REPO_ROOT / args.manifest).resolve()
    ood_dir = Path(args.ood_dir).resolve() if os.path.isabs(args.ood_dir) else (data_root / args.ood_dir).resolve()
    out_dir = Path(args.output_dir).resolve() if os.path.isabs(args.output_dir) else (REPO_ROOT / args.output_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    classes, _ = load_class_mapping(cm_path)
    ckpt_sha = hashlib.sha256(ckpt_path.read_bytes()).hexdigest()
    git_sha = subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], cwd=REPO_ROOT, text=True).strip()

    print(f"[Eval] device={device}, checkpoint={ckpt_path.name} (sha256={ckpt_sha[:12]}), git={git_sha}")
    model = build_model(
        backbone="convnext_base",
        num_classes=len(classes),
        pretrained=False,
        drop_path_rate=0.3,
        checkpoint_path=str(ckpt_path),
    ).to(device)
    model.eval()

    gate1 = None
    if g1_path.is_file():
        gate1 = build_binary_gate(pretrained=False, checkpoint_path=str(g1_path)).to(device)
        gate1.eval()

    with manifest_path.open(encoding="utf-8") as f:
        all_rows = list(csv.DictReader(f))

    report: Dict[str, Any] = {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "git_commit": git_sha,
        "device": str(device),
        "checkpoint": str(args.checkpoint),
        "checkpoint_sha256": ckpt_sha,
        "manifest": str(args.manifest),
        "temperature": args.temperature,
        "splits_evaluated": args.splits,
        "results": {},
    }

    # Evaluate requested splits
    id_energies_for_ood = []
    for sp in args.splits:
        t0 = time.perf_counter()
        if sp == "unseen_lab":
            rows = [r for r in all_rows if r["domain"] == "lab" and int(r["was_in_old_train"]) == 0]
        else:
            rows = [r for r in all_rows if r["split"] == sp]
        print(f"  Running inference on '{sp}' (N={len(rows)})...")
        probs, logits, energy, entropy = run_inference_on_rows(
            model, rows, data_root, device, batch_size=args.batch_size, temperature=args.temperature
        )
        elapsed = time.perf_counter() - t0
        res = summarize_subset(rows, probs, logits, classes, include_cm=(sp in ("test", "field_test", "unseen_lab")))
        res["eval_wall_sec"] = round(elapsed, 2)

        # Also split by domain and old-train leakage status for transparent reporting
        sub_breakdowns = {}
        for bname, pred_fn in [
            ("lab_only", lambda r: r["domain"] == "lab"),
            ("field_only", lambda r: r["domain"] == "field"),
            ("truly_unseen_by_iter0", lambda r: int(r["was_in_old_train"]) == 0),
            ("seen_in_old_train", lambda r: int(r["was_in_old_train"]) == 1),
        ]:
            idxs = [i for i, r in enumerate(rows) if pred_fn(r)]
            if 0 < len(idxs) < len(rows):
                sub_rows = [rows[i] for i in idxs]
                sub_summary = summarize_subset(sub_rows, probs[idxs], logits[idxs], classes, include_cm=False)
                sub_breakdowns[bname] = {
                    k: sub_summary[k]
                    for k in ("n", "num_present_classes", "accuracy", "macro_precision", "macro_recall", "macro_f1", "min_class_recall", "classes_below_80_recall_count", "ece_15bin")
                }
        res["breakdowns"] = sub_breakdowns
        report["results"][sp] = res
        if sp in ("field_test", "unseen_lab"):
            id_energies_for_ood.append(energy)
        print(
            f"    [{sp}] N={res['n']} | acc={res['accuracy']:.4f} | macro_P={res['macro_precision']:.4f} | "
            f"macro_R={res['macro_recall']:.4f} | macro_F1={res['macro_f1']:.4f} | "
            f"min_R={res['min_class_recall']:.4f} | <80%_cls={res['classes_below_80_recall_count']} | ECE={res['ece_15bin']:.4f} ({elapsed:.1f}s)"
        )
        for bk, bv in sub_breakdowns.items():
            print(f"      -> {bk:22s}: N={bv['n']:4d} | acc={bv['accuracy']:.4f} | macro_F1={bv['macro_f1']:.4f} | min_R={bv['min_class_recall']:.4f}")

    # OOD Evaluation on sample images/
    ood_files = sorted([
        p for p in ood_dir.rglob("*")
        if p.is_file() and not p.name.startswith(".") and p.suffix.lower() in VALID_IMAGE_EXTENSIONS
    ])
    tf = T.Compose([
        T.Resize((384, 384)),
        T.ToTensor(),
        T.Normalize(mean=(0.485, 0.456, 0.406), std=(0.229, 0.224, 0.225)),
    ])
    ood_details = []
    ood_energies = []
    with torch.no_grad():
        for p in ood_files:
            with Image.open(p) as im:
                x = tf(im.convert("RGB")).unsqueeze(0).to(device)
            logits = model(x).float() / float(args.temperature)
            probs = F.softmax(logits, dim=-1)[0]
            e = float(compute_energy_score(logits, T=1.0).item())
            h = float(compute_shannon_entropy(probs).item())
            top_p, top_i = float(probs.max().item()), int(probs.argmax().item())
            g1_leaf_prob = None
            if gate1 is not None:
                g1_logits = gate1(x).float()
                g1_leaf_prob = float(F.softmax(g1_logits, dim=-1)[0, 1].item())
            ood_energies.append(e)
            ood_details.append({
                "file": p.name,
                "gate1_leaf_prob": round(g1_leaf_prob, 4) if g1_leaf_prob is not None else None,
                "top1_class": classes[top_i],
                "top1_conf": round(top_p, 4),
                "bg_prob": round(float(probs[-1].item()), 4),
                "energy": round(e, 4),
                "entropy_bits": round(h, 4),
            })

    ood_summary: Dict[str, Any] = {
        "n_ood": len(ood_details),
        "gate1_rejected_at_0_80": sum(1 for d in ood_details if d["gate1_leaf_prob"] is not None and d["gate1_leaf_prob"] < 0.80),
        "convnext_bg_top1": sum(1 for d in ood_details if d["top1_class"] == "background"),
        "details": ood_details,
    }
    if id_energies_for_ood and ood_energies:
        id_e = np.concatenate(id_energies_for_ood, axis=0)
        y_ood = np.concatenate([np.zeros(len(id_e)), np.ones(len(ood_energies))])
        s_ood = np.concatenate([id_e, np.array(ood_energies)])
        ood_summary["energy_auroc_vs_unseen_id"] = round(float(roc_auc_score(y_ood, s_ood)), 4)
    report["ood"] = ood_summary

    # Single-image inference latency benchmark (10 warmup + 25 timed runs on device)
    sample_row = all_rows[0]
    sp0 = data_root / sample_row["target_rel"]
    if not sp0.is_file() and sample_row.get("colab_rel"):
        sp0 = data_root / sample_row["colab_rel"]
    with Image.open(sp0) as im:
        x_one = tf(im.convert("RGB")).unsqueeze(0).to(device)
    with torch.no_grad():
        for _ in range(5):
            _ = model(x_one)
        if device.type == "mps":
            torch.mps.synchronize()
        elif device.type == "cuda":
            torch.cuda.synchronize()
        times_ms = []
        for _ in range(25):
            t0 = time.perf_counter()
            with torch.amp.autocast(device_type=device.type, dtype=torch.float16, enabled=(device.type in ("cuda", "mps"))):
                _ = model(x_one)
            if device.type == "mps":
                torch.mps.synchronize()
            elif device.type == "cuda":
                torch.cuda.synchronize()
            times_ms.append((time.perf_counter() - t0) * 1000.0)
    report["latency_ms"] = {
        "device": str(device),
        "p50": round(float(np.median(times_ms)), 2),
        "p95": round(float(np.percentile(times_ms, 95)), 2),
        "mean": round(float(np.mean(times_ms)), 2),
    }

    out_path = out_dir / "eval_metrics.json"
    out_path.write_text(json.dumps(report, indent=2) + "\n")
    print(f"\n[Done] Saved full evaluation report to {out_path}")
    print(f"       Latency ({device}): p50={report['latency_ms']['p50']}ms, p95={report['latency_ms']['p95']}ms")
    print(f"       OOD Gate-1 rejected@0.80: {ood_summary['gate1_rejected_at_0_80']}/{ood_summary['n_ood']} | Energy AUROC={ood_summary.get('energy_auroc_vs_unseen_id')}")


if __name__ == "__main__":
    main()
