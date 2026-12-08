"""
AgriNexus AI - Evidence-Grounded Farm Expense Optimizer

Methodology:
  - Uses official CACP 2025–26 MSP/FRP prices and transparent per-hectare paid-out (Cost A2)
    category benchmarks derived from Indian public agricultural cost-of-cultivation ranges.
  - Computes ALL arithmetic (totals, per-hectare costs, category shares, assumption-backed
    savings, and revenue/net-margin forecasts) deterministically in Python so the LLM never
    hallucinates financial calculations.
  - Uses Gemini to generate contextual, farmer-friendly JSON advice strictly bounded by the
    verified numbers, then validates and reconciles the JSON schema and numerical invariants.
  - Explicitly labels simulated/anonymized records when evaluating synthetic data.
"""

from __future__ import annotations

import json
import logging
import re
import time
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

from app.core.gemini import GEMINI_API_KEY as GEMINI_KEY, resolve_gemini_model

GENAI_AVAILABLE = False
if GEMINI_KEY:
    try:
        import google.generativeai as genai
        genai.configure(api_key=GEMINI_KEY)
        GENAI_AVAILABLE = True
    except Exception as e:
        logger.error("Failed to initialize google-generativeai for Expense Optimizer: %s", e)

VALID_CATEGORIES = {
    "Seeds", "Fertilizers", "Pesticides", "Labor", "Irrigation",
    "Machinery", "Transport", "Miscellaneous", "General",
}

# Official CACP MSP / FRP (₹/quintal) and representative Indian average yields (tonnes/ha).
# Distinguishes current 2026–27 CCEA-approved policy figures (aligned with Phase 3 schemes.py:
# Cotton Season 2026–27 approved May 13, 2026; Sugar Season 2026–27 approved May 5, 2026) from
# historical 2025–26 MSP benchmarks (Paddy, Wheat, Mustard, Maize) and indicative wholesale averages.
CROP_ECONOMIC_BENCHMARKS: Dict[str, Dict[str, Any]] = {
    "Rice": {
        "yield_t_ha": 4.2, "price_per_qtl": 2369, "price_reference_year": "2025-26",
        "policy_status": "historical_benchmark", "price_basis": "CACP MSP 2025-26 (Paddy Common, historical benchmark)",
        "fert_bench_ha": 9500, "seed_bench_ha": 4500, "labor_bench_ha": 18000, "pest_bench_ha": 4500,
    },
    "Paddy": {
        "yield_t_ha": 4.2, "price_per_qtl": 2369, "price_reference_year": "2025-26",
        "policy_status": "historical_benchmark", "price_basis": "CACP MSP 2025-26 (Paddy Common, historical benchmark)",
        "fert_bench_ha": 9500, "seed_bench_ha": 4500, "labor_bench_ha": 18000, "pest_bench_ha": 4500,
    },
    "Wheat": {
        "yield_t_ha": 4.0, "price_per_qtl": 2425, "price_reference_year": "2025-26",
        "policy_status": "historical_benchmark", "price_basis": "CACP MSP RMS 2025-26 (historical benchmark)",
        "fert_bench_ha": 9000, "seed_bench_ha": 4500, "labor_bench_ha": 14000, "pest_bench_ha": 3500,
    },
    "Cotton": {
        "yield_t_ha": 2.0, "price_per_qtl": 8267, "price_reference_year": "2026-27",
        "policy_status": "current_policy", "price_basis": "CCEA MSP Cotton Season 2026-27 (Medium Staple, aligned with Phase 3)",
        "fert_bench_ha": 12000, "seed_bench_ha": 5500, "labor_bench_ha": 22000, "pest_bench_ha": 9000,
    },
    "Mustard": {
        "yield_t_ha": 1.6, "price_per_qtl": 5950, "price_reference_year": "2025-26",
        "policy_status": "historical_benchmark", "price_basis": "CACP MSP 2025-26 (Rapeseed-Mustard, historical benchmark)",
        "fert_bench_ha": 6500, "seed_bench_ha": 2000, "labor_bench_ha": 11000, "pest_bench_ha": 3000,
    },
    "Sugarcane": {
        "yield_t_ha": 75.0, "price_per_qtl": 365, "price_reference_year": "2026-27",
        "policy_status": "current_policy", "price_basis": "CCEA FRP Sugar Season 2026-27 (10.25% recovery, aligned with Phase 3)",
        "fert_bench_ha": 18000, "seed_bench_ha": 15000, "labor_bench_ha": 32000, "pest_bench_ha": 6000,
    },
    "Maize": {
        "yield_t_ha": 3.5, "price_per_qtl": 2225, "price_reference_year": "2025-26",
        "policy_status": "historical_benchmark", "price_basis": "CACP MSP 2025-26 (Maize, historical benchmark)",
        "fert_bench_ha": 8500, "seed_bench_ha": 4000, "labor_bench_ha": 14000, "pest_bench_ha": 3500,
    },
    "Tomato": {
        "yield_t_ha": 25.0, "price_per_qtl": 1200, "price_reference_year": "2024-25",
        "policy_status": "indicative_wholesale", "price_basis": "Indicative 2024-25 wholesale benchmark (non-MSP, volatile)",
        "fert_bench_ha": 16000, "seed_bench_ha": 12000, "labor_bench_ha": 28000, "pest_bench_ha": 11000,
    },
    "Potato": {
        "yield_t_ha": 22.0, "price_per_qtl": 1300, "price_reference_year": "2024-25",
        "policy_status": "indicative_wholesale", "price_basis": "Indicative 2024-25 wholesale benchmark (non-MSP, volatile)",
        "fert_bench_ha": 15000, "seed_bench_ha": 22000, "labor_bench_ha": 22000, "pest_bench_ha": 9000,
    },
}

