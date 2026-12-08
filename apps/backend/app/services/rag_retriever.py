"""
AgriNexus AI - Multilingual Agricultural RAG Retriever
Implements lightweight, zero-heavy-dependency Okapi BM25 retrieval with
English, Hindi (Devanagari), and Hinglish (Romanized Hindi) query normalization,
plus the legacy substring retriever for controlled before-vs-after evaluation.
"""

from __future__ import annotations

import json
import logging
import math
import re
import time
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

# Cross-lingual agricultural normalization map (Hindi Devanagari + Hinglish -> canonical English terms)
MULTILINGUAL_TERM_MAP: Dict[str, List[str]] = {
    # Crops
    "गेहूं": ["wheat", "rabi"],
    "गेहूँ": ["wheat", "rabi"],
    "gehun": ["wheat", "rabi"],
    "gehu": ["wheat", "rabi"],
    "धान": ["rice", "paddy", "kharif"],
    "चावल": ["rice", "paddy"],
    "dhan": ["rice", "paddy", "kharif"],
    "chawal": ["rice", "paddy"],
    "कपास": ["cotton"],
    "नरमा": ["cotton"],
    "kapas": ["cotton"],
    "narma": ["cotton"],
    "टमाटर": ["tomato"],
    "tamatar": ["tomato"],
    "आलू": ["potato"],
    "aloo": ["potato"],
    "alu": ["potato"],
    "सरसों": ["mustard", "rapeseed"],
    "राई": ["mustard", "rapeseed"],
    "sarson": ["mustard", "rapeseed"],
    "गन्ना": ["sugarcane"],
    "ganna": ["sugarcane"],
    "मक्का": ["maize", "corn"],
    "भुट्टा": ["maize", "corn"],
    "makka": ["maize", "corn"],
    "सोयाबीन": ["soybean"],
    "soyabean": ["soybean"],
    "चना": ["chickpea", "gram", "pulses"],
    "दाल": ["pulses", "chickpea"],
    "chana": ["chickpea", "gram", "pulses"],
    # Diseases & Pests
    "रतुआ": ["rust", "yellow", "stripe"],
    "पीला रतुआ": ["yellow", "rust", "stripe", "wheat"],
    "ratua": ["rust", "yellow"],
    "peela": ["yellow", "chlorosis"],
    "pila": ["yellow", "chlorosis"],
    "पीली": ["yellow", "chlorosis", "leaves"],
    "पीलापन": ["yellow", "chlorosis", "leaves"],
    "झुलसा": ["blight", "early", "late"],
    "jhulsa": ["blight", "early", "late"],
    "झोंका": ["blast", "rice"],
    "ब्लास्ट": ["blast", "rice"],
    "jhonka": ["blast", "rice"],
    "सुंडी": ["bollworm", "borer", "pest"],
    "गुलाबी सुंडी": ["pink", "bollworm", "cotton"],
    "sundi": ["bollworm", "borer", "pest"],
    "सफेद मक्खी": ["whitefly", "cotton"],
    "makkhi": ["whitefly", "pest"],
    "कीट": ["pest", "ipm", "insecticide"],
    "कीड़ा": ["pest", "ipm", "insecticide"],
    "keeda": ["pest", "ipm"],
    "keet": ["pest", "ipm"],
    "माहू": ["aphid", "pest", "mustard"],
    "चेपा": ["aphid", "pest", "mustard"],
    "mahu": ["aphid", "pest"],
    "chepa": ["aphid", "pest"],
    # Soil, Fertilizer & Water
    "मिट्टी": ["soil"],
    "मृदा": ["soil", "soil_health_card"],
    "mitti": ["soil"],
    "जांच": ["test", "testing", "soil_health_card"],
    "परीक्षण": ["test", "testing", "soil_health_card"],
    "jaanch": ["test", "testing", "soil_health_card"],
    "खाद": ["fertilizer", "urea", "dap", "npk"],
    "उर्वरक": ["fertilizer", "urea", "dap", "npk"],
    "khad": ["fertilizer", "urea", "dap"],
    "यूरिया": ["urea", "nitrogen", "fertilizer"],
    "डीएपी": ["dap", "phosphorus", "fertilizer"],
    "पोटाश": ["potash", "mop", "potassium", "fertilizer"],
    "जिप्सम": ["gypsum", "alkaline", "ph"],
    "चूना": ["lime", "acidic", "ph"],
    "क्षारीय": ["alkaline", "sodic", "ph"],
    "अम्लीय": ["acidic", "ph"],
    "सिंचाई": ["irrigation", "drip"],
    "टपक": ["drip", "irrigation", "pmksy"],
    "sinchai": ["irrigation", "drip"],
    # Weather & Organic
    "पाला": ["frost", "cold"],
    "शीतलहर": ["frost", "cold"],
    "pala": ["frost", "cold"],
    "लू": ["heatwave", "heat"],
    "गर्मी": ["heatwave", "heat"],
    "जैविक": ["organic", "vermicompost", "fym"],
    "जीवामृत": ["jeevamrit", "organic"],
    "jaivik": ["organic"],
    # Schemes & Market
    "बीमा": ["pmfby", "insurance", "premium"],
    "फसल बीमा": ["pmfby", "insurance", "premium"],
    "bima": ["pmfby", "insurance"],
    "किसान सम्मान": ["pm-kisan", "6000", "installment"],
    "पीएम किसान": ["pm-kisan", "6000", "installment"],
    "ऋण": ["kcc", "credit", "loan", "interest"],
    "कर्ज": ["kcc", "credit", "loan", "interest"],
    "karz": ["kcc", "credit", "loan"],
    "यंत्र": ["smam", "mechanization", "machinery"],
    "मंडी": ["msp", "mandi", "cacp"],
    "न्यूनतम समर्थन मूल्य": ["msp", "cacp"],
    "उपग्रह": ["satellite", "sar", "sentinel"],
    "रडार": ["sar", "radar", "sentinel-1"],
    "बंजर": ["barren", "sentinel-2", "ndvi"],
}

