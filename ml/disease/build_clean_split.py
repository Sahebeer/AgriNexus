#!/usr/bin/env python3
"""
AgriNexus AI — Reproducible Leak-Free Grouped Split Generator
Deduplicates exact SHA-256 bytes, drops exact byte label conflicts, groups images by
exact dHash + source filename stem + per-class perceptual dHash Hamming <= 4,
isolates PlantDoc/test as a separate real-background `field_test` split, and creates
a deterministic stratified 70/15/15 train/val/test split (seed=42) with zero leakage.
"""

import argparse
import csv
import hashlib
import json
import os
import random
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Dict, List

import numpy as np
from PIL import Image

REPO_ROOT = Path(__file__).resolve().parents[2]
OLD_PREFIX = "/Users/sahebjotsb/Downloads/AgriNexus/data/"
VALID_EXT = {".jpg", ".jpeg", ".png", ".bmp", ".webp", ".avif"}

CASSAVA_MAP = {
    "Cassava/Healthy": "Cassava___Healthy",
    "Cassava/Mosaic Disease (CMD)": "Cassava___Mosaic_disease_(cmd)",
    "Cassava/Green Mottle (CGM)": "Cassava___Green_mottle_(cgm)",
    "Cassava/Brown Streak Disease (CBSD)": "Cassava___Brown_streak_disease_(cbsd)",
    "Cassava/Bacterial Blight (CBB)": "Cassava___Bacterial_blight_(cbb)",
}


def resolve_symlink(p: Path, repo_root: Path) -> Path:
    if p.is_symlink():
        raw = os.readlink(p)
        if raw.startswith(OLD_PREFIX):
            cand = repo_root / raw[len(OLD_PREFIX):]
            if cand.exists():
                return cand.resolve()
        if os.path.exists(p):
            return p.resolve()
        return Path(raw)
    return p.resolve()


def compute_dhash(img: Image.Image, hash_size: int = 8) -> str:
    g = img.convert("L").resize((hash_size + 1, hash_size), Image.Resampling.BILINEAR)
    arr = np.asarray(g, dtype=np.int16)
    diff = arr[:, 1:] > arr[:, :-1]
    bits = "".join("1" if b else "0" for b in diff.flatten())
    return f"{int(bits, 2):016x}"


def source_tag(rel_target: str) -> str:
    if "PlantDoc-Dataset-master" in rel_target:
        return "PlantDoc"
    if "image data" in rel_target:
        return "image_data"
    if "sample images" in rel_target:
        return "sample_images"
    return "other"


def source_stem_key(filename: str) -> str:
    stem = Path(filename).stem
    stem = re.sub(r"^(pv_|pdoc_|cassava_|rice_)", "", stem, flags=re.I)
    m = re.match(r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})", stem, re.I)
    if m:
        return "uuid:" + m.group(1).lower()
    cleaned = re.sub(r"(_flip|_rot\d*|_aug\d*|_copy\d*|_\d+deg|_bright|_dark|\s*\(\d+\))$", "", stem, flags=re.I)
    return "stem:" + cleaned.lower()