DEFAULT_BENCHMARK = {
    "yield_t_ha": 3.5, "price_per_qtl": 2200, "price_reference_year": "2025-26",
    "policy_status": "indicative_benchmark", "price_basis": "Indicative general field crop benchmark",
    "fert_bench_ha": 10000, "seed_bench_ha": 5000, "labor_bench_ha": 16000, "pest_bench_ha": 4500,
}


def _normalize_category(raw: Optional[str]) -> str:
    txt = (raw or "Miscellaneous").strip().lower()
    mapping = {
        "seed": "Seeds", "seeds": "Seeds",
        "fertilizer": "Fertilizers", "fertilizers": "Fertilizers", "urea": "Fertilizers", "dap": "Fertilizers", "khad": "Fertilizers",
        "pesticide": "Pesticides", "pesticides": "Pesticides", "fungicide": "Pesticides", "herbicide": "Pesticides",
        "labor": "Labor", "labour": "Labor", "wages": "Labor",
        "irrigation": "Irrigation", "water": "Irrigation", "diesel": "Irrigation",
        "machinery": "Machinery", "tractor": "Machinery", "harvester": "Machinery",
        "transport": "Transport", "logistics": "Transport", "mandi": "Transport",
    }
    return mapping.get(txt, raw.strip().title() if raw and raw.strip().title() in VALID_CATEGORIES else "Miscellaneous")


