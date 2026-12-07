#!/usr/bin/env python3
"""
AgriNexus AI — Leak-Free Manifest Training & Calibration Engine (Colab GPU Ready)

Designed for unattended, disconnect-resilient Google Colab training backed by Drive:
  - Trains strictly on the verified leak-free grouped split (ml/runs/clean_split/manifest.csv)
  - Trains from clean ImageNet-1K weights by default (zero leakage from prior models)
  - Supports sqrt-inverse class weighting + optional WeightedRandomSampler for 2,478x imbalance
  - Supports field-style Albumentations augmentation (light/medium/heavy) + MixUp/CutMix
  - Supports head-warmup epochs (--freeze-backbone-epochs), progressive resizing (--image-size),
    and disabling MixUp/CutMix in final fine-tuning epochs (--mixup-off-last)
  - Logs batch-level progress + ETA every 100 steps for active Colab polling
  - Saves a FULL resumable checkpoint EVERY epoch (model, optimizer, scheduler, scaler,
    epoch, best_val_macro_f1, Python/NumPy/PyTorch RNG state) directly to --output-dir
  - Fits post-hoc Temperature Scaling (L-BFGS on validation NLL) for honest calibration
  - NEVER overwrites models/disease/ — writes candidates only to --output-dir
"""

import argparse
import csv
import hashlib
import json
import logging
import os
import random
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
from PIL import Image
import torch
import torch.nn as nn
import torch.nn.functional as F
from torch.utils.data import DataLoader, Dataset, WeightedRandomSampler
from sklearn.metrics import accuracy_score, precision_recall_fscore_support
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from ml.disease.dataset import load_class_mapping
from ml.disease.model import build_model, get_parameter_groups
from ml.disease.train import CombinedFocalCELoss, MixupCutmixCollator
from ml.disease.transforms import get_training_transforms, get_validation_transforms

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[logging.StreamHandler(sys.stdout)],
)
logger = logging.getLogger("AgriNexusCleanTrain")


def seed_everything(seed: int) -> None:
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(seed)


def capture_rng_state() -> Dict[str, Any]:
    state: Dict[str, Any] = {
        "python": random.getstate(),
        "numpy": np.random.get_state(),
        "torch_cpu": torch.get_rng_state(),
    }
    if torch.cuda.is_available():
        state["torch_cuda"] = torch.cuda.get_rng_state_all()
    return state


def restore_rng_state(state: Optional[Dict[str, Any]]) -> None:
    if not state:
        return
    try:
        random.setstate(state["python"])
        np.random.set_state(state["numpy"])
        torch.set_rng_state(state["torch_cpu"])
        if torch.cuda.is_available() and "torch_cuda" in state:
            torch.cuda.set_rng_state_all(state["torch_cuda"])
    except Exception as exc:
        logger.warning("Could not fully restore RNG state: %s", exc)


class CleanManifestDataset(Dataset):
    def __init__(self, rows: List[Dict[str, Any]], data_root: Path, transform=None):
        self.rows = rows
        self.data_root = data_root
        self.transform = transform

    def __len__(self) -> int:
        return len(self.rows)

    def __getitem__(self, idx: int) -> Tuple[torch.Tensor, int]:
        r = self.rows[idx]
        p = self.data_root / r["target_rel"]
        if not p.is_file() and r.get("colab_rel"):
            p = self.data_root / r["colab_rel"]
        label = int(r["class_idx"])
        with Image.open(p) as im:
            arr = np.array(im.convert("RGB"), dtype=np.uint8)
        if self.transform is not None:
            out = self.transform(image=arr)
            tensor = out["image"]
        else:
            tensor = torch.from_numpy(arr.transpose(2, 0, 1)).float() / 255.0
        return tensor, label


def compute_sqrt_class_weights(
    rows: List[Dict[str, Any]], num_classes: int, clamp_min: float = 0.25, clamp_max: float = 6.0
) -> torch.Tensor:
    counts = Counter(int(r["class_idx"]) for r in rows)
    raw = []
    for c in range(num_classes):
        cnt = counts.get(c, 0)
        raw.append(1.0 / np.sqrt(cnt) if cnt > 0 else 1.0)
    mean_w = float(np.mean(raw))
    norm = [w / mean_w for w in raw]
    return torch.tensor(norm, dtype=torch.float32).clamp(min=clamp_min, max=clamp_max)


