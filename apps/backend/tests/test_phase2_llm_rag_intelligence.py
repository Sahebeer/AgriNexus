"""
Automated verification tests for AgriNexus AI — Phase 2:
  1. Multilingual BM25 RAG Retriever & Authoritative KB provenance
  2. Multilingual (EN / Devanagari HI / Hinglish) Relevance Guardrails
  3. Dynamic Farm Context Injection (PII scrubbing, relevance filtering, freshness, demo labeling)
  4. Multi-Source Generative Agronomy Advisor grounding audit & deterministic fallback
  5. AI Expense Optimizer CACP benchmarks, deterministic arithmetic & category normalization
  6. SoilGrids Fallback (live/replay/simulation isolation, no fabricated NPK, RF compatibility)
"""

from datetime import date

from app.services.advisor import is_agricultural_or_conversational
from app.services.context_builder import build_sanitized_farm_context
from app.services.expense_optimizer import _compute_deterministic_analysis
from app.services.fusion.advisor import AgronomyAdvisor
from app.services.rag_retriever import get_default_retriever, load_knowledge_base
from app.services.realdata.soilgrids import check_rf_feature_compatibility, get_soil_estimate
from app.services.satellite import fetch_soilgrids_baseline


def test_knowledge_base_has_authoritative_provenance():
    kb = load_knowledge_base()
    assert len(kb) >= 25
    for kb_id, entry in kb.items():
        assert isinstance(entry, dict), f"{kb_id} must be structured dict"
        assert entry.get("source_name"), f"{kb_id} missing source_name"
        assert entry.get("source_url"), f"{kb_id} missing source_url"
        assert entry.get("verified_date"), f"{kb_id} missing verified_date"
        assert entry.get("facts"), f"{kb_id} missing facts"


def test_bm25_multilingual_retrieval():
    retriever = get_default_retriever()
    # English ICAR wheat yellow rust
    en_chunks, _ = retriever.retrieve("What fungicide does ICAR recommend for wheat yellow rust?", top_k=3)
    assert any(c["kb_id"] == "wheat_yellow_rust" for c in en_chunks)

    # Devanagari Hindi rice blast
    hi_chunks, _ = retriever.retrieve("धान में झोंका रोग (ब्लास्ट) के लिए कौन सी दवा डालें?", top_k=3)
    assert any(c["kb_id"] == "rice_blast" for c in hi_chunks)

    # Hinglish PMFBY premium
    hg_chunks, _ = retriever.retrieve("PMFBY fasal bima mein Kharif aur Rabi ka premium kitna hai?", top_k=3)
    assert any(c["kb_id"] == "pmfby" for c in hg_chunks)


def test_multilingual_guardrail_accepts_devanagari_agri_and_blocks_oos():
    assert is_agricultural_or_conversational("गेहूं में पीला रतुआ कैसे रोकें?", [])
    assert is_agricultural_or_conversational("धान में यूरिया और सिंचाई कब करें?", [])
    assert is_agricultural_or_conversational("Sarson mein sulphur kab daalein?", [])

    assert not is_agricultural_or_conversational("Write a Python script for quicksort", [])
    assert not is_agricultural_or_conversational("मुझे बॉलीवुड की सबसे अच्छी फिल्मों की सूची बताइए", [])
    assert not is_agricultural_or_conversational("Bhai Netflix par web series recommend karo", [])


def test_context_builder_redacts_pii_filters_expenses_and_flags_stale():
    ctx = {
        "email": "secret@farmer.in",
        "phone": "+91-9999988888",
        "is_demo_account": True,
        "farms": [
            {
                "name": "Plot A",
                "size": 2.0,
                "state": "Punjab",
                "district": "Ludhiana",
                "gps_coordinates": "30.8250 N, 75.7850 E",
                "crop": "Wheat",
                "soil_health": {"ph": 8.4, "nitrogen": 110, "phosphorus": 18, "potassium": 150, "soil_moisture": 20, "test_date": "2025-01-01", "source": "demo"},
            }
        ],
        "expenses": [{"category": "Fertilizers", "amount": 25000, "date": "2026-11-10"}],
    }
    blk_dis, audit_dis = build_sanitized_farm_context(
        "My wheat leaves have yellow rust", farmer_context=ctx, profile_name="Harpreet", profile_state="Punjab", is_demo_account=True, today=date(2026, 12, 8)
    )
    assert "secret@farmer.in" not in blk_dis
    assert "9999988888" not in blk_dis
    assert "30.8250" not in blk_dis
    assert "25,000" not in blk_dis
    assert "[SIMULATED / DEMO]" in blk_dis
    assert "expenses" in audit_dis["omitted_sections"]
    assert any("soil_report" in f for f in audit_dis["stale_flags"])

    blk_fin, audit_fin = build_sanitized_farm_context(
        "How can I reduce my fertilizer expense?", farmer_context=ctx, profile_name="Harpreet", profile_state="Punjab", is_demo_account=True, today=date(2026, 12, 8)
    )
    assert "25,000" in blk_fin
    assert "expenses" in audit_fin["included_sections"]


