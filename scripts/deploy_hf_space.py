#!/usr/bin/env python3
"""
One-command Hugging Face Spaces (Docker, 16 GB RAM free) deployer for AgriNexus AI Backend.

Uploads:
  - Production Dockerfile (port 7860, non-root UID 1000, fast CPU PyTorch wheels, SQLite auto-seed)
  - Hugging Face Space README.md frontmatter
  - apps/backend/ (FastAPI gateway, 17 routers, soil RF artifact, satellite caches)
  - ml/ (inference & SAR calibration Python modules + YAML/JSON configs)
  - models/disease/ (ConvNeXt best_model.pth, gate1_model.pth, class_mapping.json via HF HTTP LFS)

Usage:
  .venv/bin/python scripts/deploy_hf_space.py
  .venv/bin/python scripts/deploy_hf_space.py --dry-run
"""

from __future__ import annotations

import argparse
import getpass
import os
import sys
from pathlib import Path
from typing import List, Tuple

from huggingface_hub import CommitOperationAdd, HfApi, get_token

REPO_ROOT = Path(__file__).resolve().parents[1]

SPACE_README = """---
title: AgriNexus AI API
emoji: 🌱
colorFrom: green
colorTo: emerald
sdk: docker
app_port: 7860
pinned: false
---

# AgriNexus AI — FastAPI + PyTorch ML Backend

Production backend for **AgriNexus AI** (`https://agrinexusai.netlify.app`).

- **API Docs (Swagger UI):** `/docs`
- **Health Check:** `/health`
"""

SPACE_DOCKERFILE = """FROM python:3.10-slim

RUN apt-get update && apt-get install -y --no-install-recommends \\
    build-essential \\
    libpq-dev \\
    libexpat1 \\
    ca-certificates \\
    curl \\
    && rm -rf /var/lib/apt/lists/*

RUN useradd -m -u 1000 user

WORKDIR /workspace

COPY apps/backend/requirements.txt /workspace/apps/backend/requirements.txt

# Install lightweight CPU PyTorch wheels first, then remaining backend requirements
RUN pip install --no-cache-dir --upgrade pip && \\
    pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu \\
        torch==2.8.0 torchvision==0.23.0 && \\
    pip install --no-cache-dir --extra-index-url https://download.pytorch.org/whl/cpu \\
        -r /workspace/apps/backend/requirements.txt

COPY --chown=user:user apps/backend /workspace/apps/backend
COPY --chown=user:user ml /workspace/ml
COPY --chown=user:user models /workspace/models

RUN chown -R user:user /workspace

USER user
ENV HOME=/home/user \\
    PATH="/home/user/.local/bin:${PATH}" \\
    PYTHONUNBUFFERED=1 \\
    DATABASE_URL="sqlite:////tmp/agrinexus.db" \\
    DEMO_MODE="true" \\
    MODEL_DIR="/workspace/models"

EXPOSE 7860

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "7860", "--app-dir", "/workspace/apps/backend"]
"""

BACKEND_SKIP_DIRS = {"__pycache__", ".pytest_cache", ".deps", "tests", ".venv", "venv"}
BACKEND_SKIP_FILES = {".env", ".DS_Store"}
BACKEND_SKIP_SUFFIXES = {".pyc", ".pyo", ".db", ".sqlite3"}

ML_SKIP_DIRS = {"__pycache__", "runs", "colab_upload", "datasets"}
ML_ALLOWED_SUFFIXES = {".py", ".yaml", ".yml", ".json"}


def collect_operations() -> Tuple[List[CommitOperationAdd], int]:
    ops: List[CommitOperationAdd] = [
        CommitOperationAdd(path_in_repo="README.md", path_or_fileobj=SPACE_README.encode("utf-8")),
        CommitOperationAdd(path_in_repo="Dockerfile", path_or_fileobj=SPACE_DOCKERFILE.encode("utf-8")),
    ]
    total_bytes = len(SPACE_README.encode("utf-8")) + len(SPACE_DOCKERFILE.encode("utf-8"))

    # 1. apps/backend/
    backend_root = REPO_ROOT / "apps" / "backend"
    for root, dirs, files in os.walk(backend_root):
        dirs[:] = [d for d in sorted(dirs) if d not in BACKEND_SKIP_DIRS]
        for fname in sorted(files):
            if fname in BACKEND_SKIP_FILES or fname.startswith("~$"):
                continue
            fpath = Path(root) / fname
            if fpath.suffix in BACKEND_SKIP_SUFFIXES:
                continue
            rel = fpath.relative_to(REPO_ROOT).as_posix()
            ops.append(CommitOperationAdd(path_in_repo=rel, path_or_fileobj=str(fpath)))
            total_bytes += fpath.stat().st_size

    # 2. ml/ runtime modules & config files only
    ml_root = REPO_ROOT / "ml"
    for root, dirs, files in os.walk(ml_root):
        dirs[:] = [d for d in sorted(dirs) if d not in ML_SKIP_DIRS]
        for fname in sorted(files):
            fpath = Path(root) / fname
            if fpath.suffix not in ML_ALLOWED_SUFFIXES:
                continue
            rel = fpath.relative_to(REPO_ROOT).as_posix()
            ops.append(CommitOperationAdd(path_in_repo=rel, path_or_fileobj=str(fpath)))
            total_bytes += fpath.stat().st_size

    # 3. models/disease/ production weights
    for fname in ("best_model.pth", "gate1_model.pth", "class_mapping.json"):
        mpath = REPO_ROOT / "models" / "disease" / fname
        if not mpath.is_file():
            raise FileNotFoundError(f"Required model artifact missing: {mpath}")
        rel = mpath.relative_to(REPO_ROOT).as_posix()
        ops.append(CommitOperationAdd(path_in_repo=rel, path_or_fileobj=str(mpath)))
        total_bytes += mpath.stat().st_size

    return ops, total_bytes