def build_balanced_sampler(rows: List[Dict[str, Any]], power: float = 0.5) -> WeightedRandomSampler:
    counts = Counter(int(r["class_idx"]) for r in rows)
    sample_weights = [1.0 / (counts[int(r["class_idx"])] ** power) for r in rows]
    return WeightedRandomSampler(
        weights=torch.DoubleTensor(sample_weights),
        num_samples=len(rows),
        replacement=True,
    )


def fit_temperature(logits: torch.Tensor, labels: torch.Tensor) -> float:
    """Fits scalar temperature T > 0 on validation logits by minimizing NLL."""
    log_t = nn.Parameter(torch.zeros(1))
    opt = torch.optim.LBFGS([log_t], lr=0.1, max_iter=50)

    def closure():
        opt.zero_grad()
        t = torch.exp(log_t).clamp(0.1, 10.0)
        loss = F.cross_entropy(logits / t, labels)
        loss.backward()
        return loss

    opt.step(closure)
    return float(torch.exp(log_t).clamp(0.1, 10.0).item())


def set_backbone_trainable(model: nn.Module, trainable: bool) -> None:
    if hasattr(model, "features"):
        for p in model.features.parameters():
            p.requires_grad = trainable
    if hasattr(model, "classifier"):
        for p in model.classifier.parameters():
            p.requires_grad = True


@torch.no_grad()
def evaluate_loader(
    model: nn.Module,
    loader: DataLoader,
    device: torch.device,
    amp_dtype: torch.dtype,
    use_amp: bool,
) -> Dict[str, Any]:
    model.eval()
    all_logits = []
    all_targets = []
    for x, y in loader:
        x = x.to(device, non_blocking=True)
        with torch.amp.autocast(device_type=device.type, dtype=amp_dtype, enabled=use_amp):
            logits = model(x)
        all_logits.append(logits.float().cpu())
        all_targets.append(y.long().cpu())

    logits_cat = torch.cat(all_logits, dim=0)
    targets_cat = torch.cat(all_targets, dim=0)
    probs = F.softmax(logits_cat, dim=-1).numpy()
    y_true = targets_cat.numpy()
    y_pred = np.argmax(probs, axis=1)

    present = sorted(set(y_true.tolist()))
    p_arr, r_arr, f1_arr, _ = precision_recall_fscore_support(
        y_true, y_pred, labels=present, average=None, zero_division=0
    )
    val_loss = float(F.cross_entropy(logits_cat, targets_cat).item())
    return {
        "val_loss": round(val_loss, 4),
        "val_acc": round(float(accuracy_score(y_true, y_pred)), 4),
        "val_macro_p": round(float(np.mean(p_arr)), 4),
        "val_macro_r": round(float(np.mean(r_arr)), 4),
        "val_macro_f1": round(float(np.mean(f1_arr)), 4),
        "val_min_class_recall": round(float(np.min(r_arr)), 4),
        "val_classes_below_80": int(np.sum(r_arr < 0.80)),
        "logits": logits_cat,
        "targets": targets_cat,
    }


