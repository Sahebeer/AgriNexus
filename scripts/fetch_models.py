#!/usr/bin/env python3
"""
Download and SHA-256 verify AgriNexus ML model artifacts from external storage.

Usage:
    # Verify locally present weights (no network):
    python scripts/fetch_models.py --verify-only

    # Download missing weights into MODEL_DIR (or default target dir):
    MODEL_BASE_URL="https://<your-host>/agrinexus-models" \\
    MODEL_DIR="./colab_trained" \\
    python scripts/fetch_models.py

Replace DEFAULT_BASE_URL below (or pass --base-url / MODEL_BASE_URL) with your
actual hosting URL (e.g. GitHub Release, Hugging Face Hub, GCS, or S3 bucket).
"""

import argparse
import hashlib
import os
import sys
import urllib.request
from pathlib import Path
from typing import Dict

# Default free Hugging Face Model Hub mirror (override via --base-url or MODEL_BASE_URL)
DEFAULT_BASE_URL = "https://huggingface.co/sahebeer/agrinexus-models/resolve/main"

REPO_ROOT = Path(__file__).resolve().parent.parent

ARTIFACTS: Dict[str, Dict[str, object]] = {
    "best_model.pth": {
        "sha256": "bfdcb25824bf5dcf52f4eaff9d6bdeec6ba6dc2261ebc480283af9496967673a",
        "bytes": 350644521,
        "required": True,
    },
    "gate1_model.pth": {
        "sha256": "a4745c81ae873df32bc5565a68e858255211809c45afc809dd57d980d7a63393",
        "bytes": 6211071,
        "required": False,
    },
    "class_mapping.json": {
        "sha256": "2820ae0503cadab74feb18118fef3dc77ae690da929356107db8463c044b368b",
        "bytes": 7886,
        "required": True,
    },
}


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify_artifact(path: Path, expected_sha256: str) -> bool:
    if not path.is_file():
        return False
    return sha256_file(path) == expected_sha256


def download_artifact(url: str, dest: Path, expected_sha256: str) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = dest.with_suffix(dest.suffix + ".tmp")
    print(f"Downloading {url} -> {dest} ...")
    try:
        urllib.request.urlretrieve(url, tmp_path)
        actual = sha256_file(tmp_path)
        if actual != expected_sha256:
            tmp_path.unlink(missing_ok=True)
            raise RuntimeError(
                f"SHA-256 mismatch for {dest.name}: expected {expected_sha256}, got {actual}"
            )
        tmp_path.replace(dest)
        print(f"Verified {dest.name} (sha256={actual[:12]}...)")
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def main() -> int:
    parser = argparse.ArgumentParser(description="Fetch and verify AgriNexus ML model artifacts.")
    parser.add_argument(
        "--model-dir",
        default=os.getenv("MODEL_DIR") or str(REPO_ROOT / "models" / "disease"),
        help="Target directory for model files (defaults to MODEL_DIR env var or ./models/disease).",
    )
    parser.add_argument(
        "--base-url",
        default=os.getenv("MODEL_BASE_URL") or DEFAULT_BASE_URL,
        help="Base URL hosting the model files (defaults to MODEL_BASE_URL env var).",
    )
    parser.add_argument(
        "--verify-only",
        action="store_true",
        help="Only verify existing local artifacts against expected SHA-256 checksums.",
    )
    args = parser.parse_args()

    target_dir = Path(args.model_dir).expanduser().resolve()
    base_url = args.base_url.rstrip("/")
    failures = []

    for filename, meta in ARTIFACTS.items():
        expected_sha = str(meta["sha256"])
        dest = target_dir / filename

        if verify_artifact(dest, expected_sha):
            print(f"[OK] {filename} verified in {target_dir} (sha256={expected_sha[:12]}...)")
            continue

        if args.verify_only:
            status = "MISSING" if not dest.is_file() else "CHECKSUM MISMATCH"
            print(f"[FAIL] {filename}: {status} at {dest}", file=sys.stderr)
            failures.append(filename)
            continue

        if not base_url or "REPLACE_WITH_MODEL_BASE_URL" in base_url:
            print(
                f"[ERROR] {filename} is missing/invalid at {dest}, and no hosting URL is configured.\n"
                "Set MODEL_BASE_URL or pass --base-url https://<your-model-host>/...",
                file=sys.stderr,
            )
            return 2

        download_artifact(f"{base_url}/{filename}", dest, expected_sha)

    if failures:
        print(
            f"\nVerification failed for: {', '.join(failures)}. "
            "Run without --verify-only and a valid MODEL_BASE_URL to fetch missing models.",
            file=sys.stderr,
        )
        return 1

    print(f"\nAll model artifacts verified in {target_dir}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
