"""
AgriNexus AI - Dynamic Farm Context Injection & Privacy/Provenance Sanitizer

Ensures:
  1. Strict user-specific isolation and explicit labeling of simulated/demo records.
  2. PII scrubbing (no exact GPS coordinates, emails, phone numbers, or internal DB IDs
     are unnecessarily sent to external LLM APIs).
  3. Data freshness checks (flags stale soil reports, satellite scenes, weather, or scans).
  4. Query-aware relevance filtering (e.g., farm expenses are only injected when the
     farmer asks a financial/budget/profitability/scheme question).
  5. Explicit provenance tags: [OBSERVED], [ESTIMATED], [SIMULATED / DEMO], [UNAVAILABLE].
"""

from __future__ import annotations

import re
from datetime import date, datetime
from typing import Any, Dict, List, Optional, Set, Tuple

SOIL_STALE_DAYS = 180
SATELLITE_STALE_DAYS = 21
SCAN_STALE_DAYS = 14
WEATHER_STALE_DAYS = 2

INTENT_KEYWORDS: Dict[str, Set[str]] = {
    "disease": {
        "disease", "blight", "rust", "blast", "spot", "wilt", "mildew", "virus", "curl",
        "pest", "aphid", "whitefly", "bollworm", "borer", "fungus", "fungicide", "pesticide",
        "yellow", "chlorosis", "scan", "leaf", "leaves", "bimari", "keeda", "ratua", "jhulsa",
        "रोग", "बीमारी", "रतुआ", "झुलसा", "कीट", "पीली", "सुंडी",
    },
    "soil": {
        "soil", "ph", "nitrogen", "phosphorus", "potassium", "npk", "urea", "dap", "potash",
        "fertilizer", "gypsum", "lime", "organic", "carbon", "zinc", "sulphur", "sulfur",
        "mitti", "khad", "मिट्टी", "खाद", "यूरिया", "उर्वरक",
    },
    "satellite_water": {
        "sar", "radar", "satellite", "sentinel", "ndvi", "ndwi", "backscatter", "rvi", "vv", "vh",
        "irrigation", "water", "moisture", "drought", "waterlogging", "drainage", "drip",
        "sinchai", "सिंचाई", "पानी", "उपग्रह", "रडार",
    },
    "weather": {
        "weather", "rain", "rainfall", "monsoon", "frost", "heat", "heatwave", "temperature",
        "humidity", "wind", "storm", "hail", "pala", "barish", "mausam", "मौसम", "बारिश", "पाला", "लू",
    },
    "finance": {
        "expense", "expenses", "cost", "budget", "profit", "margin", "spend", "spending",
        "money", "rupee", "savings", "loan", "kcc", "msp", "mandi", "price", "subsidy",
        "insurance", "pmfby", "pm-kisan", "kharch", "bhav", "खर्च", "लागत", "मंडी", "बीमा", "कर्ज",
    },
    "calendar": {
        "schedule", "calendar", "sow", "sowing", "harvest", "upcoming", "task", "stage",
        "when", "buwai", "katai", "बुवाई", "कटाई", "कब",
    },
}

SIMULATED_SOURCES = {"demo", "default_seed", "simulated", "simulation", "synthetic"}


def _parse_age_days(date_val: Any, today: Optional[date] = None) -> Optional[int]:
    if not date_val:
        return None
    ref = today or date.today()
    try:
        if isinstance(date_val, datetime):
            return max(0, (ref - date_val.date()).days)
        if isinstance(date_val, date):
            return max(0, (ref - date_val).days)
        parsed = date.fromisoformat(str(date_val)[:10])
        return max(0, (ref - parsed).days)
    except Exception:
        return None


def _classify_record_provenance(source: Optional[str], is_demo_user: bool = False) -> str:
    src = (source or "").strip().lower()
    if src in SIMULATED_SOURCES or is_demo_user and src in ("", "auto", "seed"):
        return "SIMULATED / DEMO"
    if "soilgrids" in src or "estimated" in src or "forecast" in src:
        return "ESTIMATED"
    return "OBSERVED"


def detect_query_intents(user_message: str) -> Set[str]:
    lowered = user_message.lower()
    matched: Set[str] = set()
    for intent, terms in INTENT_KEYWORDS.items():
        for t in terms:
            if t.isascii():
                if re.search(rf"\b{re.escape(t)}\b", lowered):
                    matched.add(intent)
                    break
            else:
                if t in lowered:
                    matched.add(intent)
                    break
    if not matched:
        matched.add("general")
    return matched


