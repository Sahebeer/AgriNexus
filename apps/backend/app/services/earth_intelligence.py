"""
Earth Intelligence Short-Term Vegetation & Stress Estimator for AgriNexus AI.

Provides lightweight, CPU-compatible, walk-forward-validated NDVI forecasting
over real historical Sentinel-2 L2A observations (accounting for irregular
acquisition intervals, cloud masking, and missing scenes).

Model selection policy:
  - Benchmarks 6 lightweight CPU methods (persistence, moving_average_3, ewma,
    time_weighted_ewma, damped_linear_trend, robust_theil_sen_damped) using
    strict chronological walk-forward validation without future-data leakage.
  - Retains `persistence` as default unless a more complex method demonstrably
    outperforms persistence on untouched chronological test observations.
  - Yield forecasting is explicitly marked `uncalibrated` (`yield_trend = None`)
    wherever regional harvest ground truth is absent.
"""

from __future__ import annotations

import logging
import math
import time
from datetime import date, timedelta
from typing import Any, Callable, Dict, List, Optional, Tuple
from sqlalchemy.orm import Session

from app.models.farm import Farm, SoilReport
from app.models.satellite import EarthIntelligenceForecast, SatelliteObservation
from app.services.realdata.provenance import (
    DataClassification,
    DataMode,
    resolve_data_mode,
)
from app.services.satellite import ingest_automated_farm_data

logger = logging.getLogger(__name__)

DEFAULT_DAMPING_PHI = 0.94
MAX_ABS_DAILY_SLOPE = 0.025
# Default selected via chronological multi-site walk-forward validation
DEFAULT_NDVI_FORECASTER = "persistence"


def forecast_persistence(observations: List[Tuple[date, float]], horizon_days: int) -> float:
    """Naive persistence baseline: returns most recent observed NDVI."""
    ordered = sorted(observations, key=lambda x: x[0])
    return float(max(0.05, min(0.95, ordered[-1][1])))


def forecast_moving_average(observations: List[Tuple[date, float]], horizon_days: int, window: int = 3) -> float:
    """Trailing k-scene simple moving average."""
    ordered = sorted(observations, key=lambda x: x[0])
    vals = [v for _, v in ordered[-window:]]
    return float(max(0.05, min(0.95, sum(vals) / len(vals))))


def forecast_ewma(observations: List[Tuple[date, float]], horizon_days: int, alpha: float = 0.65) -> float:
    """Discrete exponentially weighted moving average."""
    ordered = sorted(observations, key=lambda x: x[0])
    level = ordered[0][1]
    for _, v in ordered[1:]:
        level = alpha * v + (1.0 - alpha) * level
    return float(max(0.05, min(0.95, level)))


def forecast_time_weighted_ewma(observations: List[Tuple[date, float]], horizon_days: int, tau_days: float = 12.0) -> float:
    """
    Continuous-time exponential smoothing explicitly accounting for irregular
    Sentinel-2 acquisition intervals: weight_i = exp(-(t_last - t_i) / tau_days).
    """
    ordered = sorted(observations, key=lambda x: x[0])
    recent = ordered[-8:]
    t_last = recent[-1][0]
    w_sum = 0.0
    v_sum = 0.0
    for d, v in recent:
        dt = max(0, (t_last - d).days)
        w = math.exp(-dt / max(1.0, tau_days))
        w_sum += w
        v_sum += w * v
    est = v_sum / w_sum if w_sum > 0 else recent[-1][1]
    return float(max(0.05, min(0.95, est)))


def estimate_damped_ndvi(
    observations: List[Tuple[date, float]],
    horizon_days: int,
    phi: float = DEFAULT_DAMPING_PHI,
) -> Dict[str, Any]:
    """Damped OLS linear trend over up to the 6 most recent clear scenes."""
    if not observations:
        raise ValueError("At least 1 observation is required.")
    ordered = sorted(observations, key=lambda x: x[0])
    recent = ordered[-6:]
    last_date, last_ndvi = recent[-1]

    if len(recent) < 2:
        slope_per_day = 0.0
    else:
        t0 = recent[0][0]
        xs = [(d - t0).days for d, _ in recent]
        ys = [v for _, v in recent]
        span = xs[-1] - xs[0]
        if span < 5:
            slope_per_day = 0.0
        else:
            x_mean = sum(xs) / len(xs)
            y_mean = sum(ys) / len(ys)
            num = sum((x - x_mean) * (y - y_mean) for x, y in zip(xs, ys))
            den = sum((x - x_mean) ** 2 for x in xs)
            raw_slope = (num / den) if den > 1e-9 else 0.0
            slope_per_day = max(-MAX_ABS_DAILY_SLOPE, min(MAX_ABS_DAILY_SLOPE, raw_slope))

    damped_horizon = phi * (1.0 - (phi ** max(0, horizon_days))) / (1.0 - phi) if horizon_days > 0 else 0.0
    projected = max(0.05, min(0.95, last_ndvi + slope_per_day * damped_horizon))

    return {
        "last_observed_date": last_date.isoformat(),
        "last_observed_ndvi": round(float(last_ndvi), 4),
        "slope_per_day": round(float(slope_per_day), 5),
        "projected_ndvi": round(float(projected), 4),
        "scenes_used": len(recent),
        "method": f"damped_linear_trend(phi={phi})",
    }


