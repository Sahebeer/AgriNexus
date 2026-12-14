#!/usr/bin/env python3
"""
Upload AgriNexus PyTorch disease vision weights to a FREE Hugging Face Model repository.
(Unlike Docker Spaces, Hugging Face Model repositories are 100% free — no PRO plan required.)

Uploads:
  - models/disease/best_model.pth (334 MB ConvNeXt-Base clean checkpoint)
  - models/disease/gate1_model.pth (5.9 MB Gate-1 OOD checkpoint)
  - models/disease/class_mapping.json (38-class taxonomy mapping)

Usage:
  .venv/bin/python scripts/upload_hf_models.py
"""

from __future__ import annotations

import argparse
import getpass
import os
import sys
from pathlib import Path

from huggingface_hub import CommitOperationAdd, HfApi, get_token

REPO_ROOT = Path(__file__).resolve().parents[1]

MODEL_CARD = """---
license: mit
tags:
  - agriculture
  - plant-disease
  - convnext
  - pytorch
---

# AgriNexus AI — Plant Disease Vision Weights

Production ConvNeXt-Base and Gate-1 OOD checkpoints fetched automatically by the AgriNexus AI FastAPI backend (`scripts/fetch_models.py`).
"""


def main() -> int:
    parser = argparse.ArgumentParser(description="Upload AgriNexus ML weights to free HF Model Hub.")
    parser.add_argument("--repo-name", default="agrinexus-models", help="HF Model repo name (default: agrinexus-models)")
    parser.add_argument("--dry-run", action="store_true", help="Verify local model files without uploading")
    args = parser.parse_args()

    model_dir = REPO_ROOT / "models" / "disease"
    files = ["best_model.pth", "gate1_model.pth", "class_mapping.json"]
    ops = [CommitOperationAdd(path_in_repo="README.md", path_or_fileobj=MODEL_CARD.encode("utf-8"))]
    total_bytes = len(MODEL_CARD.encode("utf-8"))

    for fname in files:
        fpath = model_dir / fname
        if not fpath.is_file():
            print(f"Error: missing required model file {fpath}", file=sys.stderr)
            return 1
        ops.append(CommitOperationAdd(path_in_repo=fname, path_or_fileobj=str(fpath)))
        total_bytes += fpath.stat().st_size

    print(f"Prepared {len(files)} model artifacts ({total_bytes / (1024 * 1024):.1f} MB).")
    if args.dry_run:
        print("Dry-run succeeded.")
        return 0

    token = os.environ.get("HF_TOKEN") or get_token()
    if not token:
        print("\nPaste your Hugging Face WRITE token from https://huggingface.co/settings/tokens")
        token = getpass.getpass("HF Write Token (hidden): ").strip()
    if not token:
        print("Error: Hugging Face token is required.", file=sys.stderr)
        return 1

    api = HfApi(token=token)
    username = api.whoami()["name"]
    repo_id = f"{username}/{args.repo_name}"
    resolve_base = f"https://huggingface.co/{repo_id}/resolve/main"

    print(f"Creating/verifying FREE Hugging Face Model repo: https://huggingface.co/{repo_id} ...")
    api.create_repo(
        repo_id=repo_id,
        repo_type="model",
        private=False,
        exist_ok=True,
    )

    print("Uploading 340 MB weights via Hugging Face LFS (takes ~1-3 minutes)...")
    api.create_commit(
        repo_id=repo_id,
        repo_type="model",
        operations=ops,
        commit_message="Upload verified AgriNexus ConvNeXt + Gate1 disease checkpoints",
    )

    print("\n" + "=" * 72)
    print("SUCCESS! Model weights are live on Hugging Face Model Hub (100% free):")
    print(f"  Repo URL:       https://huggingface.co/{repo_id}")
    print(f"  MODEL_BASE_URL: {resolve_base}")
    print("=" * 72)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