STOPWORDS = {
    "the", "is", "are", "was", "were", "be", "been", "to", "of", "in", "on", "for",
    "a", "an", "and", "or", "with", "at", "by", "from", "how", "what", "when", "where",
    "which", "who", "why", "can", "should", "do", "does", "my", "me", "i", "we", "you",
    "it", "this", "that", "about", "tell", "give", "please", "best", "good",
    # Hindi/Hinglish functional words
    "kya", "kaise", "kab", "hai", "hain", "ho", "ka", "ki", "ke", "ko", "mein", "me",
    "se", "par", "aur", "ya", "liye", "kare", "karein", "karna", "batao", "bataye",
    "mera", "meri", "mere", "apni", "apne", "mujhe", "chahiye", "kitna", "kitni",
    "क्या", "कैसे", "कब", "है", "हैं", "का", "की", "के", "को", "में", "से", "पर",
    "और", "या", "लिए", "करें", "बताएं", "मेरा", "मेरी", "मुझे", "चाहिए", "कितना",
}


def load_knowledge_base(kb_path: Optional[Path] = None) -> Dict[str, Any]:
    path = kb_path or (Path(__file__).parent / "knowledge_base.json")
    if not path.exists():
        logger.warning("knowledge_base.json not found at %s", path)
        return {}
    with open(path, "r", encoding="utf-8") as f:
        raw = json.load(f)
    return {k: v for k, v in raw.items() if not k.startswith("_")}


def _tokenize_multilingual(text: str) -> List[str]:
    """Tokenize English, Hinglish, and Devanagari text and expand cross-lingual agricultural aliases."""
    lowered = text.lower().strip()
    tokens: List[str] = []

    # Phrase-level multi-word alias expansion first
    for phrase, mapped in MULTILINGUAL_TERM_MAP.items():
        if " " in phrase and phrase in lowered:
            tokens.extend(mapped)

    # Word tokenization supporting ASCII + Devanagari Unicode block (\u0900-\u097f)
    raw_words = re.findall(r"[a-z0-9\-]+|[\u0900-\u097f]+", lowered)
    for w in raw_words:
        if len(w) <= 1 and w not in ("n", "p", "k"):
            continue
        if w in MULTILINGUAL_TERM_MAP:
            tokens.extend(MULTILINGUAL_TERM_MAP[w])
        if w not in STOPWORDS:
            tokens.append(w)
            # Light English plural stemming (e.g., aphids -> aphid, blights -> blight)
            if len(w) > 4 and w.isascii() and w.endswith("s") and not w.endswith("ss"):
                tokens.append(w[:-1])
    return tokens