def forecast_damped_linear(observations: List[Tuple[date, float]], horizon_days: int) -> float:
    return estimate_damped_ndvi(observations, horizon_days)["projected_ndvi"]


def forecast_robust_theil_sen(observations: List[Tuple[date, float]], horizon_days: int, phi: float = 0.90) -> float:
    """Robust Theil-Sen median pairwise slope with stronger damping (resistant to single-scene outliers)."""
    ordered = sorted(observations, key=lambda x: x[0])
    recent = ordered[-5:]
    last_ndvi = recent[-1][1]
    if len(recent) < 2:
        return float(max(0.05, min(0.95, last_ndvi)))
    slopes = []
    for i in range(len(recent)):
        for j in range(i + 1, len(recent)):
            dt = (recent[j][0] - recent[i][0]).days
            if dt >= 3:
                slopes.append((recent[j][1] - recent[i][1]) / dt)
    if not slopes:
        slope = 0.0
    else:
        slopes.sort()
        mid = len(slopes) // 2
        slope = slopes[mid] if len(slopes) % 2 == 1 else 0.5 * (slopes[mid - 1] + slopes[mid])
        slope = max(-MAX_ABS_DAILY_SLOPE, min(MAX_ABS_DAILY_SLOPE, slope))

    damped_horizon = phi * (1.0 - (phi ** max(0, horizon_days))) / (1.0 - phi) if horizon_days > 0 else 0.0
    return float(max(0.05, min(0.95, last_ndvi + slope * damped_horizon)))


FORECASTER_REGISTRY: Dict[str, Callable[[List[Tuple[date, float]], int], float]] = {
    "persistence": forecast_persistence,
    "moving_average_3": forecast_moving_average,
    "ewma_065": forecast_ewma,
    "time_weighted_ewma": forecast_time_weighted_ewma,
    "damped_linear_trend": forecast_damped_linear,
    "robust_theil_sen_damped": forecast_robust_theil_sen,
}


def forecast_ndvi(
    observations: List[Tuple[date, float]],
    horizon_days: int,
    method: str = DEFAULT_NDVI_FORECASTER,
) -> Dict[str, Any]:
    """Run the selected validated NDVI forecaster and return structured estimate metadata."""
    if not observations:
        raise ValueError("At least 1 observation is required.")
    ordered = sorted(observations, key=lambda x: x[0])
    fn = FORECASTER_REGISTRY.get(method, forecast_persistence)
    pred = fn(ordered, horizon_days)
    last_date, last_ndvi = ordered[-1]
    # Compute recent observed slope strictly for descriptive context
    slope_info = estimate_damped_ndvi(ordered, horizon_days)
    return {
        "last_observed_date": last_date.isoformat(),
        "last_observed_ndvi": round(float(last_ndvi), 4),
        "slope_per_day": slope_info["slope_per_day"],
        "projected_ndvi": round(float(pred), 4),
        "scenes_used": len(ordered),
        "method": method,
        "classification": DataClassification.ESTIMATED.value,
    }


def evaluate_damped_trend_backtest(
    observations: List[Tuple[date, float]],
    phi: float = DEFAULT_DAMPING_PHI,
) -> Dict[str, Any]:
    """Backwards-compatible walk-forward comparison between damped linear trend and persistence."""
    res = benchmark_ndvi_forecasters(observations)
    if res["status"] != "evaluated":
        return {"status": "insufficient_history", "n_eval_steps": 0}
    m_d = res["methods"]["damped_linear_trend"]
    m_p = res["methods"]["persistence"]
    return {
        "status": "evaluated",
        "n_eval_steps": res["n_eval_steps"],
        "damped_trend_mae": m_d["mae"],
        "damped_trend_rmse": m_d["rmse"],
        "persistence_baseline_mae": m_p["mae"],
        "persistence_baseline_rmse": m_p["rmse"],
    }