def main() -> None:
    parser = argparse.ArgumentParser(description="Build leak-free grouped split manifest")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--output-dir", type=str, default="ml/runs/clean_split")
    args = parser.parse_args()

    cm = json.loads((REPO_ROOT / "models/disease/class_mapping.json").read_text())
    class_to_idx = {c["name"]: c["idx"] for c in cm["classes"]}

    records: List[Dict] = []
    missing_targets = 0
    for split in ("train", "val"):
        sdir = REPO_ROOT / "leaf_dataset/unified" / split
        for cls_dir in sorted(sdir.iterdir()):
            if not cls_dir.is_dir() or cls_dir.name.startswith("."):
                continue
            for entry in sorted(cls_dir.iterdir()):
                if entry.name.startswith(".") or entry.suffix.lower() not in VALID_EXT:
                    continue
                target = resolve_symlink(entry, REPO_ROOT)
                if not target.exists():
                    missing_targets += 1
                    continue
                rel_t = str(target.relative_to(REPO_ROOT))
                sha = hashlib.sha256(target.read_bytes()).hexdigest()
                with Image.open(target) as im:
                    w, h = im.size
                    dh = compute_dhash(im)
                records.append({
                    "orig_split": split,
                    "class_name": cls_dir.name,
                    "link_name": entry.name,
                    "target_rel": rel_t,
                    "source": source_tag(rel_t),
                    "sha256": sha,
                    "dhash": dh,
                    "stem_key": source_stem_key(entry.name),
                    "width": w,
                    "height": h,
                })

    seen_shas = {r["sha256"] for r in records}
    added_cassava = 0
    id_test_dir = REPO_ROOT / "leaf_dataset/image data/test"
    for sub, cls_name in CASSAVA_MAP.items():
        fdir = id_test_dir / sub
        if not fdir.is_dir():
            continue
        for p in sorted(fdir.iterdir()):
            if p.name.startswith(".") or p.suffix.lower() not in VALID_EXT:
                continue
            sha = hashlib.sha256(p.read_bytes()).hexdigest()
            if sha in seen_shas:
                continue
            with Image.open(p) as im:
                w, h = im.size
                dh = compute_dhash(im)
            records.append({
                "orig_split": "image_data_test",
                "class_name": cls_name,
                "link_name": p.name,
                "target_rel": str(p.relative_to(REPO_ROOT)),
                "source": "image_data",
                "sha256": sha,
                "dhash": dh,
                "stem_key": source_stem_key(p.name),
                "width": w,
                "height": h,
            })
            added_cassava += 1

    by_sha = defaultdict(list)
    for r in records:
        by_sha[r["sha256"]].append(r)

    deduped = []
    sha_conflicts_dropped = []
    for sha, grp in by_sha.items():
        cls_set = {x["class_name"] for x in grp}
        if len(cls_set) > 1:
            sha_conflicts_dropped.append({"sha256": sha, "classes": sorted(cls_set)})
            continue
        chosen = dict(sorted(grp, key=lambda x: (0 if "PlantDoc-Dataset-master/test/" in x["target_rel"] else 1, x["target_rel"]))[0])
        chosen["was_in_old_train"] = any(x["orig_split"] == "train" for x in grp)
        chosen["was_in_old_val"] = any(x["orig_split"] == "val" for x in grp)
        chosen["is_plantdoc_test_file"] = any("PlantDoc-Dataset-master/test/" in x["target_rel"] for x in grp)
        deduped.append(chosen)

    parent = list(range(len(deduped)))
    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    def union(i: int, j: int) -> None:
        ri, rj = find(i), find(j)
        if ri != rj:
            parent[ri] = rj

    dhash_first: Dict[str, int] = {}
    stem_first: Dict[tuple, int] = {}
    for idx, r in enumerate(deduped):
        if r["dhash"] in dhash_first:
            union(idx, dhash_first[r["dhash"]])
        else:
            dhash_first[r["dhash"]] = idx
        sk = (r["class_name"], r["stem_key"])
        if sk in stem_first:
            union(idx, stem_first[sk])
        else:
            stem_first[sk] = idx

    by_cls_idx = defaultdict(list)
    dhash_ints = [int(r["dhash"], 16) for r in deduped]
    for idx, r in enumerate(deduped):
        by_cls_idx[r["class_name"]].append(idx)

    for idxs in by_cls_idx.values():
        buckets = [defaultdict(list) for _ in range(4)]
        for idx in idxs:
            v = dhash_ints[idx]
            cands = set()
            for b in range(4):
                part = (v >> (b * 16)) & 0xFFFF
                cands.update(buckets[b].get(part, ()))
                buckets[b][part].append(idx)
            for prev in cands:
                if bin(v ^ dhash_ints[prev]).count("1") <= 4:
                    union(idx, prev)

    groups = defaultdict(list)
    for idx in range(len(deduped)):
        groups[find(idx)].append(idx)

    rng = random.Random(args.seed)
    group_assignments: Dict[int, str] = {}
    cls_groups = defaultdict(list)
    for gid, idxs in groups.items():
        if any(deduped[i]["is_plantdoc_test_file"] for i in idxs):
            group_assignments[gid] = "field_test"
        else:
            maj_cls = Counter(deduped[i]["class_name"] for i in idxs).most_common(1)[0][0]
            cls_groups[maj_cls].append((gid, idxs))

    for cls_name, glist in sorted(cls_groups.items()):
        glist = sorted(glist, key=lambda x: deduped[x[1][0]]["sha256"])
        rng.shuffle(glist)
        n = len(glist)
        if n < 3:
            for gid, _ in glist:
                group_assignments[gid] = "train"
            continue
        n_test = max(1, int(round(n * 0.15)))
        n_val = max(1, int(round(n * 0.15)))
        if n_test + n_val >= n:
            n_test = 1
            n_val = 1
        for i, (gid, _) in enumerate(glist):
            if i < n_test:
                group_assignments[gid] = "test"
            elif i < n_test + n_val:
                group_assignments[gid] = "val"
            else:
                group_assignments[gid] = "train"

    out_dir = (REPO_ROOT / args.output_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest_rows = []
    for gid, idxs in sorted(groups.items()):
        sp = group_assignments[gid]
        for i in idxs:
            r = deduped[i]
            manifest_rows.append({
                "split": sp,
                "domain": "field" if r["source"] == "PlantDoc" else "lab",
                "source": r["source"],
                "class_idx": class_to_idx[r["class_name"]],
                "class_name": r["class_name"],
                "group_id": gid,
                "sha256": r["sha256"],
                "dhash": r["dhash"],
                "target_rel": r["target_rel"],
                "was_in_old_train": int(r["was_in_old_train"]),
                "was_in_old_val": int(r["was_in_old_val"]),
            })

    manifest_path = out_dir / "manifest.csv"
    with manifest_path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(manifest_rows[0].keys()))
        w.writeheader()
        w.writerows(manifest_rows)
    print(f"Wrote {len(manifest_rows)} rows to {manifest_path}")


if __name__ == "__main__":
    main()