def _entry_to_text(kb_id: str, entry: Dict[str, Any]) -> str:
    if isinstance(entry, dict) and "facts" in entry:
        facts = entry["facts"]
        if isinstance(facts, dict):
            return " | ".join(f"{k}: {v}" for k, v in facts.items())
        return str(facts)
    if isinstance(entry, dict):
        return " | ".join(f"{k}: {v}" for k, v in entry.items())
    return str(entry)


class BM25Retriever:
    """Lightweight, deterministic Okapi BM25 retriever over knowledge_base.json."""

    def __init__(self, kb: Optional[Dict[str, Any]] = None, k1: float = 1.5, b: float = 0.75):
        self.kb = kb if kb is not None else load_knowledge_base()
        self.k1 = k1
        self.b = b
        self.doc_ids: List[str] = []
        self.doc_tokens: List[List[str]] = []
        self.doc_tfs: List[Counter] = []
        self.df: Counter = Counter()
        self.avgdl: float = 1.0
        self._build_index()

    def _build_index(self) -> None:
        self.doc_ids = []
        self.doc_tokens = []
        self.doc_tfs = []
        self.df = Counter()

        for kb_id, entry in self.kb.items():
            parts: List[str] = [kb_id.replace("_", " ")]
            if isinstance(entry, dict):
                # Boost title, crops, and keywords by repeating them cleanly in the index representation
                title = str(entry.get("title", ""))
                crops = " ".join(entry.get("crops", []))
                kw_en = " ".join(entry.get("keywords_en", []))
                kw_hi = " ".join(entry.get("keywords_hi", []))
                topic = str(entry.get("topic", "")).replace("_", " ")
                facts_txt = _entry_to_text(kb_id, entry)
                parts.extend([title, title, crops, crops, kw_en, kw_en, kw_hi, kw_hi, topic, facts_txt])
            else:
                parts.append(str(entry))

            tokens = _tokenize_multilingual(" ".join(parts))
            tf = Counter(tokens)
            self.doc_ids.append(kb_id)
            self.doc_tokens.append(tokens)
            self.doc_tfs.append(tf)
            for term in tf:
                self.df[term] += 1

        total_len = sum(len(t) for t in self.doc_tokens)
        self.avgdl = (total_len / len(self.doc_tokens)) if self.doc_tokens else 1.0

    def _idf(self, term: str) -> float:
        n_docs = len(self.doc_ids)
        df = self.df.get(term, 0)
        return math.log(1.0 + (n_docs - df + 0.5) / (df + 0.5))

    def retrieve(
        self,
        query: str,
        top_k: int = 3,
        min_score: float = 1.2,
        crop_hint: Optional[str] = None,
    ) -> Tuple[List[Dict[str, Any]], float]:
        """Return (ranked_chunks, latency_ms)."""
        t0 = time.perf_counter()
        q_tokens = _tokenize_multilingual(query)
        if not q_tokens or not self.doc_ids:
            return [], round((time.perf_counter() - t0) * 1000.0, 3)

        q_counts = Counter(q_tokens)
        scored: List[Tuple[float, int]] = []
        norm_crop = (crop_hint or "").strip().lower()

        for idx, kb_id in enumerate(self.doc_ids):
            tf_map = self.doc_tfs[idx]
            dl = len(self.doc_tokens[idx])
            score = 0.0
            for term, q_freq in q_counts.items():
                tf = tf_map.get(term, 0)
                if tf == 0:
                    continue
                idf = self._idf(term)
                denom = tf + self.k1 * (1.0 - self.b + self.b * (dl / self.avgdl))
                score += idf * ((tf * (self.k1 + 1.0)) / denom) * (1.0 + 0.15 * min(q_freq - 1, 2))

            if norm_crop and score > 0:
                entry_crops = [c.lower() for c in self.kb[kb_id].get("crops", [])] if isinstance(self.kb[kb_id], dict) else []
                if norm_crop in entry_crops:
                    score *= 1.15

            if score >= min_score:
                scored.append((score, idx))

        scored.sort(key=lambda x: x[0], reverse=True)
        chunks: List[Dict[str, Any]] = []
        for score, idx in scored[:top_k]:
            kb_id = self.doc_ids[idx]
            entry = self.kb[kb_id]
            chunks.append({
                "kb_id": kb_id,
                "score": round(score, 4),
                "title": entry.get("title", kb_id.upper()) if isinstance(entry, dict) else kb_id.upper(),
                "topic": entry.get("topic", "general") if isinstance(entry, dict) else "general",
                "crops": entry.get("crops", []) if isinstance(entry, dict) else [],
                "geography": entry.get("geography", "All-India") if isinstance(entry, dict) else "All-India",
                "source_name": entry.get("source_name", "AgriNexus Curated KB") if isinstance(entry, dict) else "AgriNexus Curated KB",
                "source_url": entry.get("source_url", "") if isinstance(entry, dict) else "",
                "verified_date": entry.get("verified_date", "") if isinstance(entry, dict) else "",
                "text": _entry_to_text(kb_id, entry),
            })

        latency_ms = round((time.perf_counter() - t0) * 1000.0, 3)
        return chunks, latency_ms


