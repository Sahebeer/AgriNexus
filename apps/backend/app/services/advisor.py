import os
import logging
import json
import re
import time
from pathlib import Path
from typing import Optional, List, Dict, Any, Union, Tuple

from app.services.rag_retriever import (
    get_default_retriever,
    retrieve_legacy_keyword,
    format_rag_context,
    load_knowledge_base,
)
from app.services.context_builder import build_sanitized_farm_context

logger = logging.getLogger(__name__)

# Attempt to configure the official google-generativeai package if key is provided
from app.core.gemini import GEMINI_API_KEY as GEMINI_KEY, resolve_gemini_model
GENAI_AVAILABLE = False

if GEMINI_KEY:
    try:
        import google.generativeai as genai
        genai.configure(api_key=GEMINI_KEY)
        GENAI_AVAILABLE = True
        logger.info("Google Generative AI service initialized successfully for Crop Advisor.")
    except Exception as e:
        logger.error(f"Failed to initialize Google GenAI SDK: {e}")

# Load local agricultural facts RAG database
KNOWLEDGE_BASE: Dict[str, Any] = load_knowledge_base()


# Agricultural vocabulary for relevance guardrail
AGRICULTURAL_TERMS = {
    # Crops & Plants
    "crop", "crops", "plant", "plants", "vegetation", "foliage", "seed", "seeds",
    "wheat", "rice", "paddy", "cotton", "tomato", "potato", "mustard", "sugarcane",
    "maize", "corn", "soybean", "barley", "millet", "bajra", "jowar", "pulses",
    "onion", "garlic", "chilli", "chili", "pepper", "brinjal", "eggplant", "mango", "citrus",
    "gram", "chickpea", "lentil", "groundnut", "peanut", "turmeric", "ginger", "sarson",
    "ganna", "gehun", "dhan", "tamatar", "aloo", "kapas", "fasal", "khet", "sabzi", "anaaj", "beej",
    # Soil & Nutrients
    "soil", "mitti", "ph", "nitrogen", "phosphorus", "potassium", "potash", "urea", "dap",
    "npk", "fertilizer", "khad", "manure", "compost", "vermicompost", "humus", "zinc",
    "iron", "sulphur", "sulfur", "boron", "organic", "calcium", "magnesium", "salinity",
    "alkaline", "acidic", "loam", "clay", "sandy", "nutrient", "nutrients", "fertigation",
    # Disease & Pests
    "disease", "pathogen", "pest", "pests", "insect", "insects", "fungus", "fungal",
    "bacteria", "bacterial", "virus", "viral", "blight", "rust", "rot", "wilt",
    "mildew", "leaf curl", "aphid", "aphids", "whitefly", "borer", "caterpillar",
    "jassid", "thrips", "mite", "spore", "chlorosis", "yellowing", "yellow leaf",
    "yellow leaves", "spots", "neem", "pesticide", "fungicide", "insecticide",
    "spray", "dosage", "dose", "bimari", "keeda", "daag", "peeli", "peela",
    # Water & Weather
    "water", "irrigation", "sinchai", "drip", "sprinkler", "flood", "canal", "borewell",
    "drainage", "moisture", "drought", "rain", "rainfall", "monsoon", "frost", "hail",
    "dew", "pala", "barish", "weather", "temperature", "humidity", "microclimate",
    # Farm Operations & Management
    "farm", "farmer", "farming", "kisaan", "kisan", "kheti", "acre", "hectare", "bigha",
    "yield", "harvest", "harvesting", "sow", "sowing", "plantation", "transplanting",
    "germination", "tillage", "mulching", "pruning", "weeding", "weed", "weeds", "herbicide",
    "kharif", "rabi", "zaid", "rotation", "intercropping", "nursery", "livestock", "tractor",
    # Technology / Remote Sensing / Radar
    "sar", "satellite", "radar", "sentinel", "sentinel-1", "sentinel-2", "stac",
    "backscatter", "dielectric", "polarization", "vv", "vh", "rvi", "ndvi", "ndwi",
    "copernicus", "remote sensing", "earth intelligence", "radar vegetation index",
    # Finance & Market
    "mandi", "msp", "subsidy", "subsidies", "scheme", "schemes", "pm-kisan", "pm kisan", "kcc",
    "pmfby", "pmksy", "smam", "crop insurance", "fasal bima", "bhav", "mandi price", "market rate",
    "soil health card", "shc", "gypsum", "lime", "tricyclazole", "propiconazole", "mancozeb",
    "ratua", "jhulsa", "jhonka", "sundi", "makkhi", "mahu", "chepa", "buwai", "katai", "kharch",
    "cost of cultivation", "fpo", "custom hiring", "frp", "heatwave", "loo",
}