def benchmark_ndvi_forecasters(
    observations: List[Tuple[date, float]],
    min_history: int = 3,
    split_val_test: bool = False,
) -> Dict[str, Any]:
    """
    Strict chronological walk-forward benchmark of all registered lightweight CPU forecasters
    on identical irregular-interval horizons (zero future-data leakage).

    When `split_val_test=True`, partitions evaluation steps chronologically into:
      - validation (first 60% of steps) for model selection
      - untouched test (final 40% of steps) for unbiased final evaluation.
    """
    ordered = sorted(observations, key=lambda x: x[0])
    if len(ordered) <= min_history:
        return {"status": "insufficient_history", "n_eval_steps": 0, "methods": {}}

    steps = list(range(min_history, len(ordered)))
    horizons = [max(1, (ordered[i][0] - ordered[i - 1][0]).days) for i in steps]

    def _eval_indices(indices: List[int]) -> Dict[str, Dict[str, Any]]:
        out: Dict[str, Dict[str, Any]] = {}
        for name, fn in FORECASTER_REGISTRY.items():
            abs_errs: List[float] = []
            sq_errs: List[float] = []
            t0 = time.perf_counter()
            for i in indices:
                hist = ordered[:i]
                target_date, actual = ordered[i]
                h = max(1, (target_date - hist[-1][0]).days)
                pred = fn(hist, h)
                err = pred - actual
                abs_errs.append(abs(err))
                sq_errs.append(err * err)
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            n = len(abs_errs)
            out[name] = {
                "mae": round(sum(abs_errs) / n, 4),
                "rmse": round(math.sqrt(sum(sq_errs) / n), 4),
                "n_samples": n,
                "latency_ms_total": round(elapsed_ms, 3),
                "latency_us_per_step": round((elapsed_ms * 1000.0) / n, 2),
            }
        return out

    overall = _eval_indices(steps)
    result: Dict[str, Any] = {
        "status": "evaluated",
        "n_eval_steps": len(steps),
        "mean_horizon_days": round(sum(horizons) / len(horizons), 2),
        "min_horizon_days": min(horizons),
        "max_horizon_days": max(horizons),
        "methods": overall,
    }

    if split_val_test and len(steps) >= 5:
        cut = max(2, int(len(steps) * 0.6))
        val_idx = steps[:cut]
        test_idx = steps[cut:]
        val_metrics = _eval_indices(val_idx)
        test_metrics = _eval_indices(test_idx)
        best_val = min(val_metrics.items(), key=lambda kv: (kv[1]["mae"], kv[1]["rmse"]))[0]
        result["chronological_split"] = {
            "val_steps": len(val_idx),
            "test_steps": len(test_idx),
            "selected_on_validation": best_val,
            "validation": val_metrics,
            "test": test_metrics,
        }

    return result