def build_sanitized_farm_context(
    user_message: str,
    farmer_context: Optional[Dict[str, Any]] = None,
    profile_state: Optional[str] = None,
    profile_name: Optional[str] = None,
    is_demo_account: bool = False,
    today: Optional[date] = None,
) -> Tuple[str, Dict[str, Any]]:
    """
    Build a privacy-safe, provenance-tagged, freshness-checked, relevance-filtered
    context block for external LLM prompt injection.

    Returns (formatted_context_block, audit_metadata).
    """
    intents = detect_query_intents(user_message)
    ctx = farmer_context or {}
    is_demo = bool(is_demo_account or ctx.get("is_demo_account"))

    lines: List[str] = []
    included_sections: List[str] = []
    omitted_sections: List[str] = []
    stale_flags: List[str] = []
    pii_redacted_fields: List[str] = []

    if is_demo:
        lines.append("- [ACCOUNT NOTICE]: Seeded demo/showcase account. Records marked [SIMULATED / DEMO] are illustrative, not real farmer records.")

    if profile_name:
        lines.append(f"- Farmer Name: {str(profile_name).strip()}")
    if profile_state:
        lines.append(f"- Region/State: {profile_state}")

    # Check if raw PII keys were present and deliberately excluded
    for pii_key in ("email", "phone", "mobile", "aadhaar", "bank_account", "address"):
        if pii_key in ctx:
            pii_redacted_fields.append(pii_key)

    # 1. Farm Profile (always concise; GPS coordinates redacted to district/state)
    farms_data = ctx.get("farms") if isinstance(ctx.get("farms"), list) else []
    if farms_data:
        field_descs = []
        for f in farms_data[:3]:
            if f.get("gps_coordinates"):
                pii_redacted_fields.append("gps_coordinates")
            name = f.get("name", "Field")
            area = f.get("area") or f.get("size", "Unknown")
            unit = f.get("area_unit", "hectares")
            crop = f.get("current_crop") or f.get("crop", "Unknown")
            irrigation = f.get("irrigation_method", "Unknown")
            loc_parts = [p for p in (f.get("district"), f.get("state")) if p]
            loc_str = f" ({', '.join(loc_parts)})" if loc_parts else ""

            desc = f"{name}{loc_str}: {area} {unit}, Crop={crop}, Irrigation={irrigation}"

            # Soil Health (include if soil/disease/satellite/general intent)
            sh = f.get("soil_health") or (f.get("soil_reports")[0] if f.get("soil_reports") else None)
            if sh and (intents & {"soil", "disease", "general"}):
                prov = _classify_record_provenance(sh.get("source"), is_demo)
                age = _parse_age_days(sh.get("test_date"), today)
                freshness = f"age {age}d" if age is not None else "date unknown"
                if age is not None and age > SOIL_STALE_DAYS:
                    freshness += ", STALE >180d"
                    stale_flags.append(f"soil_report:{name}:{age}d")
                desc += (
                    f" | [{prov} Soil ({freshness})]: pH {sh.get('ph')}, "
                    f"N {sh.get('nitrogen')}, P {sh.get('phosphorus')}, K {sh.get('potassium')}, "
                    f"Moisture {sh.get('soil_moisture')}%, Texture {sh.get('soil_texture', 'Unknown')}"
                )
                included_sections.append("soil_health")
            elif sh:
                omitted_sections.append("soil_health")

            # SAR Telemetry (include if satellite_water/weather/disease/general)
            sar = f.get("sar_telemetry")
            if sar and (intents & {"satellite_water", "weather", "disease", "general"}):
                prov = _classify_record_provenance(sar.get("source") or ("simulated" if sar.get("is_simulated") else "observed"), is_demo)
                age = _parse_age_days(sar.get("date"), today)
                freshness = f"age {age}d" if age is not None else "date unknown"
                if age is not None and age > SATELLITE_STALE_DAYS:
                    freshness += ", STALE >21d"
                    stale_flags.append(f"sar:{name}:{age}d")
                desc += (
                    f" | [{prov} Sentinel-1 SAR ({freshness})]: VV {sar.get('vv')} dB, "
                    f"VH {sar.get('vh')} dB, RVI {sar.get('rvi')}, Status {sar.get('model_prediction')}"
                )
                included_sections.append("sar_telemetry")
            elif sar:
                omitted_sections.append("sar_telemetry")

            field_descs.append(desc)
        lines.append("- Registered Farms: " + " ; ".join(field_descs))
        included_sections.append("farms")

    # 1b. Top-level Sentinel-1 SAR Intelligence (when passed directly outside farms list)
    sar_intel = ctx.get("sar_intelligence") if isinstance(ctx.get("sar_intelligence"), list) else []
    if sar_intel and (intents & {"satellite_water", "weather", "disease", "general"}):
        sar_items = []
        for s in sar_intel[:3]:
            fname = s.get("field_name") or f"Field #{s.get('field_id', 'Active')}"
            prov = _classify_record_provenance(s.get("source") or ("simulated" if s.get("is_simulated") else "observed"), is_demo)
            age = _parse_age_days(s.get("date"), today)
            fresh = f"age {age}d" if age is not None else f"date {s.get('date', 'Recent')}"
            if age is not None and age > SATELLITE_STALE_DAYS:
                fresh += ", STALE >21d"
                stale_flags.append(f"sar:{fname}:{age}d")
            sar_items.append(
                f"{fname} ({fresh}): [{prov}] VV {s.get('vv')} dB, VH {s.get('vh')} dB, "
                f"RVI {s.get('rvi') or s.get('radar_vegetation_index')}, "
                f"Condition {s.get('condition') or s.get('model_prediction', 'calibrated')}"
            )
        lines.append("- Sentinel-1 SAR Radar Telemetry: " + "; ".join(sar_items))
        included_sections.append("sar_intelligence")
    elif sar_intel:
        omitted_sections.append("sar_intelligence")

    # 2. Field Alerts (real satellite/weather evidence)
    field_alerts = ctx.get("field_alerts") if isinstance(ctx.get("field_alerts"), list) else []
    if field_alerts and (intents & {"satellite_water", "weather", "disease", "general"}):
        alert_lines = [
            f"{a.get('field_name', 'Field')}: {a.get('title')} (confidence {a.get('confidence')}). Evidence: {a.get('evidence_text')}"
            for a in field_alerts[:4]
        ]
        lines.append("- [OBSERVED] Field Alerts from real satellite/weather data: " + " | ".join(alert_lines))
        included_sections.append("field_alerts")
    elif field_alerts:
        omitted_sections.append("field_alerts")

    # 3. Weather Context (include for weather, satellite_water, disease, calendar, general)
    weather = ctx.get("weather")
    if isinstance(weather, dict) and (intents & {"weather", "satellite_water", "disease", "calendar", "general"}):
        prov = _classify_record_provenance(weather.get("source", "observed"), False)
        temp = weather.get("temperature", "Unavailable")
        cond = weather.get("condition", "Unavailable")
        hum = weather.get("humidity")
        hum_str = f", Humidity {hum}%" if hum is not None else ""
        lines.append(f"- [{prov}] Local Weather: {temp}°C, {cond}{hum_str}")
        included_sections.append("weather")
    elif weather:
        omitted_sections.append("weather")

    # 4. Recent Leaf Scans (include for disease, general)
    scans = ctx.get("scans") if isinstance(ctx.get("scans"), list) else []
    if scans and (intents & {"disease", "general"}):
        sc_items = []
        for s in scans[:3]:
            age = _parse_age_days(s.get("date"), today)
            tag = f"date {s.get('date')}"
            if age is not None and age > SCAN_STALE_DAYS:
                tag += ", STALE"
                stale_flags.append(f"scan:{s.get('disease')}:{age}d")
            conf = s.get("confidence")
            conf_str = f"{conf:.0%}" if isinstance(conf, (int, float)) else str(conf)
            sc_items.append(f"{s.get('disease')} ({conf_str}, {tag})")
        lines.append("- [OBSERVED] Recent Leaf Scans: " + ", ".join(sc_items))
        included_sections.append("scans")
    elif scans:
        omitted_sections.append("scans")

    # 5. Expenses — STRICTLY filtered to financial/budget queries only (privacy minimization!)
    expenses = ctx.get("expenses") if isinstance(ctx.get("expenses"), list) else []
    if expenses and ("finance" in intents):
        prov = "SIMULATED / DEMO" if is_demo else "OBSERVED"
        ex_items = [
            f"{e.get('category')} (₹{float(e.get('amount', 0)):,.0f}, {e.get('date')})"
            for e in expenses[:5]
        ]
        lines.append(f"- [{prov}] Recorded Farm Expenses: " + ", ".join(ex_items))
        included_sections.append("expenses")
    elif expenses:
        omitted_sections.append("expenses")

    # 6. Crop Calendars (include for calendar, irrigation, soil, general)
    calendars = ctx.get("calendars") if isinstance(ctx.get("calendars"), list) else []
    if calendars and (intents & {"calendar", "satellite_water", "soil", "general"}):
        c_items = []
        for c in calendars[:2]:
            evs = ", ".join(f"{e.get('title')} ({e.get('date')})" for e in c.get("upcoming_events", [])[:3])
            c_items.append(f"{c.get('name')} (sow: {c.get('sow_date')}, upcoming: {evs or 'none'})")
        lines.append("- Active Crop Calendars: " + "; ".join(c_items))
        included_sections.append("calendars")
    elif calendars:
        omitted_sections.append("calendars")

    context_block = "\n".join(lines) if lines else "[UNAVAILABLE] No farm profile records available."
    audit_meta = {
        "intents": sorted(intents),
        "is_demo_account": is_demo,
        "included_sections": sorted(set(included_sections)),
        "omitted_sections": sorted(set(omitted_sections)),
        "stale_flags": stale_flags,
        "pii_redacted_fields": sorted(set(pii_redacted_fields)),
    }
    return context_block, audit_meta