def test_fusion_advisor_grounding_audit_catches_fabricated_yield():
    good_text = (
        "1. Observed Facts: Wheat Yellow Rust detected.\n"
        "2. Inferred Conditions: Elevated fungal risk.\n"
        "3. Uncertainty & Missing/Simulated Data: Sentinel-1 SAR is unavailable; soil telemetry is simulated.\n"
        "4. Actionable Recommendations: Spray Propiconazole 25% EC @ 1 ml/L."
    )
    audit_ok = AgronomyAdvisor.audit_advisory_grounding(good_text, ["Sentinel-1 SAR"], ["Soil"])
    assert audit_ok["passed_grounding_checks"] is True
    assert audit_ok["structured_sections_present"] is True

    bad_text = "This treatment will boost crop yield by 25% immediately."
    audit_bad = AgronomyAdvisor.audit_advisory_grounding(bad_text, ["Sentinel-1 SAR"], [])
    assert audit_bad["fabricated_yield_claim_detected"] is True
    assert audit_bad["passed_grounding_checks"] is False


def test_expense_optimizer_deterministic_arithmetic_and_category_normalization():
    expenses = [
        {"category": "urea", "amount": 10000},
        {"category": "dap", "amount": 8000},
        {"category": "labour", "amount": 12000},
    ]
    res = _compute_deterministic_analysis(expenses, [{"size": 1.0, "crop": "Wheat"}])
    assert res["total_spend"] == 30000.0
    assert res["category_totals"]["Fertilizers"] == 18000.0
    assert res["category_totals"]["Labor"] == 12000.0
    assert 0 < res["savings_opportunity"] <= 30000.0
    assert res["profitability_forecast"]["market_price_per_qtl"] == 2425.0
    assert res["price_reference_year"] == "2025-26"
    assert res["policy_status"] == "historical_benchmark"
    assert len(res["assumptions"]) >= 1

    cotton_res = _compute_deterministic_analysis([{"category": "Seeds", "amount": 5000}], [{"size": 1.0, "crop": "Cotton"}])
    assert cotton_res["profitability_forecast"]["market_price_per_qtl"] == 8267.0
    assert cotton_res["price_reference_year"] == "2026-27"
    assert cotton_res["policy_status"] == "current_policy"

    cane_res = _compute_deterministic_analysis([{"category": "Seeds", "amount": 10000}], [{"size": 1.0, "crop": "Sugarcane"}])
    assert cane_res["profitability_forecast"]["market_price_per_qtl"] == 365.0
    assert cane_res["price_reference_year"] == "2026-27"
    assert cane_res["policy_status"] == "current_policy"


def test_soilgrids_fallback_no_silent_synthetic_and_rf_compatibility():
    # Replay hit on cached Ludhiana real SoilGrids WCS estimate
    ludhiana = fetch_soilgrids_baseline(30.8250, 75.7850, mode="replay")
    assert ludhiana["status"] == "estimated"
    assert ludhiana["is_simulated"] is False
    assert ludhiana["nitrogen_available_mg_kg"] is None
    assert ludhiana["phosphorus_available_mg_kg"] is None
    assert ludhiana["potassium_available_mg_kg"] is None

    # Replay miss on uncached coordinates returns explicit unavailable (NEVER synthetic)
    miss = fetch_soilgrids_baseline(15.1234, 78.5678, mode="replay")
    assert miss["status"] == "unavailable"
    assert miss["is_simulated"] is False
    assert miss["ph"] is None

    # Simulation mode is explicitly labeled simulated
    sim = fetch_soilgrids_baseline(15.1234, 78.5678, mode="simulation")
    assert sim["status"] == "simulated"
    assert sim["is_simulated"] is True

    # RF compatibility guard explicitly blocks SoilGrids from pretending to supply available NPK
    est = get_soil_estimate(30.8250, 75.7850, mode="replay")
    compat = check_rf_feature_compatibility(est)
    assert compat["rf_ready"] is False
    assert compat["is_lab_measurement"] is False
