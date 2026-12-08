"""
Common Data Provenance, Execution Mode, and Local Caching Architecture for AgriNexus AI.

Enforces strict separation between:
  - LIVE mode:       genuine observations from authoritative public providers (with local cache).
  - REPLAY mode:     cached real historical observations only (no external network calls).
  - SIMULATION mode: explicitly labeled synthetic demonstration data.

Never silently substitutes synthetic measurements when live/replay observations are unavailable.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from dataclasses import dataclass, field, asdict
from datetime import date, datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, Optional


class DataMode(str, Enum):
    LIVE = "live"
    REPLAY = "replay"
    SIMULATION = "simulation"


class DataClassification(str, Enum):
    OBSERVED = "observed"
    ESTIMATED = "estimated"
    SIMULATED = "simulated"
    UNAVAILABLE = "unavailable"


class QualityStatus(str, Enum):
    HIGH = "high"
    MODERATE = "moderate"
    LOW = "low"
    STALE = "stale"
    UNAVAILABLE = "unavailable"


@dataclass
class DataProvenance:
    """Standardized provenance metadata attached to every earth/farm observation."""

    source: str
    mode: str = DataMode.LIVE.value
    classification: str = DataClassification.OBSERVED.value
    acquisition_timestamp: Optional[str] = None
    quality_status: str = QualityStatus.HIGH.value
    processing_methodology: str = ""
    cache_status: str = "miss"  # hit | miss | bypass | not_applicable
    spatial_coverage_pct: Optional[float] = None
    valid_pixel_count: Optional[int] = None
    scene_id: Optional[str] = None
    notes: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @property
    def is_simulated(self) -> bool:
        return (
            self.classification == DataClassification.SIMULATED.value
            or self.mode == DataMode.SIMULATION.value
        )

    @property
    def is_usable_for_live(self) -> bool:
        return (
            not self.is_simulated
            and self.classification in (
                DataClassification.OBSERVED.value,
                DataClassification.ESTIMATED.value,
            )
            and self.quality_status != QualityStatus.UNAVAILABLE.value
        )


def resolve_data_mode(explicit_mode: Optional[str] = None) -> DataMode:
    """
    Resolve active execution mode:
      1. Explicit caller argument (`live`, `replay`, `simulation`)
      2. Environment variable `AGRINEXUS_DATA_MODE`
      3. Backwards-compatible `SATELLITE_PROVIDER=demo` -> `simulation`
      4. Default: `live`
    """
    raw = (explicit_mode or os.environ.get("AGRINEXUS_DATA_MODE") or "").strip().lower()
    if raw in ("live", "real"):
        return DataMode.LIVE
    if raw in ("replay", "cache", "cached"):
        return DataMode.REPLAY
    if raw in ("simulation", "sim", "demo"):
        return DataMode.SIMULATION

    if os.environ.get("SATELLITE_PROVIDER", "").strip().lower() == "demo":
        return DataMode.SIMULATION
    return DataMode.LIVE


def compute_age_days(acquisition_timestamp: Optional[str], ref_date: Optional[date] = None) -> Optional[int]:
    """Return age in days between acquisition_timestamp (ISO date/datetime) and ref_date."""
    if not acquisition_timestamp:
        return None
    try:
        dt_part = str(acquisition_timestamp)[:10]
        obs_date = date.fromisoformat(dt_part)
        ref = ref_date or date.today()
        return (ref - obs_date).days
    except Exception:
        return None


def classify_freshness(
    acquisition_timestamp: Optional[str],
    stale_after_days: int = 21,
    ref_date: Optional[date] = None,
) -> QualityStatus:
    """Assess whether an observation is fresh or stale based on age in days."""
    age = compute_age_days(acquisition_timestamp, ref_date=ref_date)
    if age is None:
        return QualityStatus.UNAVAILABLE
    if age > stale_after_days:
        return QualityStatus.STALE
    if age > stale_after_days // 2:
        return QualityStatus.MODERATE
    return QualityStatus.HIGH


class LocalJsonCache:
    """
    Lightweight, CPU-friendly on-disk JSON cache for satellite/geospatial results.
    Supports both LIVE mode (read-through with TTL) and REPLAY mode (read-only historical cache).
    """

    def __init__(self, namespace: str, base_dir: Optional[Path] = None):
        default_base = Path(__file__).resolve().parents[3] / "data_cache"
        self.root = (base_dir or Path(os.environ.get("AGRINEXUS_CACHE_DIR", str(default_base)))) / namespace
        self.root.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def make_key(payload: Any) -> str:
        raw = json.dumps(payload, sort_keys=True, default=str).encode("utf-8")
        return hashlib.sha256(raw).hexdigest()[:24]

    def _path(self, key: str) -> Path:
        return self.root / f"{key}.json"

    def get(self, key: str, max_age_seconds: Optional[float] = None) -> Optional[Dict[str, Any]]:
        path = self._path(key)
        if not path.exists():
            return None
        try:
            with open(path, "r", encoding="utf-8") as f:
                entry = json.load(f)
            if max_age_seconds is not None:
                saved_at = entry.get("_cached_at_epoch", 0)
                if (time.time() - saved_at) > max_age_seconds:
                    return None
            return entry.get("data")
        except Exception:
            return None

    def set(self, key: str, data: Dict[str, Any]) -> None:
        path = self._path(key)
        entry = {
            "_cached_at_epoch": time.time(),
            "_cached_at_iso": datetime.now(timezone.utc).isoformat(),
            "data": data,
        }
        tmp_path = path.with_suffix(".json.tmp")
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(entry, f, indent=2, default=str)
        tmp_path.replace(path)

    def list_keys(self) -> List[str]:
        return sorted(p.stem for p in self.root.glob("*.json"))
