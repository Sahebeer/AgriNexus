"""
AgriNexus AI - Multi-Source Generative Agronomy Advisor
Strictly consumes verified ML, remote-sensing (Sentinel-1 SAR, Sentinel-2 L2A),
soil, weather, and fusion provenance to synthesize structured farmer advisories
that explicitly separate:
  1. Observed Facts
  2. Inferred Conditions
  3. Uncertainty, Conflicts & Missing/Simulated Data
  4. Actionable Recommendations
"""

from __future__ import annotations

import logging
import re
import time
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

try:
    import google.generativeai as genai
    GEMINI_AVAILABLE = True
except ImportError:
    GEMINI_AVAILABLE = False

_FABRICATED_YIELD_RE = re.compile(
    r"\b(increase|boost|improve|gain|higher|save)\w*\s+(?:crop\s+)?yield\s+(?:by\s+)?\d+\s*(?:[-–to]+\s*\d+)?\s*%",
    re.IGNORECASE,
)


class AgronomyAdvisor:
    """Synthesizes farmer-friendly explanations grounded strictly in provenance-labeled facts."""

    def __init__(self, api_key: Optional[str] = None):
        from app.core.gemini import GEMINI_API_KEY, resolve_gemini_model
        self.api_key = api_key or GEMINI_API_KEY
        self.model_name: Optional[str] = None
        if self.api_key and GEMINI_AVAILABLE:
            try:
                genai.configure(api_key=self.api_key)
                self.model_name = resolve_gemini_model()
                self.model = genai.GenerativeModel(self.model_name)
                self.enabled = True
            except Exception as e:
                logger.warning("Failed to configure Gemini model: %s", e)
                self.enabled = False
        else:
            self.enabled = False

    @staticmethod
    def _classify_telemetry_label(telemetry: Optional[Dict[str, Any]]) -> str:
        if not telemetry:
            return "UNAVAILABLE"
        if telemetry.get("is_simulated") or telemetry.get("is_demo") or (
            isinstance(telemetry.get("provenance"), dict)
            and telemetry["provenance"].get("classification") == "simulated"
        ):
            return "SIMULATED"
        if isinstance(telemetry.get("provenance"), dict):
            return str(telemetry["provenance"].get("classification", "OBSERVED")).upper()
        src = str(telemetry.get("source", "")).lower()
        if "soilgrids" in src or "estimated" in src:
            return "ESTIMATED"
        if src in ("simulated", "simulation", "demo", "default_seed"):
            return "SIMULATED"
        return "OBSERVED"

    @staticmethod
    def audit_advisory_grounding(
        text: str,
        unavailable_modalities: List[str],
        simulated_modalities: List[str],
    ) -> Dict[str, Any]:
        """Deterministic post-generation grounding check."""
        lowered = text.lower()
        has_fabricated_yield = bool(_FABRICATED_YIELD_RE.search(text))
        has_sections = all(
            marker in lowered
            for marker in ("observed", "inferred", "uncertain", "recommend")
        )
        mentions_missing = True
        if unavailable_modalities:
            mentions_missing = any(
                tok in lowered for tok in ("unavailable", "missing", "not available", "no ", "absent")
            )
        mentions_simulated = True
        if simulated_modalities:
            mentions_simulated = any(
                tok in lowered for tok in ("simulated", "synthetic", "demo", "not real")
            )
        return {
            "structured_sections_present": has_sections,
            "fabricated_yield_claim_detected": has_fabricated_yield,
            "missing_data_acknowledged": mentions_missing,
            "simulated_data_disclosed": mentions_simulated,
            "passed_grounding_checks": (not has_fabricated_yield) and mentions_missing and mentions_simulated,
        }

    def generate_agronomy_guidance(
        self,
        ml_diagnosis: Dict[str, Any],
        sar_telemetry: Optional[Dict[str, Any]] = None,
        sentinel2_telemetry: Optional[Dict[str, Any]] = None,
        fusion_result: Optional[Dict[str, Any]] = None,
        weather_telemetry: Optional[Dict[str, Any]] = None,
        soil_telemetry: Optional[Dict[str, Any]] = None,
        language: str = "en",
    ) -> Dict[str, Any]:
        """
        Accepts verified facts from ground vision, Sentinel-1 SAR, Sentinel-2 L2A,
        weather, soil telemetry, and fusion output, and produces an actionable farmer
        advisory report with strict provenance boundaries.
        """
        t0 = time.perf_counter()
        crop = ml_diagnosis.get("crop", "Crop")
        disease_name = ml_diagnosis.get("disease_name", "Pathology")
        confidence = float(ml_diagnosis.get("disease_confidence", 0.0) or 0.0)
        status = ml_diagnosis.get("status", "diagnosed")
        treatment = ml_diagnosis.get("treatment", "Consult local extension services.")
        prevention = ml_diagnosis.get("prevention", "Maintain balanced irrigation.")

        sar_label = self._classify_telemetry_label(sar_telemetry)
        s2_label = self._classify_telemetry_label(sentinel2_telemetry)
        wx_label = self._classify_telemetry_label(weather_telemetry)
        soil_label = self._classify_telemetry_label(soil_telemetry)

        unavailable_modalities: List[str] = []
        simulated_modalities: List[str] = []
        for mod_name, lbl in (
            ("Sentinel-1 SAR", sar_label),
            ("Sentinel-2 Optical", s2_label),
            ("Weather", wx_label),
            ("Soil", soil_label),
        ):
            if lbl == "UNAVAILABLE":
                unavailable_modalities.append(mod_name)
            elif lbl == "SIMULATED":
                simulated_modalities.append(mod_name)

        conflicts = (fusion_result or {}).get("conflicts", [])
        uncertainty = (fusion_result or {}).get("uncertainty_level", "unknown")
        temporal = (fusion_result or {}).get("temporal_consistency", {})
        fusion_alerts = (fusion_result or {}).get("alerts", [])

        sar_note = (
            f"[{sar_label}] Sentinel-1 SAR condition: '{sar_telemetry.get('condition')}' "
            f"(VV: {sar_telemetry.get('features', {}).get('vv')} dB, "
            f"VH: {sar_telemetry.get('features', {}).get('vh')} dB, "
            f"RVI: {sar_telemetry.get('features', {}).get('rvi')})."
            if sar_telemetry
            else "[UNAVAILABLE] No Sentinel-1 SAR radar telemetry available."
        )
        s2_note = (
            f"[{s2_label}] Sentinel-2 optical NDVI: {sentinel2_telemetry.get('ndvi_mean')}"
            + (f", NDWI: {sentinel2_telemetry.get('ndwi')}" if sentinel2_telemetry.get("ndwi") is not None else "")
            + "."
            if sentinel2_telemetry and sentinel2_telemetry.get("ndvi_mean") is not None
            else "[UNAVAILABLE] No recent clear Sentinel-2 optical observation available."
        )
        wx_note = (
            f"[{wx_label}] Local Weather: temp={weather_telemetry.get('temperature')}°C, "
            f"humidity={weather_telemetry.get('humidity')}%, "
            f"rainfall={weather_telemetry.get('rainfall', weather_telemetry.get('precipitation', 'N/A'))} mm."
            if weather_telemetry
            else "[UNAVAILABLE] No weather telemetry provided."
        )
        soil_note = (
            f"[{soil_label}] Soil Telemetry: pH={soil_telemetry.get('ph')}, "
            f"moisture={soil_telemetry.get('soil_moisture')}%, "
            f"N={soil_telemetry.get('nitrogen', 'N/A')}, P={soil_telemetry.get('phosphorus', 'N/A')}, "
            f"K={soil_telemetry.get('potassium', 'N/A')}, texture={soil_telemetry.get('soil_texture', 'N/A')}."
            if soil_telemetry
            else "[UNAVAILABLE] No soil laboratory or sensor telemetry provided."
        )

        def _deterministic_payload() -> Dict[str, Any]:
            obs_lines = [
                f"[OBSERVED] Ground vision: {disease_name} on {crop} (status={status}, score={int(confidence * 100)}%).",
                sar_note, s2_note, wx_note, soil_note,
            ]
            unc_parts = [f"Uncertainty level: {uncertainty}."]
            if unavailable_modalities:
                unc_parts.append(f"Unavailable modalities: {', '.join(unavailable_modalities)}.")
            if simulated_modalities:
                unc_parts.append(f"Simulated modalities (not real field measurements): {', '.join(simulated_modalities)}.")
            if conflicts:
                unc_parts.append("Cross-modal conflicts: " + "; ".join(c.get("detail", "") for c in conflicts))
            advisory_text = (
                "1. Observed Facts:\n- " + "\n- ".join(obs_lines)
                + "\n\n2. Inferred Conditions:\n- "
                + (fusion_alerts[0].get("rationale") if fusion_alerts else f"Primary signal is ground diagnosis of {disease_name}.")
                + "\n\n3. Uncertainty & Missing/Simulated Data:\n- " + " ".join(unc_parts)
                + f"\n\n4. Actionable Recommendations:\n- Immediate Treatment: {treatment}\n- Prevention: {prevention}\n- Verify field conditions before spraying or irrigating."
            )
            return {
                "source": "deterministic_knowledge_base",
                "model_used": None,
                "summary": f"[OBSERVED] Diagnosed {disease_name} for {crop} ({int(confidence * 100)}% classifier score).",
                "advisory_text": advisory_text,
                "action_items": [
                    f"Immediate Treatment: {treatment}",
                    f"Long-term Prevention: {prevention}",
                    "Inspect surrounding plants within a 5-meter radius for symptom spread.",
                ],
                "treatment": treatment,
                "prevention": prevention,
                "sar_integration_note": sar_note,
                "sentinel2_integration_note": s2_note,
                "weather_integration_note": wx_note,
                "soil_integration_note": soil_note,
                "uncertainty_level": uncertainty,
                "conflicts": conflicts,
                "unavailable_modalities": unavailable_modalities,
                "simulated_modalities": simulated_modalities,
                "grounding_audit": self.audit_advisory_grounding(advisory_text, unavailable_modalities, simulated_modalities),
                "latency_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            }

        if not self.enabled:
            return _deterministic_payload()

        prompt = (
            "You are AgriNexus Senior Agronomist. Follow STRICT scientific data honesty rules:\n"
            "- NEVER invent measurements, chemical dosages not in the curated inputs, or guaranteed yield gain percentages.\n"
            "- NEVER treat [SIMULATED] or [UNAVAILABLE] modalities as real field observations.\n"
            "- NEVER alter or contradict the ground vision leaf diagnosis.\n"
            f"- Respond in language code: '{language}'.\n\n"
            "VERIFIED MULTI-SOURCE INPUTS:\n"
            f"- [OBSERVED] Ground Vision: Crop={crop} | Status={status} | Diagnosis={disease_name} (classifier score: {int(confidence * 100)}%)\n"
            f"- [CURATED KNOWLEDGE] Standard Treatment: {treatment}\n"
            f"- [CURATED KNOWLEDGE] Standard Prevention: {prevention}\n"
            f"- {sar_note}\n"
            f"- {s2_note}\n"
            f"- {wx_note}\n"
            f"- {soil_note}\n"
        )
        if fusion_alerts:
            prompt += "- [FUSION ENGINE ALERTS]: " + "; ".join(f"{a.get('severity')}: {a.get('title')} — {a.get('rationale')}" for a in fusion_alerts) + "\n"
        if conflicts:
            prompt += f"- [CROSS-MODAL CONFLICTS | UNCERTAINTY={uncertainty}]: " + "; ".join(c.get("detail", "") for c in conflicts) + "\n"
        if temporal and not temporal.get("consistent", True):
            prompt += f"- [TEMPORAL SKEW/STALENESS]: max_skew_days={temporal.get('max_skew_days')}, stale_sources={temporal.get('stale_sources')}\n"

        prompt += (
            "\nFormat your response strictly with these 4 clear headings:\n"
            "1. Observed Facts (cite ONLY the [OBSERVED] values above)\n"
            "2. Inferred Conditions (synthesize cross-modal agronomic risk without inventing numbers)\n"
            "3. Uncertainty & Missing/Simulated Data (explicitly list any [UNAVAILABLE], [ESTIMATED], [SIMULATED], stale, or conflicting signals)\n"
            "4. Actionable Recommendations (concise, practical 3-point farmer action plan grounded in the curated treatment/prevention)\n"
        )

        try:
            resp = self.model.generate_content(prompt, request_options={"timeout": 30})
            text = (resp.text or "").strip()
            audit = self.audit_advisory_grounding(text, unavailable_modalities, simulated_modalities)
            return {
                "source": "gemini_agronomy_advisor",
                "model_used": self.model_name,
                "advisory_text": text,
                "treatment": treatment,
                "prevention": prevention,
                "sar_integration_note": sar_note,
                "sentinel2_integration_note": s2_note,
                "weather_integration_note": wx_note,
                "soil_integration_note": soil_note,
                "uncertainty_level": uncertainty,
                "conflicts": conflicts,
                "unavailable_modalities": unavailable_modalities,
                "simulated_modalities": simulated_modalities,
                "grounding_audit": audit,
                "latency_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            }
        except Exception as e:
            logger.warning("Gemini API request failed: %s. Utilizing deterministic fallback.", e)
            return _deterministic_payload()