DEVANAGARI_AGRI_TERMS = {
    "खेती", "किसान", "फसल", "खेत", "बीज", "गेहूं", "गेहूँ", "धान", "चावल", "कपास", "नरमा",
    "टमाटर", "आलू", "सरसों", "राई", "गन्ना", "मक्का", "सोयाबीन", "चना", "दाल", "सब्जी",
    "मिट्टी", "मृदा", "खाद", "उर्वरक", "यूरिया", "डीएपी", "पोटाश", "जिप्सम", "चूना", "जैविक", "जीवामृत",
    "रोग", "बीमारी", "रतुआ", "झुलसा", "ब्लास्ट", "झोंका", "कीट", "कीड़ा", "सुंडी", "माहू", "चेपा",
    "मक्खी", "पीली", "पीलापन", "दवा", "छिड़काव", "स्प्रे", "नीम",
    "सिंचाई", "टपक", "ड्रिप", "पानी", "बारिश", "मौसम", "पाला", "शीतलहर", "लू", "गर्मी",
    "बुवाई", "रोपाई", "कटाई", "पैदावार", "उपज", "मंडी", "भाव", "बीमा", "फसल बीमा",
    "पीएम किसान", "किसान सम्मान", "किसान क्रेडिट", "ऋण", "कर्ज", "यंत्र", "उपग्रह", "रडार", "बंजर",
}

CONVERSATIONAL_TOKENS = {
    "hi", "hello", "hey", "good morning", "good afternoon", "good evening",
    "namaste", "pranam", "ram ram", "kaise ho", "kaisa hai", "thank you",
    "thanks", "dhanyawad", "shukriya", "bye", "goodbye", "help", "who are you",
    "नमस्ते", "नमस्कार", "प्रणाम", "धन्यवाद", "शुक्रिया", "कैसे हो",
}

FOLLOWUP_PHRASES = [
    "what about", "how much", "what dosage", "how often", "when to", "is it safe",
    "can i", "tell me more", "what next", "why", "how to apply", "yes", "no",
    "okay", "ok", "sure", "and for", "which one", "explain", "kitna", "kab",
    "कितना", "कब", "कैसे", "और",
]


def _has_devanagari(text: str) -> bool:
    return bool(re.search(r"[\u0900-\u097f]", text))


def is_agricultural_or_conversational(cleaned_msg: str, chat_history: list) -> bool:
    """
    Evaluates whether the user's message is relevant to agriculture or is a valid
    turn in an ongoing conversational flow across English, Hindi (Devanagari), and Hinglish.
    Rejects out-of-scope queries (coding, trivia, entertainment, sports, crypto, politics).
    """
    # 1. Check for direct conversational greetings/closings
    for token in CONVERSATIONAL_TOKENS:
        if token.isascii():
            if re.search(rf"\b{re.escape(token)}\b", cleaned_msg):
                return True
        elif token in cleaned_msg:
            return True

    # 2. Check for English / Hinglish agricultural keywords
    for word in AGRICULTURAL_TERMS:
        if re.search(rf"\b{re.escape(word)}\b", cleaned_msg):
            return True

    # 3. Check for Devanagari Hindi agricultural keywords
    if _has_devanagari(cleaned_msg):
        for term in DEVANAGARI_AGRI_TERMS:
            if term in cleaned_msg:
                return True

    # 4. Check for multi-turn conversational follow-up if prior turns were agricultural
    if chat_history and len(chat_history) > 0:
        is_followup = any(cleaned_msg.startswith(p) or p in cleaned_msg for p in FOLLOWUP_PHRASES)
        if is_followup or len(cleaned_msg.split()) <= 4:
            recent_context = " ".join([m.get("content", "").lower() for m in chat_history[-4:]])
            for word in AGRICULTURAL_TERMS:
                if word in recent_context:
                    return True
            if _has_devanagari(recent_context):
                for term in DEVANAGARI_AGRI_TERMS:
                    if term in recent_context:
                        return True

    return False