# Legacy keyword map preserved for exact baseline A/B evaluation
LEGACY_KEYWORD_MAP = {
    "tomato": "tomato", "cotton": "cotton", "wheat": "wheat", "rice": "rice",
    "potato": "potato", "mustard": "mustard", "sarson": "mustard",
    "sugarcane": "sugarcane", "ganna": "sugarcane", "blight": "blight",
    "rust": "wheat_yellow_rust", "yellow": "yellow_leaves", "chlorosis": "yellow_leaves",
    "peeli": "yellow_leaves", "pest": "pest_control", "aphid": "pest_control",
    "keeda": "pest_control", "borer": "pest_control", "drip": "drip_irrigation",
    "irrigation": "drip_irrigation", "sinchai": "drip_irrigation",
    "organic": "organic_farming", "jeevamrit": "organic_farming",
    "jaivik": "organic_farming", "frost": "frost_protection", "pala": "frost_protection",
    "soil test": "soil_health_card", "sar": "sar_radar", "radar": "sar_radar",
    "satellite": "sar_radar", "sentinel": "sar_radar", "fertilizer": "fertilizer",
    "urea": "fertilizer", "dap": "fertilizer", "potash": "fertilizer",
    "khad": "fertilizer", "ph": "soil_ph",
}


def retrieve_legacy_keyword(query: str, kb: Optional[Dict[str, Any]] = None) -> Tuple[List[Dict[str, Any]], float]:
    """Reproduces the original substring keyword retriever for baseline comparison."""
    t0 = time.perf_counter()
    active_kb = kb if kb is not None else load_knowledge_base()
    cleaned = query.lower()
    matched = []
    seen = set()
    for term, kb_key in LEGACY_KEYWORD_MAP.items():
        if term in cleaned and kb_key in active_kb and kb_key not in seen:
            seen.add(kb_key)
            entry = active_kb[kb_key]
            matched.append({
                "kb_id": kb_key,
                "score": 1.0,
                "title": entry.get("title", kb_key.upper()) if isinstance(entry, dict) else kb_key.upper(),
                "source_name": entry.get("source_name", "") if isinstance(entry, dict) else "",
                "source_url": entry.get("source_url", "") if isinstance(entry, dict) else "",
                "verified_date": entry.get("verified_date", "") if isinstance(entry, dict) else "",
                "text": _entry_to_text(kb_id=kb_key, entry=entry),
            })
    return matched, round((time.perf_counter() - t0) * 1000.0, 3)


_DEFAULT_RETRIEVER: Optional[BM25Retriever] = None


def get_default_retriever() -> BM25Retriever:
    global _DEFAULT_RETRIEVER
    if _DEFAULT_RETRIEVER is None:
        _DEFAULT_RETRIEVER = BM25Retriever()
    return _DEFAULT_RETRIEVER


def format_rag_context(chunks: List[Dict[str, Any]]) -> str:
    """Format retrieved chunks with explicit source citations for LLM prompt injection."""
    if not chunks:
        return ""
    lines = []
    for c in chunks:
        src = c.get("source_name") or "Authoritative Agricultural Reference"
        url = f" ({c['source_url']})" if c.get("source_url") else ""
        ver = f", verified {c['verified_date']}" if c.get("verified_date") else ""
        lines.append(
            f"[Verified Reference: {c['title']} | Source: {src}{url}{ver} | Score: {c['score']}]: {c['text']}"
        )
    return "\n".join(lines)