def main():
    parser = argparse.ArgumentParser(description="Leak-free manifest ConvNeXt-Base trainer for Colab")
    parser.add_argument("--config", type=str, required=True)
    parser.add_argument("--manifest", type=str, default="ml/runs/clean_split/manifest.csv")
    parser.add_argument("--data-root", type=str, default=".")
    parser.add_argument("--class-mapping", type=str, default="models/disease/class_mapping.json")
    parser.add_argument("--output-dir", type=str, required=True)
    parser.add_argument("--init-from", type=str, default=None, help="Optional clean checkpoint to warm-start from")
    parser.add_argument("--resume", type=str, default=None, help="Resume full training state from last_epoch.pth")
    parser.add_argument("--device", type=str, default="cuda")
    parser.add_argument("--max-epochs", type=int, default=None)
    parser.add_argument("--image-size", type=int, default=None)
    parser.add_argument("--batch-size", type=int, default=None)
    parser.add_argument("--aug-severity", type=str, default=None)
    parser.add_argument("--freeze-backbone-epochs", type=int, default=None)
    parser.add_argument("--mixup-off-last", type=int, default=0, help="Disable MixUp/CutMix in final N epochs")
    parser.add_argument("--backbone-lr", type=float, default=None)
    parser.add_argument("--head-lr", type=float, default=None)
    parser.add_argument("--sampler-power", type=float, default=None)
    parser.add_argument("--no-sampler", action="store_true")
    parser.add_argument("--num-workers", type=int, default=2)
    args = parser.parse_args()

    out_dir = Path(args.output_dir).resolve()
    prod_dir = (REPO_ROOT / "models" / "disease").resolve()
    if out_dir == prod_dir:
        raise RuntimeError("SAFETY BLOCK: --output-dir cannot be models/disease/. Use models/candidates/<run_id>/.")
    out_dir.mkdir(parents=True, exist_ok=True)

    with open(args.config, "r", encoding="utf-8") as f:
        cfg = yaml.safe_load(f)

    tcfg = cfg["training"]
    mcfg = cfg["model"]
    seed = int(tcfg.get("seed", 42))
    seed_everything(seed)

    if torch.cuda.is_available():
        torch.backends.cudnn.benchmark = True

    device = torch.device(args.device if torch.cuda.is_available() or args.device != "cuda" else "cpu")
    amp_dtype = torch.bfloat16 if str(tcfg.get("amp_dtype", "float16")) == "bfloat16" else torch.float16
    use_amp = device.type == "cuda"

    classes, _ = load_class_mapping(args.class_mapping)
    num_classes = len(classes)
    data_root = Path(args.data_root).resolve()

    with open(args.manifest, "r", encoding="utf-8") as f:
        all_rows = list(csv.DictReader(f))
    train_rows = [r for r in all_rows if r["split"] == "train"]
    val_rows = [r for r in all_rows if r["split"] == "val"]

    image_size = int(args.image_size or mcfg.get("image_size", 384))
    batch_size = int(args.batch_size or tcfg.get("batch_size", 32))
    aug_severity = str(args.aug_severity or tcfg.get("aug_severity", "heavy"))
    total_epochs = int(args.max_epochs or tcfg.get("epochs", 12))
    freeze_ep = int(args.freeze_backbone_epochs if args.freeze_backbone_epochs is not None else tcfg.get("freeze_backbone_epochs", 1))
    backbone_lr = float(args.backbone_lr or tcfg.get("backbone_lr", 5e-5))
    head_lr = float(args.head_lr or tcfg.get("head_lr", 5e-4))
    use_sampler = (not args.no_sampler) and bool(tcfg.get("balanced_sampler", True))
    sampler_power = float(args.sampler_power if args.sampler_power is not None else tcfg.get("sampler_power", 0.5))

    logger.info(
        "Config: train=%d val=%d img=%d bs=%d epochs=%d freeze_ep=%d aug=%s sampler=%s(p=%.2f) lr=(bb=%.1e,hd=%.1e) mixup_off_last=%d",
        len(train_rows), len(val_rows), image_size, batch_size, total_epochs, freeze_ep,
        aug_severity, use_sampler, sampler_power, backbone_lr, head_lr, args.mixup_off_last,
    )

    train_tf = get_training_transforms(image_size=image_size, severity=aug_severity)
    val_tf = get_validation_transforms(image_size=image_size)
    train_ds = CleanManifestDataset(train_rows, data_root, transform=train_tf)
    val_ds = CleanManifestDataset(val_rows, data_root, transform=val_tf)

    sampler = build_balanced_sampler(train_rows, power=sampler_power) if use_sampler else None
    collator_mix = MixupCutmixCollator(
        num_classes=num_classes,
        mixup_alpha=float(tcfg.get("mixup_alpha", 0.2)),
        cutmix_alpha=float(tcfg.get("cutmix_alpha", 1.0)),
        cutmix_prob=float(tcfg.get("cutmix_prob", 0.3)),
    )

    def make_train_loader(use_mixup: bool) -> DataLoader:
        return DataLoader(
            train_ds,
            batch_size=batch_size,
            sampler=sampler,
            shuffle=(sampler is None),
            num_workers=args.num_workers,
            pin_memory=(device.type == "cuda"),
            persistent_workers=(args.num_workers > 0),
            collate_fn=(collator_mix if use_mixup else None),
            drop_last=True,
        )

    val_loader = DataLoader(
        val_ds,
        batch_size=batch_size,
        shuffle=False,
        num_workers=args.num_workers,
        pin_memory=(device.type == "cuda"),
        persistent_workers=(args.num_workers > 0),
    )

    init_desc = "ImageNet-1K clean pretrained weights (zero prior leakage)" if not (args.init_from or args.resume) else (args.resume or args.init_from)
    logger.info("Initializing ConvNeXt-Base from: %s", init_desc)
    model = build_model(
        backbone=str(mcfg.get("backbone", "convnext_base")),
        num_classes=num_classes,
        pretrained=bool(mcfg.get("pretrained", True)) and not (args.init_from or args.resume),
        drop_path_rate=float(mcfg.get("drop_path_rate", 0.3)),
        checkpoint_path=args.init_from if (args.init_from and not args.resume) else None,
    ).to(device)

    class_weights = compute_sqrt_class_weights(train_rows, num_classes).to(device)
    criterion = CombinedFocalCELoss(
        alpha=float(tcfg.get("ce_weight", 0.6)),
        beta=float(tcfg.get("focal_weight", 0.4)),
        label_smoothing=float(tcfg.get("label_smoothing", 0.05)),
        gamma=float(tcfg.get("focal_gamma", 2.0)),
        class_weights=class_weights,
    )

    param_groups = get_parameter_groups(
        model,
        base_lr=backbone_lr,
        head_lr=head_lr,
        weight_decay_backbone=float(tcfg.get("weight_decay_backbone", 0.05)),
        weight_decay_head=float(tcfg.get("weight_decay_head", 1e-4)),
        layer_decay=float(tcfg.get("layer_lr_decay", 0.85)),
    )
    optimizer = torch.optim.AdamW(param_groups)
    scheduler = torch.optim.lr_scheduler.CosineAnnealingLR(
        optimizer, T_max=max(1, total_epochs), eta_min=float(tcfg.get("eta_min", 1e-6))
    )
    scaler = torch.amp.GradScaler(device.type, enabled=(use_amp and amp_dtype == torch.float16))

    start_epoch = 1
    best_val_f1 = -1.0
    no_improve = 0
    patience = int(tcfg.get("early_stopping_patience", 4))

    if args.resume and os.path.isfile(args.resume):
        logger.info("Resuming full training state from %s", args.resume)
        ckpt = torch.load(args.resume, map_location=device, weights_only=False)
        model.load_state_dict(ckpt["model_state_dict"])
        optimizer.load_state_dict(ckpt["optimizer_state_dict"])
        scheduler.load_state_dict(ckpt["scheduler_state_dict"])
        if ckpt.get("scaler_state_dict"):
            scaler.load_state_dict(ckpt["scaler_state_dict"])
        start_epoch = int(ckpt["epoch"]) + 1
        best_val_f1 = float(ckpt.get("best_val_macro_f1", -1.0))
        no_improve = int(ckpt.get("no_improve", 0))
        restore_rng_state(ckpt.get("rng_state"))
        logger.info("Resumed at epoch %d (best_val_macro_f1=%.4f)", start_epoch, best_val_f1)

    log_csv = out_dir / "epoch_log.csv"
    if not log_csv.exists():
        with log_csv.open("w", newline="", encoding="utf-8") as f:
            csv.writer(f).writerow([
                "epoch", "image_size", "frozen_bb", "mixup_on", "train_loss", "val_loss",
                "val_acc", "val_macro_p", "val_macro_r", "val_macro_f1",
                "val_min_class_recall", "val_classes_below_80", "lr_head", "epoch_time_sec",
            ])

    grad_clip = float(tcfg.get("grad_clip_norm", 1.0))
    train_loader_mix = make_train_loader(use_mixup=True)
    train_loader_nomix = make_train_loader(use_mixup=False) if args.mixup_off_last > 0 else None

    for epoch in range(start_epoch, total_epochs + 1):
        t0 = time.perf_counter()
        frozen = epoch <= freeze_ep
        set_backbone_trainable(model, trainable=not frozen)
        mixup_on = not (args.mixup_off_last > 0 and epoch > total_epochs - args.mixup_off_last)
        loader = train_loader_mix if mixup_on else train_loader_nomix

        model.train()
        running_loss = 0.0
        steps = 0
        total_steps = len(loader)
        for batch_idx, (x, y_tgt) in enumerate(loader, 1):
            x = x.to(device, non_blocking=True)
            y_tgt = y_tgt.to(device, non_blocking=True)
            optimizer.zero_grad(set_to_none=True)
            with torch.amp.autocast(device_type=device.type, dtype=amp_dtype, enabled=use_amp):
                logits = model(x)
                loss = criterion(logits, y_tgt)
            if not torch.isfinite(loss):
                continue
            scaler.scale(loss).backward()
            scaler.unscale_(optimizer)
            torch.nn.utils.clip_grad_norm_(model.parameters(), grad_clip)
            scaler.step(optimizer)
            scaler.update()
            running_loss += float(loss.item())
            steps += 1
            if batch_idx % 100 == 0 or batch_idx == total_steps:
                el = time.perf_counter() - t0
                eta = (el / batch_idx) * (total_steps - batch_idx)
                logger.info(
                    "  Ep %02d [%4d/%4d] loss=%.4f elapsed=%.0fs eta=%.0fs",
                    epoch, batch_idx, total_steps, running_loss / max(1, steps), el, eta,
                )

        scheduler.step()
        train_loss = running_loss / max(1, steps)
        val_res = evaluate_loader(model, val_loader, device, amp_dtype, use_amp)
        dt = time.perf_counter() - t0
        lr_head = optimizer.param_groups[-1]["lr"]

        logger.info(
            "EPOCH %02d/%02d | img=%d | frozen=%s | mix=%s | train_loss=%.4f | val_loss=%.4f | "
            "val_acc=%.4f | val_macro_P=%.4f | val_macro_R=%.4f | val_macro_F1=%.4f | "
            "min_cls_R=%.4f | <80%%_cls=%d | time=%.1fs",
            epoch, total_epochs, image_size, frozen, mixup_on, train_loss, val_res["val_loss"],
            val_res["val_acc"], val_res["val_macro_p"], val_res["val_macro_r"],
            val_res["val_macro_f1"], val_res["val_min_class_recall"],
            val_res["val_classes_below_80"], dt,
        )

        with log_csv.open("a", newline="", encoding="utf-8") as f:
            csv.writer(f).writerow([
                epoch, image_size, int(frozen), int(mixup_on), round(train_loss, 4),
                val_res["val_loss"], val_res["val_acc"], val_res["val_macro_p"],
                val_res["val_macro_r"], val_res["val_macro_f1"],
                val_res["val_min_class_recall"], val_res["val_classes_below_80"],
                f"{lr_head:.2e}", round(dt, 2),
            ])

        improved = val_res["val_macro_f1"] > best_val_f1 + float(tcfg.get("early_stopping_min_delta", 0.001))
        if improved:
            best_val_f1 = val_res["val_macro_f1"]
            no_improve = 0
            temperature = fit_temperature(val_res["logits"], val_res["targets"])
            best_payload = {
                "epoch": epoch,
                "image_size": image_size,
                "model_state_dict": model.state_dict(),
                "val_macro_f1": val_res["val_macro_f1"],
                "val_acc": val_res["val_acc"],
                "val_min_class_recall": val_res["val_min_class_recall"],
                "temperature": round(temperature, 4),
                "num_classes": num_classes,
                "config": cfg,
            }
            torch.save(best_payload, out_dir / "best_model.pth")
            logger.info("  -> NEW BEST saved (val_macro_f1=%.4f, val_acc=%.4f, T=%.4f)", best_val_f1, val_res["val_acc"], temperature)
        else:
            no_improve += 1

        last_payload = {
            "epoch": epoch,
            "image_size": image_size,
            "model_state_dict": model.state_dict(),
            "optimizer_state_dict": optimizer.state_dict(),
            "scheduler_state_dict": scheduler.state_dict(),
            "scaler_state_dict": scaler.state_dict(),
            "best_val_macro_f1": best_val_f1,
            "no_improve": no_improve,
            "rng_state": capture_rng_state(),
            "num_classes": num_classes,
            "config": cfg,
        }
        torch.save(last_payload, out_dir / "last_epoch.pth")

        if not frozen and no_improve >= patience:
            logger.info("Early stopping triggered after %d non-improving epochs.", no_improve)
            break

    best_path = out_dir / "best_model.pth"
    summary = {
        "completed_utc": datetime.now(timezone.utc).isoformat(),
        "best_val_macro_f1": best_val_f1,
        "best_checkpoint": str(best_path) if best_path.exists() else None,
        "best_sha256": hashlib.sha256(best_path.read_bytes()).hexdigest() if best_path.exists() else None,
        "config": cfg,
    }
    (out_dir / "training_summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    logger.info("Training complete. Best val_macro_f1=%.4f", best_val_f1)


if __name__ == "__main__":
    main()