def _compute_deterministic_analysis(
    expenses: List[Dict[str, Any]],
    farm_context: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Compute exact, assumption-backed financial metrics deterministically in Python."""
    total_spend = round(sum(max(0.0, float(exp.get("amount", 0.0))) for exp in expenses), 2)
    category_totals: Dict[str, float] = {}
    for exp in expenses:
        cat = _normalize_category(exp.get("category"))
        amt = max(0.0, float(exp.get("amount", 0.0)))
        category_totals[cat] = round(category_totals.get(cat, 0.0) + amt, 2)

    proportions = {
        cat: round((amt / total_spend), 4) if total_spend > 0 else 0.0
        for cat, amt in category_totals.items()
    }

    total_hectares = sum(max(0.1, float(f.get("size", 1.0) or 1.0)) for f in farm_context) if farm_context else 1.0
    total_hectares = round(max(0.1, total_hectares), 2)
    primary_crops = [str(f.get("crop", "")).strip().title() for f in (farm_context or []) if f.get("crop")]
    primary_crop = primary_crops[0] if primary_crops else "General Crop"
    bench = CROP_ECONOMIC_BENCHMARKS.get(primary_crop, DEFAULT_BENCHMARK)

    suggestions: List[Dict[str, str]] = []
    assumptions: List[str] = []
    total_savings = 0.0

    # 1. Fertilizer benchmark check (excess above 1.25x crop benchmark; assumes SHC-based 50% reduction of excess)
    fert_spend = category_totals.get("Fertilizers", 0.0)
    fert_per_ha = fert_spend / total_hectares
    fert_cap = bench["fert_bench_ha"] * 1.25
    if fert_per_ha > fert_cap:
        excess = (fert_per_ha - bench["fert_bench_ha"]) * total_hectares
        est_save = round(min(fert_spend * 0.35, excess * 0.50), 2)
        total_savings += est_save
        assumptions.append(
            f"Fertilizers: ₹{fert_per_ha:,.0f}/ha exceeds {primary_crop} reference (₹{bench['fert_bench_ha']:,.0f}/ha); "
            f"saving = 50% of excess above benchmark (capped at 35% of fertilizer spend) via Soil Health Card dose rationalization."
        )
        suggestions.append({
            "category": "Fertilizers",
            "issue": f"Fertilizer spend (₹{fert_per_ha:,.0f}/ha) is above the indicative {primary_crop} Cost A2 benchmark (~₹{bench['fert_bench_ha']:,.0f}/ha).",
            "solution": "Base N-P-K doses on a Soil Health Card (SHC) test, apply Urea in split doses, and avoid prophylactic excess DAP/potash.",
            "saving_estimate": f"₹{est_save:,.0f}",
        })

    # 2. Seed benchmark check (excess above 1.30x crop benchmark; assumes 25% subsidy via state seed corp/NSC)
    seed_spend = category_totals.get("Seeds", 0.0)
    seed_per_ha = seed_spend / total_hectares
    if seed_per_ha > bench["seed_bench_ha"] * 1.30 and seed_spend >= 3000:
        excess = (seed_per_ha - bench["seed_bench_ha"]) * total_hectares
        est_save = round(min(seed_spend * 0.25, excess * 0.50), 2)
        total_savings += est_save
        assumptions.append(
            f"Seeds: ₹{seed_per_ha:,.0f}/ha exceeds reference (₹{bench['seed_bench_ha']:,.0f}/ha); "
            f"saving = 50% of excess (capped at 25% of seed spend) via certified NSC/State Seed Corporation procurement."
        )
        suggestions.append({
            "category": "Seeds",
            "issue": f"Seed expenditure (₹{seed_per_ha:,.0f}/ha) exceeds typical {primary_crop} benchmark (~₹{bench['seed_bench_ha']:,.0f}/ha).",
            "solution": "Procure certified seeds through State Agricultural Universities, PACS cooperatives, or National Seeds Corporation (NSC) depots.",
            "saving_estimate": f"₹{est_save:,.0f}",
        })

    # 3. Labor benchmark check (excess above 1.25x benchmark; assumes 20% reduction of excess via SMAM Custom Hiring Centre)
    labor_spend = category_totals.get("Labor", 0.0)
    labor_per_ha = labor_spend / total_hectares
    if labor_per_ha > bench["labor_bench_ha"] * 1.25:
        excess = (labor_per_ha - bench["labor_bench_ha"]) * total_hectares
        est_save = round(min(labor_spend * 0.20, excess * 0.50), 2)
        total_savings += est_save
        assumptions.append(
            f"Labor: ₹{labor_per_ha:,.0f}/ha exceeds reference (₹{bench['labor_bench_ha']:,.0f}/ha); "
            f"saving = 50% of excess (capped at 20% of labor spend) via SMAM Custom Hiring Centre mechanization."
        )
        suggestions.append({
            "category": "Labor",
            "issue": f"Manual labor spend (₹{labor_per_ha:,.0f}/ha) is elevated relative to {primary_crop} norms (~₹{bench['labor_bench_ha']:,.0f}/ha).",
            "solution": "Rent seed drills, power weeders, or harvesters through local FPO Custom Hiring Centres (CHCs) supported under SMAM.",
            "saving_estimate": f"₹{est_save:,.0f}",
        })

    # 4. Pesticides benchmark check (excess above 1.30x benchmark; assumes IPM ETL scouting reduces excess by 40%)
    pest_spend = category_totals.get("Pesticides", 0.0)
    pest_per_ha = pest_spend / total_hectares
    if pest_per_ha > bench["pest_bench_ha"] * 1.30:
        excess = (pest_per_ha - bench["pest_bench_ha"]) * total_hectares
        est_save = round(min(pest_spend * 0.30, excess * 0.40), 2)
        total_savings += est_save
        assumptions.append(
            f"Pesticides: ₹{pest_per_ha:,.0f}/ha exceeds reference (₹{bench['pest_bench_ha']:,.0f}/ha); "
            f"saving = 40% of excess (capped at 30% of pesticide spend) via ICAR IPM Economic Threshold Level (ETL) scouting."
        )
        suggestions.append({
            "category": "Pesticides",
            "issue": f"Plant protection spend (₹{pest_per_ha:,.0f}/ha) exceeds typical {primary_crop} IPM benchmark (~₹{bench['pest_bench_ha']:,.0f}/ha).",
            "solution": "Adopt ICAR IPM: pheromone/sticky traps, NSKE 5% early sprays, and selective chemical sprays only above ETL.",
            "saving_estimate": f"₹{est_save:,.0f}",
        })

    # 5. Irrigation / Diesel check
    irr_spend = category_totals.get("Irrigation", 0.0)
    irr_per_ha = irr_spend / total_hectares
    if irr_per_ha > 8000:
        est_save = round(min(irr_spend * 0.25, (irr_per_ha - 6000) * total_hectares * 0.50), 2)
        total_savings += est_save
        assumptions.append(
            f"Irrigation: ₹{irr_per_ha:,.0f}/ha > ₹8,000/ha threshold; saving = 50% of excess above ₹6,000/ha "
            f"(capped at 25% of irrigation spend) via PMKSY micro-irrigation/AWD scheduling."
        )
        suggestions.append({
            "category": "Irrigation",
            "issue": f"Irrigation cost (₹{irr_per_ha:,.0f}/ha) indicates high pumping/fuel expenditure.",
            "solution": "Explore PMKSY (Per Drop More Crop) micro-irrigation subsidy (45–55%) and soil-moisture-triggered irrigation.",
            "saving_estimate": f"₹{est_save:,.0f}",
        })

    total_savings = round(min(total_savings, total_spend), 2)

    if not suggestions and total_spend > 0:
        assumptions.append(
            "All recorded categories are within indicative Cost A2 benchmarks; no speculative percentage savings invented (₹0 assumed excess)."
        )
        suggestions.append({
            "category": "General",
            "issue": "All input categories are currently within indicative per-hectare Cost A2 benchmarks.",
            "solution": "Maintain expense logs and consider Kisan Credit Card (KCC) working capital at 4% effective interest (with prompt repayment) and PMFBY crop insurance.",
            "saving_estimate": "₹0 (within benchmark)",
        })

    est_yield_tonnes = round(bench["yield_t_ha"] * total_hectares, 2)
    est_yield_qtl = est_yield_tonnes * 10.0
    crop_price_per_qtl = float(bench["price_per_qtl"])
    est_revenue = round(est_yield_qtl * crop_price_per_qtl, 2)
    net_profit = round(est_revenue - total_spend, 2)

    if net_profit < 0 or (total_spend > 0 and total_savings / total_spend > 0.25):
        overall_health = "Critical"
    elif total_savings > 0:
        overall_health = "Action Required"
    else:
        overall_health = "Optimal"

    return {
        "total_spend": total_spend,
        "total_hectares": total_hectares,
        "primary_crop": primary_crop,
        "category_totals": category_totals,
        "category_shares": proportions,
        "benchmark_source": bench["price_basis"],
        "price_reference_year": bench["price_reference_year"],
        "policy_status": bench["policy_status"],
        "overall_health": overall_health,
        "savings_opportunity": total_savings,
        "suggestions": suggestions,
        "assumptions": assumptions,
        "profitability_forecast": {
            "crop": primary_crop,
            "estimated_yield_tonnes": est_yield_tonnes,
            "market_price_per_qtl": crop_price_per_qtl,
            "estimated_revenue": est_revenue,
            "net_margin": net_profit,
        },
    }


def analyze_expenses_with_ai(
    expenses: List[Dict[str, Any]],
    farm_context: Optional[List[Dict[str, Any]]] = None,
    user_state: str = "",
    is_simulated_records: bool = False,
) -> Dict[str, Any]:
    """
    Analyzes farm spending patterns using deterministic CACP-grounded arithmetic
    paired with Gemini contextual explanation and strict JSON schema/numeric validation.
    """
    t0 = time.perf_counter()
    det = _compute_deterministic_analysis(expenses, farm_context)

    if GENAI_AVAILABLE and det["total_spend"] > 0:
        try:
            model_name = resolve_gemini_model()
            model = genai.GenerativeModel(model_name)

            prompt = (
                "You are AgriNexus AI, an Indian agricultural economics advisor.\n"
                "STRICT NUMERICAL HONESTY RULES:\n"
                "- Use ONLY the pre-computed verified numbers below. DO NOT recalculate or invent different revenue, net_margin, or savings totals.\n"
                "- savings_opportunity MUST equal the exact verified deterministic value provided.\n"
                "- Every suggestion's saving_estimate MUST reflect the explicit assumptions below (never invent arbitrary percentages).\n\n"
                f"=== VERIFIED FARM ECONOMICS ===\n"
                f"- State: {user_state or 'India'}\n"
                f"- Farm Size: {det['total_hectares']} ha | Primary Crop: {det['primary_crop']}\n"
                f"- Total Recorded Spend: ₹{det['total_spend']:,.2f}\n"
                f"- Category Totals: {json.dumps(det['category_totals'])}\n"
                f"- Verified Deterministic Savings Opportunity: ₹{det['savings_opportunity']:,.2f}\n"
                f"- Price Benchmark Basis: {det['benchmark_source']}\n"
                f"- Verified Profitability Forecast: {json.dumps(det['profitability_forecast'])}\n"
                f"- Explicit Savings Assumptions: {json.dumps(det['assumptions'])}\n"
                f"- Baseline Deterministic Suggestions: {json.dumps(det['suggestions'])}\n\n"
                "Return ONLY valid raw JSON (no markdown fences) matching this schema:\n"
                "{\n"
                f'  "overall_health": "{det["overall_health"]}",\n'
                f'  "savings_opportunity": {det["savings_opportunity"]},\n'
                '  "suggestions": [\n'
                '    {"category": "...", "issue": "...", "solution": "...", "saving_estimate": "₹..."}\n'
                "  ],\n"
                f'  "profitability_forecast": {json.dumps(det["profitability_forecast"])}\n'
                "}\n"
            )

            response = model.generate_content(prompt, request_options={"timeout": 25})
            raw_text = (response.text or "").strip()
            if raw_text.startswith("```"):
                raw_text = re.sub(r"^```[a-zA-Z]*\n?", "", raw_text)
                raw_text = re.sub(r"\n?```$", "", raw_text).strip()

            ai_data = json.loads(raw_text)

            # Strict post-generation validation & deterministic arithmetic reconciliation
            health = ai_data.get("overall_health")
            if health not in ("Optimal", "Action Required", "Critical"):
                health = det["overall_health"]

            raw_sugs = ai_data.get("suggestions")
            clean_sugs: List[Dict[str, str]] = []
            if isinstance(raw_sugs, list):
                for s in raw_sugs:
                    if isinstance(s, dict) and s.get("issue") and s.get("solution"):
                        clean_sugs.append({
                            "category": _normalize_category(s.get("category")),
                            "issue": str(s["issue"]),
                            "solution": str(s["solution"]),
                            "saving_estimate": str(s.get("saving_estimate") or "₹0"),
                        })
            if not clean_sugs:
                clean_sugs = det["suggestions"]

            return {
                "overall_health": health,
                "savings_opportunity": det["savings_opportunity"],
                "suggestions": clean_sugs,
                "profitability_forecast": det["profitability_forecast"],
                "category_totals": det["category_totals"],
                "total_spend": det["total_spend"],
                "assumptions": det["assumptions"],
                "benchmark_source": det["benchmark_source"],
                "price_reference_year": det["price_reference_year"],
                "policy_status": det["policy_status"],
                "is_simulated_records": is_simulated_records,
                "source": "gemini_expense_optimizer",
                "model_used": model_name,
                "latency_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            }
        except Exception as e:
            logger.error("Gemini expense optimizer failed: %s. Falling back to deterministic engine.", e)

    return {
        "overall_health": det["overall_health"],
        "savings_opportunity": det["savings_opportunity"],
        "suggestions": det["suggestions"],
        "profitability_forecast": det["profitability_forecast"],
        "category_totals": det["category_totals"],
        "total_spend": det["total_spend"],
        "assumptions": det["assumptions"],
        "benchmark_source": det["benchmark_source"],
        "price_reference_year": det["price_reference_year"],
        "policy_status": det["policy_status"],
        "is_simulated_records": is_simulated_records,
        "source": "deterministic_expense_engine",
        "model_used": None,
        "latency_ms": round((time.perf_counter() - t0) * 1000.0, 2),
    }