def calculate_explainable_forecasts(
    db: Session,
    farm_id: int,
    mode: Optional[str] = None,
    method: str = DEFAULT_NDVI_FORECASTER,
) -> List[EarthIntelligenceForecast]:
    """
    Produces transparent, auditable short-term estimates from real historical Sentinel-2
    observations and measured SoilReports.
    Returns [] when insufficient real observations exist (in LIVE/REPLAY mode).
    Yield forecasting is explicitly marked uncalibrated (`yield_trend = None`).
    """
    active_mode = resolve_data_mode(mode)
    farm = db.query(Farm).filter(Farm.id == farm_id).first()
    if not farm:
        raise ValueError(f"Farm ID {farm_id} does not exist.")

    try:
        ingest_automated_farm_data(db, farm_id, mode=active_mode.value)
    except Exception as exc:
        logger.warning("Telemetry ingestion failed during Earth Intelligence estimation: %s", exc)

    obs_q = (
        db.query(SatelliteObservation)
        .filter(
            SatelliteObservation.farm_id == farm_id,
            SatelliteObservation.ndvi.isnot(None),
        )
    )
    if active_mode != DataMode.SIMULATION:
        obs_q = obs_q.filter(SatelliteObservation.source != "simulated")
    obs_rows = obs_q.order_by(SatelliteObservation.observation_date.asc()).all()

    if active_mode != DataMode.SIMULATION and len(obs_rows) < 2:
        logger.info("Farm %s has only %d real Sentinel-2 scene(s); returning [].", farm_id, len(obs_rows))
        return []
    if not obs_rows:
        return []

    series = [(r.observation_date, float(r.ndvi)) for r in obs_rows]
    latest_obs = obs_rows[-1]
    latest_ndwi = float(latest_obs.ndwi) if latest_obs.ndwi is not None else None

    soil = (
        db.query(SoilReport)
        .filter(SoilReport.farm_id == farm_id)
        .order_by(SoilReport.test_date.desc())
        .first()
    )

    classification_label = (
        DataClassification.SIMULATED.value
        if active_mode == DataMode.SIMULATION
        else DataClassification.ESTIMATED.value
    )

    windows = [
        {"name": "weekly", "days": 7},
        {"name": "monthly", "days": 30},
        {"name": "seasonal", "days": 90},
    ]

    forecasts_out: List[EarthIntelligenceForecast] = []

    for win in windows:
        target_date = date.today() + timedelta(days=win["days"])
        est = forecast_ndvi(series, horizon_days=win["days"], method=method)
        predicted_ndvi = est["projected_ndvi"]
        slope = est["slope_per_day"]

        crop_stress = 0.15
        if predicted_ndvi < 0.35:
            crop_stress += 0.40
        elif predicted_ndvi < 0.50:
            crop_stress += 0.20
        if slope < -0.005:
            crop_stress += 0.20
        if soil and soil.ph is not None and (soil.ph < 5.5 or soil.ph > 8.0):
            crop_stress += 0.15
        crop_stress = round(max(0.0, min(1.0, crop_stress)), 3)

        irr_demand = 0.25
        if latest_ndwi is not None and latest_ndwi < 0.0:
            irr_demand += 0.35
        if soil and soil.soil_moisture is not None and soil.soil_moisture < 18.0:
            irr_demand += 0.30
        if farm.irrigation_method == "Flood / Manual":
            irr_demand += 0.10
        irr_demand = round(max(0.0, min(1.0, irr_demand)), 3)

        disease_risk = 0.15
        if soil and soil.humidity is not None and soil.humidity > 75.0:
            disease_risk += 0.35
        if soil and soil.temperature is not None and 24.0 <= soil.temperature <= 32.0:
            disease_risk += 0.20
        if crop_stress > 0.55:
            disease_risk += 0.15
        disease_risk = round(max(0.0, min(1.0, disease_risk)), 3)

        if soil:
            fertility = 0.50
            if soil.nitrogen is not None:
                fertility += 0.15 if soil.nitrogen >= 120 else (-0.15 if soil.nitrogen < 80 else 0.0)
            if soil.organic_carbon is not None:
                fertility += 0.15 if soil.organic_carbon >= 0.6 else (-0.10 if soil.organic_carbon < 0.4 else 0.0)
            if soil.ph is not None:
                fertility += 0.10 if 6.0 <= soil.ph <= 7.5 else -0.15
            fertility = round(max(0.10, min(1.0, fertility)), 3)
        else:
            fertility = 0.50

        # Honesty guarantee: yield forecasting is uncalibrated without harvest ground truth
        yield_trend = None

        factors = [
            f"latest observed Sentinel-2 NDVI={est['last_observed_ndvi']:.2f} ({est['last_observed_date']})",
            f"recent slope={slope:+.4f} NDVI/day across {est['scenes_used']} scenes",
        ]
        if latest_ndwi is not None:
            factors.append(f"observed NDWI={latest_ndwi:.2f}")
        if soil:
            factors.append(f"soil report ({soil.test_date.isoformat() if soil.test_date else 'logged'})")
        else:
            factors.append("no soil report logged (fertility set to neutral 0.50)")

        explanation = (
            f"[{classification_label.upper()} | method={est['method']}] "
            f"{win['days']}-day NDVI estimate ({predicted_ndvi:.2f}) for {farm.current_crop} "
            f"derived from {'; '.join(factors)}. "
            "Yield forecast: UNAVAILABLE/UNCALIBRATED (no regional harvest ground truth)."
        )

        existing_fore = (
            db.query(EarthIntelligenceForecast)
            .filter(
                EarthIntelligenceForecast.farm_id == farm_id,
                EarthIntelligenceForecast.window == win["name"],
            )
            .first()
        )
        if existing_fore:
            existing_fore.forecast_date = date.today()
            existing_fore.target_date = target_date
            existing_fore.predicted_ndvi = predicted_ndvi
            existing_fore.crop_stress_index = crop_stress
            existing_fore.irrigation_demand_index = irr_demand
            existing_fore.disease_risk_index = disease_risk
            existing_fore.yield_trend = yield_trend
            existing_fore.soil_fertility_index = fertility
            existing_fore.explanation = explanation
            db.commit()
            forecasts_out.append(existing_fore)
        else:
            fore = EarthIntelligenceForecast(
                farm_id=farm_id,
                forecast_date=date.today(),
                target_date=target_date,
                window=win["name"],
                predicted_ndvi=predicted_ndvi,
                crop_stress_index=crop_stress,
                irrigation_demand_index=irr_demand,
                disease_risk_index=disease_risk,
                yield_trend=yield_trend,
                soil_fertility_index=fertility,
                explanation=explanation,
            )
            db.add(fore)
            db.commit()
            forecasts_out.append(fore)

    return forecasts_out