def read_local_gemini_key() -> str | None:
    env_path = REPO_ROOT / "apps" / "backend" / ".env"
    if not env_path.is_file():
        return None
    for line in env_path.read_text(encoding="utf-8", errors="ignore").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        k, v = stripped.split("=", 1)
        if k.strip() == "GEMINI_API_KEY":
            val = v.strip().strip('"').strip("'")
            if val and "YOUR_" not in val.upper() and "CHANGE_ME" not in val.upper():
                return val
    return None


def main() -> int:
    parser = argparse.ArgumentParser(description="Deploy AgriNexus AI Backend to Hugging Face Spaces.")
    parser.add_argument("--space-name", default="agrinexus-api", help="HF Space name (default: agrinexus-api)")
    parser.add_argument("--dry-run", action="store_true", help="Verify staged files without uploading")
    args = parser.parse_args()

    ops, total_bytes = collect_operations()
    print(f"Prepared {len(ops)} files ({total_bytes / (1024 * 1024):.1f} MB) for Hugging Face Space '{args.space_name}'.")

    if args.dry_run:
        heavy = [op.path_in_repo for op in ops if isinstance(op.path_or_fileobj, str) and Path(op.path_or_fileobj).stat().st_size > 1_000_000]
        print("Large artifacts (>1 MB) included via HF LFS:", heavy)
        print("Dry-run validation succeeded.")
        return 0

    token = os.environ.get("HF_TOKEN") or get_token()
    if not token:
        print("\nCreate a Hugging Face Access Token with WRITE permission at:")
        print("  https://huggingface.co/settings/tokens\n")
        token = getpass.getpass("Paste your Hugging Face WRITE token (hidden): ").strip()
    if not token:
        print("Error: Hugging Face token is required.", file=sys.stderr)
        return 1

    api = HfApi(token=token)
    user_info = api.whoami()
    username = user_info["name"]
    repo_id = f"{username}/{args.space_name}"
    space_host_slug = f"{username}-{args.space_name}".lower().replace("_", "-")
    public_api_url = f"https://{space_host_slug}.hf.space"

    print(f"Creating/verifying Docker Space: https://huggingface.co/spaces/{repo_id} ...")
    api.create_repo(
        repo_id=repo_id,
        repo_type="space",
        space_sdk="docker",
        private=False,
        exist_ok=True,
    )

    gemini_key = read_local_gemini_key()
    if gemini_key:
        try:
            api.add_space_secret(repo_id=repo_id, key="GEMINI_API_KEY", value=gemini_key)
            print("Synced GEMINI_API_KEY from local apps/backend/.env to encrypted HF Space Secrets.")
        except Exception as exc:
            print(f"Notice: could not auto-set GEMINI_API_KEY secret ({exc}); you can add it in Space Settings.")

    print("Uploading backend code + 340 MB ConvNeXt weights via Hugging Face chunked LFS (takes ~1-3 mins)...")
    api.create_commit(
        repo_id=repo_id,
        repo_type="space",
        operations=ops,
        commit_message="Deploy AgriNexus AI FastAPI + PyTorch ML backend",
    )

    print("\n" + "=" * 72)
    print("SUCCESS! Your Hugging Face Space is now building (takes ~3-4 minutes):")
    print(f"  Build Logs:  https://huggingface.co/spaces/{repo_id}")
    print(f"  Health URL:  {public_api_url}/health")
    print(f"  Backend URL: {public_api_url}")
    print("\nPaste this exact value into Netlify -> Environment variables -> NEXT_PUBLIC_API_URL:")
    print(f"  NEXT_PUBLIC_API_URL = {public_api_url}")
    print("=" * 72)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