def retrieve_rag_context(
    user_message: str,
    top_k: int = 3,
    crop_hint: Optional[str] = None,
    retriever_mode: str = "bm25",
) -> str:
    """
    Retrieves matching verified facts from knowledge_base.json using multilingual BM25
    (or legacy keyword mode for A/B benchmarking) and formats them with source citations.
    """
    if retriever_mode == "legacy":
        chunks, _ = retrieve_legacy_keyword(user_message)
    else:
        chunks, _ = get_default_retriever().retrieve(user_message, top_k=top_k, crop_hint=crop_hint)
    return format_rag_context(chunks)


def generate_advisor_response(
    user_message: str,
    chat_history: list,
    farmer_context: Optional[dict] = None,
    profile_state: Optional[str] = None,
    profile_name: Optional[str] = None,
    use_rag: bool = True,
    retriever_mode: str = "bm25",
    return_metadata: bool = False,
) -> Union[str, Tuple[str, Dict[str, Any]]]:
    """
    Generates precision agronomy recommendations based on user questions.
    Supports 2-way multi-turn conversation, multilingual (EN/HI/Hinglish) guardrails,
    source-traceable BM25 RAG, privacy-sanitized dynamic farm context, and SAR intelligence.
    """
    t0 = time.perf_counter()
    cleaned_msg = user_message.lower().strip()
    meta: Dict[str, Any] = {
        "guardrail_blocked": False,
        "use_rag": use_rag,
        "retriever_mode": retriever_mode,
        "retrieved_chunks": [],
        "retrieval_latency_ms": 0.0,
        "context_audit": {},
        "model_used": None,
        "source": "unknown",
        "latency_ms": 0.0,
    }

    def _finish(text: str) -> Union[str, Tuple[str, Dict[str, Any]]]:
        meta["latency_ms"] = round((time.perf_counter() - t0) * 1000.0, 2)
        return (text, meta) if return_metadata else text

    # 1. Relevance Guardrail check (English, Devanagari Hindi, Hinglish)
    if not is_agricultural_or_conversational(cleaned_msg, chat_history):
        meta["guardrail_blocked"] = True
        meta["source"] = "relevance_guardrail"
        if _has_devanagari(cleaned_msg):
            return _finish(
                "कृपया केवल खेती, फसल, मिट्टी, खाद, कीट प्रबंधन, सिंचाई, कृषि योजनाओं या मौसम से जुड़े प्रश्न पूछें। "
                "मैं आपका AgriNexus AI कृषि सलाहकार हूँ और आपकी खेती में मदद करने के लिए तैयार हूँ!"
            )
        is_hinglish = any(
            re.search(rf"\b{w}\b", cleaned_msg)
            for w in ["kya", "kaise", "hai", "mujhe", "batao", "kripya", "kaun", "kitna"]
        )
        if is_hinglish:
            return _finish(
                "Kripya kheti, fasal, mitti, keet prabandhan, sinchai ya mausam se jude sawal poochein. "
                "Main aapka AgriNexus Kheti Advisor hoon, jo aapki kheti aur fasal ki behtari ke liye tayyar hai!"
            )
        return _finish(
            "Please provide relevant information or questions regarding agriculture, crop health, "
            "soil management, irrigation, livestock, weather advisories, or farm operations. "
            "I am your specialized AgriNexus AI Agronomy Advisor, dedicated to helping you optimize your farm operations and crop yields!"
        )

    # 2. Build privacy-safe, provenance-tagged, freshness-checked, relevance-filtered context
    is_demo = bool((farmer_context or {}).get("is_demo_account", False))
    context_block, context_audit = build_sanitized_farm_context(
        user_message=user_message,
        farmer_context=farmer_context,
        profile_state=profile_state,
        profile_name=profile_name,
        is_demo_account=is_demo,
    )
    meta["context_audit"] = context_audit

    # Infer primary crop hint from farm context for BM25 crop boosting
    crop_hint = None
    if farmer_context and isinstance(farmer_context.get("farms"), list) and farmer_context["farms"]:
        crop_hint = farmer_context["farms"][0].get("crop") or farmer_context["farms"][0].get("current_crop")

    # 3. Retrieve verified RAG facts
    rag_block = ""
    if use_rag:
        if retriever_mode == "legacy":
            chunks, ret_ms = retrieve_legacy_keyword(user_message)
        else:
            chunks, ret_ms = get_default_retriever().retrieve(user_message, top_k=3, crop_hint=crop_hint)
        meta["retrieved_chunks"] = [
            {"kb_id": c["kb_id"], "score": c["score"], "source_name": c.get("source_name", "")}
            for c in chunks
        ]
        meta["retrieval_latency_ms"] = ret_ms
        rag_block = format_rag_context(chunks)

    rag_injection = f"\n=== VERIFIED AGRICULTURAL FACTS (RAG Context) ===\n{rag_block}\n" if rag_block else ""

    # 4. Execute real Gemini query if available
    if GENAI_AVAILABLE:
        try:
            resolved_model = resolve_gemini_model()
            meta["model_used"] = resolved_model
            model = genai.GenerativeModel(resolved_model)

            # Deduplicate: exclude trailing history entry if it equals current user_message
            clean_history = list(chat_history or [])
            if clean_history and clean_history[-1].get("sender") == "user" and clean_history[-1].get("content", "").strip() == user_message.strip():
                clean_history = clean_history[:-1]

            formatted_history = []
            for msg in clean_history[-10:]:
                role = "user" if msg["sender"] == "user" else "model"
                formatted_history.append({
                    "role": role,
                    "parts": [msg["content"]],
                })

            chat = model.start_chat(history=formatted_history)

            system_instruction = (
                "You are AgriNexus AI, an evidence-grounded precision agronomy advisor assisting Indian farmers.\n\n"
                "=== CORE SYSTEM DIRECTIVES ===\n"
                "1. STRICT RELEVANCE GUARDRAIL: Answer ONLY questions related to agriculture, crops, soil, irrigation, "
                "pest/disease management, agricultural schemes/economics, remote sensing, or weather. Refuse off-topic queries politely.\n"
                "2. FACTUAL GROUNDING & UNSUPPORTED-CLAIM PREVENTION:\n"
                "   - Prioritize dosages, thresholds, and scheme rules from VERIFIED AGRICULTURAL FACTS below when provided, and name the source (e.g., ICAR-IIWBR, Soil Health Card, PMFBY, CACP).\n"
                "   - NEVER fabricate farm measurements, lab N/P/K values, guaranteed yield percentages, or unverified chemical dosages.\n"
                "   - Clearly distinguish [OBSERVED] farm data, [ESTIMATED] model outputs, [SIMULATED / DEMO] records, and [UNAVAILABLE] data. Flag stale records when present.\n"
                "3. TWO-WAY CONVERSATIONAL CONTINUITY: Maintain context across turns for follow-ups.\n"
                "4. SAR RADAR & SATELLITE INTELLIGENCE: Explain Sentinel-1 C-band SAR (cloud-penetrating VV moisture proxy, VH/RVI biomass proxy) accurately as indirect proxies requiring field confirmation.\n"
                "5. MULTILINGUAL CONSISTENCY: Reply in the EXACT language and script of the user's message — "
                "English for English, Devanagari Hindi (हिन्दी) for Devanagari Hindi, and Romanized Hinglish for Hinglish. "
                "CRITICAL FOR HINGLISH: When the user writes in Romanized Hinglish (Latin alphabet Hindi such as 'kaise', 'kab', 'kitna'), "
                "write your ENTIRE response strictly in Romanized Latin script ONLY — NEVER insert any Devanagari Unicode characters.\n\n"
                "=== SANITIZED FARMER & SATELLITE CONTEXT ===\n"
                f"{context_block}\n"
                f"{rag_injection}\n"
            )
            response = chat.send_message(system_instruction + "\n\nUser Message: " + user_message)
            meta["source"] = "gemini_advisor"
            return _finish(response.text)
        except Exception as ex:
            logger.error(f"Gemini API inference failed: {ex}. Falling back to context-aware rule engine.")

    meta["source"] = "deterministic_fallback"

    # 5. Context-Aware Fallback RAG Engine
    name_str = f" {profile_name}" if profile_name else ""
    state_str = f" in {profile_state}" if profile_state else ""

    # 5a. Greetings & pleasantries (only if purely conversational without an agricultural question)
    greetings_en = ["hi", "hello", "good morning", "hey", "good afternoon", "good evening"]
    greetings_hi = ["kaise ho", "kaisa hai", "namaste", "pranam", "ram ram"]
    thanks = ["thank you", "thanks", "dhanyawad", "shukriya"]

    is_pure_greeting = len(cleaned_msg.split()) <= 6 and not any(
        re.search(rf"\b{re.escape(k)}\b", cleaned_msg)
        for k in ["aphid", "pest", "drip", "yellow", "fertilizer", "soil", "crop", "wheat", "rice", "tomato", "cotton", "potato", "mustard", "sar", "radar", "blight", "rust"]
    )

    if is_pure_greeting:
        if any(re.search(rf"\b{re.escape(g)}\b", cleaned_msg) for g in greetings_en):
            return _finish(
                f"Hello{name_str}! I hope you are having a great day on the farm{state_str}. "
                "How can I assist you with your crops, soil health, irrigation, or satellite radar monitoring today?"
            )
        elif any(re.search(rf"\b{re.escape(g)}\b", cleaned_msg) for g in greetings_hi):
            return _finish(
                f"Namaste{name_str}! Main bilkul theek hoon. Aap batayein, khet par sab kaisa chal raha hai? "
                "Aaj kis crop, mitti, ya fertilizer me help chahiye?"
            )
        elif any(re.search(rf"\b{re.escape(t)}\b", cleaned_msg) for t in thanks):
            return _finish(
                f"You're very welcome{name_str}! I am always here to assist you with "
                "crop health, disease treatments, SAR radar analysis, or fertilizers. Let me know whenever you need guidance!"
            )

    # 5b. SAR Radar Intelligence with live telemetry context fallback
    if any(k in cleaned_msg for k in ["sar", "radar", "satellite", "sentinel", "microwave", "backscatter", "rvi"]):
        sar_facts = (KNOWLEDGE_BASE.get("sar_radar") or {}).get("facts", {})
        radar_report = ""
        if farmer_context and farmer_context.get("sar_intelligence"):
            latest_sar = farmer_context["sar_intelligence"][0]
            fname = latest_sar.get("field_name") or "Your Farm"
            radar_report = (
                f"\n\n**Latest Sentinel-1 Radar Scan for {fname}:**\n"
                f"- Observation Date: {latest_sar.get('date', 'Recent')}\n"
                f"- VV Backscatter: {latest_sar.get('vv')} dB (Soil Dielectric / Moisture Proxy)\n"
                f"- VH Backscatter: {latest_sar.get('vh')} dB (Canopy Volume Scattering)\n"
                f"- Radar Vegetation Index (RVI): {latest_sar.get('rvi', 'N/A')}\n"
                f"- Current Evaluation: {latest_sar.get('condition', 'Calibrated')}"
            )
        return _finish(
            "### Sentinel-1 SAR Earth Intelligence\n\n"
            f"- **Concept:** {sar_facts.get('concept', 'C-band active microwave radar penetrates clouds.')}\n"
            f"- **Soil Moisture Proxy (VV):** {sar_facts.get('soil_moisture_vv', 'Tracks surface dielectric/moisture.')}\n"
            f"- **Canopy Biomass (VH/RVI):** {sar_facts.get('canopy_biomass_vh', 'Tracks canopy volume scattering.')}"
            f"{radar_report}"
        )

    # 5c. RAG-grounded deterministic fallback (always source-attributed, never None)
    fallback_chunks, _ = get_default_retriever().retrieve(user_message, top_k=2, crop_hint=crop_hint)
    if fallback_chunks:
        sections = []
        for ch in fallback_chunks:
            src = ch.get("source_name") or "AgriNexus Curated KB"
            sections.append(f"### {ch['title']}\n*Source: {src}*\n\n{ch['text']}")
        return _finish("\n\n".join(sections))

    # 5n. Intelligent Fallback asking for details
    return _finish(
        f"I hear you, {profile_name or 'Farmer'}. To tailor the most effective agronomy advice, "
        "could you let me know:\n"
        "- Which crop you are currently growing or planning?\n"
        "- What symptoms, soil conditions, or irrigation patterns you are observing?\n"
        "Feel free to ask in English, Hindi, or Hinglish!"
    )
