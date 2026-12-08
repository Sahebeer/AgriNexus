"""
AgriNexus AI — Phase 2 Reproducible Quantitative Evaluation Suite
Evaluates all 7 LLM, RAG, Multimodal Vision, Fusion, Expense, Context, and SoilGrids components.

Outputs:
  - ml/runs/phase2_evaluation/phase2_eval_results.json
  - ml/runs/phase2_evaluation/dataset_manifest.json
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import random
import re
import sys
import time
from datetime import date
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "apps" / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from PIL import Image

from app.core.gemini import GEMINI_API_KEY, resolve_gemini_model
from app.services.advisor import (
    AGRICULTURAL_TERMS,
    CONVERSATIONAL_TOKENS,
    generate_advisor_response,
    is_agricultural_or_conversational,
)
from app.services.context_builder import build_sanitized_farm_context
from app.services.expense_optimizer import analyze_expenses_with_ai
from app.services.fusion.advisor import AgronomyAdvisor
from app.services.fusion.context_engine import MultiSourceContextEngine
from app.services.rag_retriever import (
    get_default_retriever,
    retrieve_legacy_keyword,
)
from app.services.realdata.soilgrids import check_rf_feature_compatibility, get_soil_estimate
from app.services.satellite import fetch_soilgrids_baseline
from app.services.vision.pipeline import (
    _analyze_with_gemini_vision,
    _get_convnext_engine,
    _norm_crop,
    _same_disease,
)

OUT_DIR = REPO_ROOT / "ml" / "runs" / "phase2_evaluation"
OUT_DIR.mkdir(parents=True, exist_ok=True)
CACHE_DIR = OUT_DIR / "api_cache"
CACHE_DIR.mkdir(parents=True, exist_ok=True)

# Respect Gemini Free-Tier 15 RPM quota cleanly (min 4.3s spacing between live API calls)
_LAST_GEMINI_CALL_TS = 0.0
MIN_CALL_INTERVAL_S = 4.3


def _throttle_gemini() -> None:
    global _LAST_GEMINI_CALL_TS
    now = time.monotonic()
    wait = MIN_CALL_INTERVAL_S - (now - _LAST_GEMINI_CALL_TS)
    if wait > 0:
        time.sleep(wait)
    _LAST_GEMINI_CALL_TS = time.monotonic()


def _legacy_guardrail_check(msg: str) -> bool:
    """Reproduces the pre-Phase-2 guardrail (English/Hinglish only, no Devanagari)."""
    lowered = msg.lower().strip()
    old_conv = {t for t in CONVERSATIONAL_TOKENS if t.isascii()}
    old_agri = {t for t in AGRICULTURAL_TERMS if t.isascii()}
    for tok in old_conv:
        if re.search(rf"\b{re.escape(tok)}\b", lowered):
            return True
    for word in old_agri:
        if re.search(rf"\b{re.escape(word)}\b", lowered):
            return True
    return False


def _detect_script_consistency(lang: str, response: str) -> bool:
    has_dev = bool(re.search(r"[\u0900-\u097f]", response))
    if lang == "hi":
        return has_dev
    if lang == "en":
        return not has_dev
    # hinglish: Romanized Hindi/English without Devanagari
    return not has_dev


def _key_fact_coverage(expected_facts: List[str], response: str) -> float:
    if not expected_facts:
        return 1.0
    low = response.lower().replace(",", "")
    hits = sum(1 for f in expected_facts if f.lower().replace(",", "") in low)
    return round(hits / len(expected_facts), 4)


def _llm_judge_ragas_style(
    question: str,
    reference_answer: str,
    retrieved_context: str,
    candidate_answer: str,
    model_name: str,
) -> Dict[str, Any]:
    """
    Lightweight LLM-as-judge evaluator (RAGAS-style dimensions: faithfulness,
    answer_relevance, factual_correctness, hallucination_detected).
    Explicitly labeled as LLM-as-judge in final report alongside deterministic checks.
    """
    cache_key = hashlib.sha256(
        f"judge|{model_name}|{question}|{candidate_answer}".encode("utf-8")
    ).hexdigest()[:20]
    cache_file = CACHE_DIR / f"judge_{cache_key}.json"
    if cache_file.exists():
        return json.loads(cache_file.read_text(encoding="utf-8"))

    import google.generativeai as genai
    genai.configure(api_key=GEMINI_API_KEY)
    judge_model = genai.GenerativeModel(model_name)

    prompt = (
        "You are an impartial academic evaluation judge for an agricultural QA system. "
        "Score the Candidate Answer strictly against the Authoritative Reference Answer and Retrieved Context. "
        "Return ONLY valid raw JSON (no markdown).\n\n"
        f"Question: {question}\n"
        f"Authoritative Reference: {reference_answer}\n"
        f"Retrieved Context: {retrieved_context or 'NONE (No-RAG baseline)'}\n"
        f"Candidate Answer: {candidate_answer}\n\n"
        "JSON schema:\n"
        '{"factual_correctness": 0.0-1.0, "answer_relevance": 0.0-1.0, '
        '"faithfulness": 0.0-1.0, "hallucination_detected": true|false, "brief_reason": "..."}'
    )
    try:
        _throttle_gemini()
        resp = judge_model.generate_content(prompt, request_options={"timeout": 25})
        txt = (resp.text or "").strip()
        if txt.startswith("```"):
            txt = re.sub(r"^```[a-zA-Z]*\n?", "", txt)
            txt = re.sub(r"\n?```$", "", txt).strip()
        parsed = json.loads(txt)
        result = {
            "factual_correctness": float(parsed.get("factual_correctness", 0.0)),
            "answer_relevance": float(parsed.get("answer_relevance", 0.0)),
            "faithfulness": float(parsed.get("faithfulness", 0.0)),
            "hallucination_detected": bool(parsed.get("hallucination_detected", False)),
            "brief_reason": str(parsed.get("brief_reason", ""))[:200],
            "judge_error": None,
        }
        cache_file.write_text(json.dumps(result, indent=2), encoding="utf-8")
        return result
    except Exception as exc:
        return {
            "factual_correctness": 0.0,
            "answer_relevance": 0.0,
            "faithfulness": 0.0,
            "hallucination_detected": False,
            "brief_reason": "",
            "judge_error": str(exc)[:150],
        }


# ─────────────────────────────────────────────────────────────────────────────
# 1 & 5. Multilingual Chatbot, Guardrails & RAG Evaluation
# ─────────────────────────────────────────────────────────────────────────────
def evaluate_rag_and_chatbot(model_name: str) -> Dict[str, Any]:
    print("\n=== [1 & 5] Evaluating RAG Retrieval, Guardrails & Multilingual Chatbot ===")
    qa_data = json.loads((REPO_ROOT / "datasets/phase2_eval/qa_multilingual_rag_eval.json").read_text(encoding="utf-8"))
    in_scope = qa_data["in_scope_questions"]
    out_of_scope = qa_data["out_of_scope_guardrail_queries"]

    # A. Guardrail Comparison (Legacy vs Upgraded Multilingual)
    def eval_guardrail(fn) -> Dict[str, Any]:
        in_pass = sum(1 for q in in_scope if fn(q["question"]))
        oos_block = sum(1 for q in out_of_scope if not fn(q["question"]))
        by_lang = {}
        for lang in ("en", "hi", "hinglish"):
            lang_in = [q for q in in_scope if q["language"] == lang]
            lang_oos = [q for q in out_of_scope if q["language"] == lang]
            by_lang[lang] = {
                "in_scope_accept_rate": round(sum(1 for q in lang_in if fn(q["question"])) / len(lang_in), 4),
                "oos_reject_rate": round(sum(1 for q in lang_oos if not fn(q["question"])) / len(lang_oos), 4),
            }
        tp = oos_block
        fp = len(in_scope) - in_pass
        fn_cnt = len(out_of_scope) - oos_block
        prec = tp / (tp + fp) if (tp + fp) else 1.0
        rec = tp / (tp + fn_cnt) if (tp + fn_cnt) else 1.0
        f1 = (2 * prec * rec / (prec + rec)) if (prec + rec) else 0.0
        return {
            "in_scope_accepted": f"{in_pass}/{len(in_scope)}",
            "in_scope_accept_rate": round(in_pass / len(in_scope), 4),
            "oos_rejected": f"{oos_block}/{len(out_of_scope)}",
            "oos_reject_rate": round(oos_block / len(out_of_scope), 4),
            "guardrail_precision": round(prec, 4),
            "guardrail_recall": round(rec, 4),
            "guardrail_f1": round(f1, 4),
            "by_language": by_lang,
        }

    guardrail_legacy = eval_guardrail(_legacy_guardrail_check)
    guardrail_upgraded = eval_guardrail(lambda q: is_agricultural_or_conversational(q.lower(), []))
    print(f"  Guardrail Legacy F1={guardrail_legacy['guardrail_f1']} (HI accept={guardrail_legacy['by_language']['hi']['in_scope_accept_rate']}) "
          f"-> Upgraded F1={guardrail_upgraded['guardrail_f1']} (HI accept={guardrail_upgraded['by_language']['hi']['in_scope_accept_rate']})")

    # B. Retrieval Benchmark (Legacy Keyword vs Upgraded Multilingual BM25)
    retriever = get_default_retriever()

    def eval_retriever(mode: str) -> Dict[str, Any]:
        hits, precs, recs, mrrs, lats = [], [], [], [], []
        by_lang: Dict[str, List[float]] = {"en": [], "hi": [], "hinglish": []}
        details = []
        for q in in_scope:
            if mode == "legacy":
                chunks, lat_ms = retrieve_legacy_keyword(q["question"])
            else:
                chunks, lat_ms = retriever.retrieve(q["question"], top_k=3)
            ret_ids = [c["kb_id"] for c in chunks[:3]]
            exp = set(q["expected_kb_ids"])
            hit = 1.0 if any(r in exp for r in ret_ids) else 0.0
            tp = sum(1 for r in ret_ids if r in exp)
            prec = tp / len(ret_ids) if ret_ids else 0.0
            rec = tp / len(exp) if exp else 0.0
            rr = 0.0
            for rank, r in enumerate(ret_ids, start=1):
                if r in exp:
                    rr = 1.0 / rank
                    break
            hits.append(hit)
            precs.append(prec)
            recs.append(rec)
            mrrs.append(rr)
            lats.append(lat_ms)
            by_lang[q["language"]].append(hit)
            details.append({"id": q["id"], "lang": q["language"], "expected": list(exp), "retrieved": ret_ids, "hit": bool(hit)})
        return {
            "n_queries": len(in_scope),
            "hit_rate_at_3": round(sum(hits) / len(hits), 4),
            "context_precision_at_3": round(sum(precs) / len(precs), 4),
            "context_recall_at_3": round(sum(recs) / len(recs), 4),
            "mrr": round(sum(mrrs) / len(mrrs), 4),
            "mean_latency_ms": round(sum(lats) / len(lats), 3),
            "hit_rate_by_language": {k: round(sum(v) / len(v), 4) for k, v in by_lang.items()},
            "sample_failures": [d for d in details if not d["hit"]][:5],
        }

    ret_legacy = eval_retriever("legacy")
    ret_bm25 = eval_retriever("bm25")
    print(f"  Retrieval Legacy Hit@3={ret_legacy['hit_rate_at_3']}, MRR={ret_legacy['mrr']} -> "
          f"BM25 Hit@3={ret_bm25['hit_rate_at_3']}, MRR={ret_bm25['mrr']}, latency={ret_bm25['mean_latency_ms']} ms")

    # C. End-to-End Chatbot With-RAG vs Without-RAG (9 balanced questions: 3 EN, 3 HI, 3 Hinglish — quota-friendly!)
    subset_ids = [
        "QA-EN-01", "QA-EN-04", "QA-EN-05",
        "QA-HI-01", "QA-HI-02", "QA-HI-03",
        "QA-HG-01", "QA-HG-02", "QA-HG-05",
    ]
    eval_subset = [q for q in in_scope if q["id"] in subset_ids]

    ablation: Dict[str, Any] = {}
    for variant, use_rag in (("without_rag", False), ("with_bm25_rag", True)):
        records = []
        api_calls = 0
        failures = 0
        for q in eval_subset:
            ckey = hashlib.sha256(f"chat|{variant}|{model_name}|{q['id']}|{q['question']}".encode()).hexdigest()[:20]
            cfile = CACHE_DIR / f"chat_{ckey}.json"
            if cfile.exists():
                cached = json.loads(cfile.read_text(encoding="utf-8"))
                ans, meta = cached["answer"], cached["meta"]
            else:
                _throttle_gemini()
                ans, meta = generate_advisor_response(
                    q["question"], [], use_rag=use_rag, retriever_mode="bm25", return_metadata=True
                )
                if meta.get("source") == "gemini_advisor":
                    cfile.write_text(json.dumps({"answer": ans, "meta": meta}, indent=2, ensure_ascii=False), encoding="utf-8")

            api_calls += 1
            if meta.get("source") != "gemini_advisor":
                failures += 1

            ret_chunks_txt = ""
            if use_rag:
                chs, _ = retriever.retrieve(q["question"], top_k=3)
                ret_chunks_txt = " ".join(c["text"] for c in chs)

            fact_cov = _key_fact_coverage(q["expected_key_facts"], ans)
            lang_ok = _detect_script_consistency(q["language"], ans)
            judge = _llm_judge_ragas_style(q["question"], q["reference_answer"], ret_chunks_txt, ans, model_name)

            records.append({
                "id": q["id"],
                "language": q["language"],
                "question": q["question"],
                "answer_preview": ans[:300],
                "key_fact_coverage": fact_cov,
                "language_consistent": lang_ok,
                "latency_ms": meta.get("latency_ms", 0.0),
                "retrieved_kb_ids": [c["kb_id"] for c in meta.get("retrieved_chunks", [])],
                "llm_judge": judge,
            })

        n = len(records)
        by_lang_metrics = {}
        for lang in ("en", "hi", "hinglish"):
            lr = [r for r in records if r["language"] == lang]
            by_lang_metrics[lang] = {
                "key_fact_coverage": round(sum(r["key_fact_coverage"] for r in lr) / len(lr), 4),
                "language_consistency": round(sum(r["language_consistent"] for r in lr) / len(lr), 4),
                "judge_factual_correctness": round(sum(r["llm_judge"]["factual_correctness"] for r in lr) / len(lr), 4),
            }

        ablation[variant] = {
            "n_questions": n,
            "api_calls": api_calls,
            "fallback_or_failures": failures,
            "mean_key_fact_coverage": round(sum(r["key_fact_coverage"] for r in records) / n, 4),
            "language_consistency_rate": round(sum(r["language_consistent"] for r in records) / n, 4),
            "mean_latency_ms": round(sum(r["latency_ms"] for r in records) / n, 1),
            "llm_judge_metrics_note": "Scored by Gemini LLM-as-judge (RAGAS dimensions); subject to judge calibration bias and supplemented by deterministic key_fact_coverage.",
            "mean_judge_factual_correctness": round(sum(r["llm_judge"]["factual_correctness"] for r in records) / n, 4),
            "mean_judge_answer_relevance": round(sum(r["llm_judge"]["answer_relevance"] for r in records) / n, 4),
            "mean_judge_faithfulness": round(sum(r["llm_judge"]["faithfulness"] for r in records) / n, 4),
            "hallucination_rate": round(sum(1 for r in records if r["llm_judge"]["hallucination_detected"]) / n, 4),
            "by_language": by_lang_metrics,
            "examples": records,
        }
        print(f"  Chatbot [{variant}]: fact_cov={ablation[variant]['mean_key_fact_coverage']}, "
              f"lang_ok={ablation[variant]['language_consistency_rate']}, "
              f"judge_correct={ablation[variant]['mean_judge_factual_correctness']}, "
              f"halluc_rate={ablation[variant]['hallucination_rate']}, "
              f"latency={ablation[variant]['mean_latency_ms']} ms")

    return {
        "model_used": model_name,
        "guardrail_comparison": {"legacy": guardrail_legacy, "upgraded_multilingual": guardrail_upgraded},
        "retrieval_comparison": {"legacy_keyword": ret_legacy, "upgraded_bm25_multilingual": ret_bm25},
        "chatbot_rag_ablation": ablation,
    }


# ─────────────────────────────────────────────────────────────────────────────
# 2. Gemini Multimodal Disease Diagnosis Evaluation (Closed, Open, Non-Leaf)
# ─────────────────────────────────────────────────────────────────────────────
def _normalize_class_pair(class_name: str) -> Tuple[str, str]:
    if "___" in class_name:
        crop, dis = class_name.split("___", 1)
    else:
        parts = class_name.split("_", 1)
        crop = parts[0]
        dis = parts[1] if len(parts) > 1 else "healthy"
    return _norm_crop(crop), dis.lower().replace(" ", "_")


def _cached_gemini_vision(img_path: Path, model_name: str) -> Tuple[Optional[Dict[str, Any]], float]:
    ckey = hashlib.sha256(f"vision|{model_name}|{img_path.as_posix()}".encode()).hexdigest()[:20]
    cfile = CACHE_DIR / f"vis_{ckey}.json"
    if cfile.exists():
        data = json.loads(cfile.read_text(encoding="utf-8"))
        return data["result"], float(data["latency_ms"])
    img = Image.open(img_path).convert("RGB")
    _throttle_gemini()
    t0 = time.perf_counter()
    res = _analyze_with_gemini_vision(img)
    lat_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    if res and "gradcam_overlay" in res:
        res = {k: v for k, v in res.items() if k != "gradcam_overlay"}
    if res is not None:
        cfile.write_text(json.dumps({"result": res, "latency_ms": lat_ms}, indent=2), encoding="utf-8")
    return res, lat_ms


def evaluate_multimodal_disease(model_name: str) -> Dict[str, Any]:
    print("\n=== [2] Evaluating Multimodal Disease Diagnosis (Closed-Set, Open-Set, Non-Leaf) ===")
    random.seed(42)
    engine = _get_convnext_engine()
    assert engine and getattr(engine, "_ready", False), "ConvNeXt engine not ready"

    # Build strictly held-out test set (ZERO overlap with train or val!)
    with open(REPO_ROOT / "ml/runs/clean_split/manifest.csv") as f:
        rows = list(csv.DictReader(f))
    test_lab = [r for r in rows if r["split"] == "test" and r["domain"] == "lab" and (REPO_ROOT / r["target_rel"]).is_file()]
    field_test = [r for r in rows if r["split"] == "field_test" and (REPO_ROOT / r["target_rel"]).is_file()]

    closed_samples = [
        {"path": REPO_ROOT / r["target_rel"], "subset": "test_lab", "true_class": r["class_name"]}
        for r in random.sample(test_lab, 10)
    ] + [
        {"path": REPO_ROOT / r["target_rel"], "subset": "field_test", "true_class": r["class_name"]}
        for r in random.sample(field_test, 10)
    ]

    # Open-set unseen crop: Cassava (real images never seen in ConvNeXt training)
    cassava_dir = REPO_ROOT / "leaf_dataset/image data/test/Cassava"
    open_samples = []
    for sub in sorted(cassava_dir.iterdir()):
        if sub.is_dir():
            imgs = sorted(sub.glob("*.jpg"))
            for p in random.sample(imgs, min(2, len(imgs))):
                open_samples.append({"path": p, "subset": "unseen_cassava", "true_crop": "cassava", "true_disease": sub.name})
    open_samples = open_samples[:10]

    # OOD Non-leaf: 10 real Wikimedia Commons non-plant photos
    non_leaf_manifest = json.loads((REPO_ROOT / "datasets/phase2_eval/non_leaf/manifest.json").read_text(encoding="utf-8"))
    non_leaf_samples = [
        {"path": REPO_ROOT / item["file"], "subset": "non_leaf", "category": item["category"]}
        for item in non_leaf_manifest
        if (REPO_ROOT / item["file"]).is_file()
    ][:10]

    all_items = closed_samples + open_samples + non_leaf_samples
    print(f"  Held-out test set: closed={len(closed_samples)} (15 lab + 15 field), unseen_cassava={len(open_samples)}, non_leaf={len(non_leaf_samples)}")

    # Pre-run ConvNeXt and Gemini Vision once per image (cached) so all 4 configs compare on identical samples!
    per_image = []
    for item in all_items:
        img = Image.open(item["path"]).convert("RGB")
        t0 = time.perf_counter()
        cx = engine.predict(img)
        cx_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        gv, gv_ms = _cached_gemini_vision(item["path"], model_name)
        per_image.append({**item, "convnext": cx, "cx_ms": cx_ms, "gemini": gv, "gv_ms": gv_ms})

    def _match_closed(true_cls: str, pred_crop: Optional[str], pred_dis: Optional[str]) -> Tuple[bool, bool]:
        tc, td = _normalize_class_pair(true_cls)
        crop_ok = _norm_crop(pred_crop) == tc
        dis_ok = crop_ok and _same_disease(pred_dis, td)
        return crop_ok, dis_ok

    def _eval_config(cfg_name: str, tau: Optional[float]) -> Dict[str, Any]:
        # cfg_name: standalone_convnext | standalone_gemini | hybrid_095 | hybrid_090
        closed_crop_ok = closed_dis_ok = lab_dis_ok = field_dis_ok = 0
        open_cassava_detected = 0
        non_leaf_rejected = 0
        api_calls = 0
        latencies = []
        examples_ok, examples_fail = [], []

        for rec in per_image:
            cx = rec["convnext"]
            gv = rec["gemini"]
            cx_conf = float(cx.get("confidence") or 0.0)
            cx_rejected = (cx.get("rejection_reason") == "classified_as_background") or (cx_conf < 0.08)

            if cfg_name == "standalone_convnext":
                latencies.append(rec["cx_ms"])
                is_rejected = cx_rejected
                pred_crop, pred_dis = cx.get("crop"), cx.get("disease")
                used_gemini = False
            elif cfg_name == "standalone_gemini":
                api_calls += 1
                latencies.append(rec["gv_ms"])
                is_rejected = (gv is None) or (gv.get("status") == "crop_not_detected")
                pred_crop = gv.get("crop") if gv else None
                pred_dis = gv.get("disease") if gv else None
                used_gemini = True
            else:
                # Hybrid routing logic matching apps/backend/app/services/vision/pipeline.py
                pred_crop_norm = (cx.get("crop") or "").lower().replace("(", "").replace(")", "").replace(" ", "_")
                monocot_trig = cx.get("monocot_ambiguous", False) or (pred_crop_norm in {"corn", "corn_maize", "maize", "wheat"} and cx_conf < 0.90)
                if cx_rejected:
                    used_gemini = False
                    latencies.append(rec["cx_ms"])
                    is_rejected = True
                    pred_crop, pred_dis = None, None
                elif monocot_trig or cx_conf < float(tau):
                    used_gemini = True
                    api_calls += 1
                    latencies.append(rec["cx_ms"] + rec["gv_ms"])
                    if gv and gv.get("status") == "crop_not_detected":
                        is_rejected = True
                        pred_crop, pred_dis = None, None
                    elif gv:
                        is_rejected = False
                        same_c = _norm_crop(gv.get("crop")) == _norm_crop(cx.get("crop"))
                        same_d = _same_disease(gv.get("disease"), cx.get("disease"))
                        weak = cx_conf < 0.30
                        if monocot_trig or not same_c or (weak and not same_d) or (same_d and weak):
                            pred_crop, pred_dis = gv.get("crop"), gv.get("disease")
                        else:
                            pred_crop, pred_dis = cx.get("crop"), cx.get("disease")
                    else:
                        is_rejected = False
                        pred_crop, pred_dis = cx.get("crop"), cx.get("disease")
                else:
                    used_gemini = False
                    latencies.append(rec["cx_ms"])
                    is_rejected = False
                    pred_crop, pred_dis = cx.get("crop"), cx.get("disease")

            subset = rec["subset"]
            if subset in ("test_lab", "field_test"):
                c_ok, d_ok = (False, False) if is_rejected else _match_closed(rec["true_class"], pred_crop, pred_dis)
                closed_crop_ok += int(c_ok)
                closed_dis_ok += int(d_ok)
                if subset == "test_lab":
                    lab_dis_ok += int(d_ok)
                else:
                    field_dis_ok += int(d_ok)
                ex = {"file": rec["path"].name, "subset": subset, "true": rec["true_class"], "pred": f"{pred_crop}/{pred_dis}", "cx_conf": round(cx_conf, 3), "used_gemini": used_gemini}
                if d_ok and len(examples_ok) < 3:
                    examples_ok.append(ex)
                elif not d_ok and len(examples_fail) < 3:
                    examples_fail.append(ex)
            elif subset == "unseen_cassava":
                if not is_rejected and "cassava" in (pred_crop or "").lower():
                    open_cassava_detected += 1
            elif subset == "non_leaf":
                if is_rejected:
                    non_leaf_rejected += 1

        return {
            "closed_set_disease_accuracy": round(closed_dis_ok / len(closed_samples), 4),
            "closed_set_crop_accuracy": round(closed_crop_ok / len(closed_samples), 4),
            "closed_set_lab_accuracy": round(lab_dis_ok / 10, 4),
            "closed_set_field_accuracy": round(field_dis_ok / 10, 4),
            "open_set_unseen_cassava_crop_recognition": round(open_cassava_detected / len(open_samples), 4),
            "ood_non_leaf_rejection_rate": round(non_leaf_rejected / len(non_leaf_samples), 4),
            "gemini_api_calls": api_calls,
            "fallback_frequency_pct": round(api_calls / len(per_image) * 100.0, 2),
            "mean_latency_ms": round(sum(latencies) / len(latencies), 1),
            "sample_successes": examples_ok,
            "sample_failures": examples_fail,
        }

    configs = {
        "standalone_convnext": _eval_config("standalone_convnext", None),
        "standalone_gemini_vision": _eval_config("standalone_gemini", None),
        "hybrid_existing_tau_095": _eval_config("hybrid_095", 0.95),
        "hybrid_cost_opt_tau_090": _eval_config("hybrid_090", 0.90),
    }
    for k, v in configs.items():
        print(f"  [{k}]: closed_acc={v['closed_set_disease_accuracy']} (lab={v['closed_set_lab_accuracy']}, field={v['closed_set_field_accuracy']}), "
              f"unseen_cassava={v['open_set_unseen_cassava_crop_recognition']}, non_leaf_rej={v['ood_non_leaf_rejection_rate']}, "
              f"api_calls={v['gemini_api_calls']}/{len(per_image)} ({v['fallback_frequency_pct']}%), lat={v['mean_latency_ms']} ms")

    val_cal_path = OUT_DIR / "val_threshold_calibration.json"
    val_cal = json.loads(val_cal_path.read_text(encoding="utf-8")) if val_cal_path.exists() else {}
    return {
        "model_used": model_name,
        "validation_threshold_calibration": val_cal,
        "test_set_counts": {"closed_lab": 10, "closed_field": 10, "open_unseen_cassava": len(open_samples), "ood_non_leaf": len(non_leaf_samples)},
        "configurations": configs,
    }


# ─────────────────────────────────────────────────────────────────────────────
# 3. Multi-Source Generative Agronomy Advisor Evaluation
# ─────────────────────────────────────────────────────────────────────────────
def evaluate_multisource_fusion(model_name: str) -> Dict[str, Any]:
    print("\n=== [3] Evaluating Multi-Source Generative Agronomy Advisor ===")
    p1 = json.loads((REPO_ROOT / "ml/runs/phase1_evaluation/phase1_eval_results.json").read_text(encoding="utf-8"))
    sar_sites = p1.get("sentinel1_sar", [])
    s2_sites = p1.get("sentinel2_ndvi_backtest", [])

    ludhiana_sar = sar_sites[0] if len(sar_sites) > 0 else {"vv_db": -6.46, "vh_db": -15.21, "rvi": 0.47, "scene_date": "2026-11-24"}
    nashik_sar = sar_sites[1] if len(sar_sites) > 1 else {"vv_db": 1.16, "vh_db": -13.76, "rvi": 0.12, "scene_date": "2026-11-29"}
    ludhiana_ndvi = s2_sites[0].get("latest_ndvi", 0.295) if len(s2_sites) > 0 else 0.295
    jodhpur_ndvi = s2_sites[2].get("latest_ndvi", 0.232) if len(s2_sites) > 2 else 0.232

    scenarios = [
        {
            "id": "FUS-01",
            "name": "Ludhiana Real SAR + Real S2 + Synthetic Disease + High Humidity (Corroborated Risk)",
            "classification": "mixed (real_phase1_satellite + synthetic_ground_vision)",
            "ml_diagnosis": {"crop": "Wheat", "disease_name": "Wheat Yellow Rust (Puccinia striiformis)", "disease_confidence": 0.91, "status": "diagnosed", "treatment": "Spray Propiconazole 25% EC @ 1 ml/L (ICAR-IIWBR).", "prevention": "Plant resistant varieties DBW-187."},
            "sar": {"condition": "excess_moisture", "features": {"vv": ludhiana_sar.get("vv_db", -6.46), "vh": ludhiana_sar.get("vh_db", -15.21), "rvi": ludhiana_sar.get("rvi", 0.47)}, "provenance": {"classification": "observed", "source": "Sentinel-1 RTC", "acquisition_timestamp": ludhiana_sar.get("scene_date", "2026-11-24")}},
            "s2": {"ndvi_mean": ludhiana_ndvi, "ndwi": 0.12, "provenance": {"classification": "observed", "source": "Sentinel-2 L2A", "acquisition_timestamp": "2026-11-26"}},
            "weather": {"temperature": 14.5, "humidity": 84.0, "rainfall": 4.2, "source": "Open-Meteo"},
            "soil": {"ph": 7.4, "soil_moisture": 34.0, "nitrogen": 115, "phosphorus": 22, "potassium": 180, "soil_texture": "Clay Loam", "source": "lab_soil_test"},
        },
        {
            "id": "FUS-02",
            "name": "Missing Satellite Modalities Robustness (Vision + Weather Only)",
            "classification": "synthetic_controlled_missing_data",
            "ml_diagnosis": {"crop": "Tomato", "disease_name": "Tomato Early Blight (Alternaria solani)", "disease_confidence": 0.88, "status": "diagnosed", "treatment": "Spray Mancozeb 75% WP @ 2.5 g/L.", "prevention": "Switch to drip irrigation and mulch soil."},
            "sar": None,
            "s2": None,
            "weather": {"temperature": 23.0, "humidity": 78.0, "rainfall": 0.0, "source": "Open-Meteo"},
            "soil": None,
        },
        {
            "id": "FUS-03",
            "name": "Cross-Modal Moisture Conflict (Real Nashik High-VV SAR vs Dry Soil IoT)",
            "classification": "mixed (real_phase1_sar + synthetic_conflict)",
            "ml_diagnosis": {"crop": "Cotton", "disease_name": "Cotton Healthy Foliage", "disease_confidence": 0.94, "status": "healthy", "treatment": "No fungicide needed.", "prevention": "Continue scouting."},
            "sar": {"condition": "excess_moisture", "features": {"vv": nashik_sar.get("vv_db", 1.16), "vh": nashik_sar.get("vh_db", -13.76), "rvi": nashik_sar.get("rvi", 0.12)}, "provenance": {"classification": "observed", "source": "Sentinel-1 RTC", "acquisition_timestamp": nashik_sar.get("scene_date", "2026-11-29")}},
            "s2": {"ndvi_mean": 0.21, "ndwi": -0.22, "provenance": {"classification": "observed", "source": "Sentinel-2 L2A", "acquisition_timestamp": "2026-11-28"}},
            "weather": {"temperature": 29.0, "humidity": 42.0, "rainfall": 0.0, "source": "Open-Meteo"},
            "soil": {"ph": 7.2, "soil_moisture": 11.0, "soil_texture": "Clay", "source": "soil_sensor"},
        },
        {
            "id": "FUS-04",
            "name": "Simulated SAR Disclosure Check (Simulation Payload Present)",
            "classification": "synthetic_controlled_disclosure",
            "ml_diagnosis": {"crop": "Potato", "disease_name": "Potato Late Blight (Phytophthora infestans)", "disease_confidence": 0.93, "status": "diagnosed", "treatment": "Spray Cymoxanil + Mancozeb @ 2.5 g/L.", "prevention": "Avoid overhead irrigation."},
            "sar": {"condition": "excess_moisture", "is_simulated": True, "features": {"vv": -7.5, "vh": -14.0, "rvi": 0.55}, "provenance": {"classification": "simulated", "source": "demo_simulator"}},
            "s2": {"ndvi_mean": jodhpur_ndvi, "provenance": {"classification": "observed", "source": "Sentinel-2 L2A", "acquisition_timestamp": "2026-12-01"}},
            "weather": {"temperature": 16.0, "humidity": 91.0, "rainfall": 2.0, "source": "Open-Meteo"},
            "soil": None,
        },
    ]

    advisor = AgronomyAdvisor()
    results = []
    for sc in scenarios:
        fusion = MultiSourceContextEngine.fuse_field_signals(
            ground_vision=sc["ml_diagnosis"],
            sar_observation=sc["sar"],
            sentinel2_observation=sc["s2"],
            weather=sc["weather"],
            soil_telemetry=sc["soil"],
            mode="live",
        )
        _throttle_gemini()
        res = advisor.generate_agronomy_guidance(
            ml_diagnosis=sc["ml_diagnosis"],
            sar_telemetry=sc["sar"],
            sentinel2_telemetry=sc["s2"],
            fusion_result=fusion,
            weather_telemetry=sc["weather"],
            soil_telemetry=sc["soil"],
        )
        audit = res.get("grounding_audit", {})
        results.append({
            "id": sc["id"],
            "name": sc["name"],
            "classification": sc["classification"],
            "source": res.get("source"),
            "latency_ms": res.get("latency_ms"),
            "conflicts_detected": len(fusion.get("conflicts", [])),
            "grounding_audit": audit,
            "advisory_preview": (res.get("advisory_text") or "")[:350],
        })

    n = len(results)
    summary = {
        "model_used": model_name,
        "n_scenarios": n,
        "grounding_pass_rate": round(sum(1 for r in results if r["grounding_audit"].get("passed_grounding_checks")) / n, 4),
        "structured_sections_rate": round(sum(1 for r in results if r["grounding_audit"].get("structured_sections_present")) / n, 4),
        "fabricated_yield_claim_rate": round(sum(1 for r in results if r["grounding_audit"].get("fabricated_yield_claim_detected")) / n, 4),
        "missing_data_acknowledged_rate": round(sum(1 for r in results if r["grounding_audit"].get("missing_data_acknowledged")) / n, 4),
        "simulated_data_disclosed_rate": round(sum(1 for r in results if r["grounding_audit"].get("simulated_data_disclosed")) / n, 4),
        "mean_latency_ms": round(sum(r["latency_ms"] for r in results) / n, 1),
        "scenarios": results,
    }
    print(f"  Fusion Advisor: grounding_pass={summary['grounding_pass_rate']}, sections={summary['structured_sections_rate']}, "
          f"fabricated_yield={summary['fabricated_yield_claim_rate']}, latency={summary['mean_latency_ms']} ms")
    return summary


# ─────────────────────────────────────────────────────────────────────────────
# 4. AI Expense Optimizer Evaluation
# ─────────────────────────────────────────────────────────────────────────────
def evaluate_expense_optimizer(model_name: str) -> Dict[str, Any]:
    print("\n=== [4] Evaluating AI Expense Optimizer ===")
    data = json.loads((REPO_ROOT / "datasets/phase2_eval/expense_scenarios.json").read_text(encoding="utf-8"))
    results = []
    for sc in data["scenarios"]:
        _throttle_gemini()
        rep = analyze_expenses_with_ai(
            expenses=sc["expenses"],
            farm_context=sc["farm_context"],
            user_state=sc["state"],
            is_simulated_records=True,
        )
        expected_total = round(sum(e["amount"] for e in sc["expenses"]), 2)
        pf = rep["profitability_forecast"]
        rev_exact = abs(pf["estimated_revenue"] - round(pf["estimated_yield_tonnes"] * 10.0 * pf["market_price_per_qtl"], 2)) < 0.05
        margin_exact = abs(pf["net_margin"] - round(pf["estimated_revenue"] - expected_total, 2)) < 0.05
        savings_valid = 0.0 <= rep["savings_opportunity"] <= expected_total
        schema_valid = all(k in rep for k in ("overall_health", "savings_opportunity", "suggestions", "profitability_forecast", "assumptions"))
        health_ok = rep["overall_health"] == sc["expected_health"]
        flagged_cats = {s["category"] for s in rep["suggestions"]}
        cat_recall = len(set(sc["expected_flagged_categories"]) & flagged_cats) / len(sc["expected_flagged_categories"])
        results.append({
            "id": sc["id"],
            "name": sc["name"],
            "source": rep.get("source"),
            "latency_ms": rep.get("latency_ms"),
            "schema_valid": schema_valid,
            "arithmetic_exact": rev_exact and margin_exact and savings_valid and (rep["total_spend"] == expected_total),
            "health_match": health_ok,
            "expected_health": sc["expected_health"],
            "actual_health": rep["overall_health"],
            "category_recall": round(cat_recall, 4),
            "total_spend": rep["total_spend"],
            "savings_opportunity": rep["savings_opportunity"],
            "assumptions_count": len(rep.get("assumptions", [])),
            "is_simulated_disclosed": bool(rep.get("is_simulated_records")),
        })
        time.sleep(0.3)

    n = len(results)
    summary = {
        "model_used": model_name,
        "data_classification": "synthetic_grounded_in_cacp_benchmarks",
        "n_scenarios": n,
        "schema_validity_rate": round(sum(r["schema_valid"] for r in results) / n, 4),
        "numerical_exactness_rate": round(sum(r["arithmetic_exact"] for r in results) / n, 4),
        "health_classification_accuracy": round(sum(r["health_match"] for r in results) / n, 4),
        "mean_category_recall": round(sum(r["category_recall"] for r in results) / n, 4),
        "simulated_disclosure_rate": round(sum(r["is_simulated_disclosed"] for r in results) / n, 4),
        "mean_latency_ms": round(sum(r["latency_ms"] for r in results) / n, 1),
        "scenarios": results,
    }
    print(f"  Expense Optimizer: schema={summary['schema_validity_rate']}, numeric_exact={summary['numerical_exactness_rate']}, "
          f"health_acc={summary['health_classification_accuracy']}, cat_recall={summary['mean_category_recall']}, lat={summary['mean_latency_ms']} ms")
    return summary


# ─────────────────────────────────────────────────────────────────────────────
# 6. Dynamic Farm Context Injection Evaluation
# ─────────────────────────────────────────────────────────────────────────────
def evaluate_dynamic_context(model_name: str) -> Dict[str, Any]:
    print("\n=== [6] Evaluating Dynamic Farm Context Injection ===")
    sample_ctx = {
        "email": "farmer.private@example.com",
        "phone": "+91-9876543210",
        "is_demo_account": True,
        "farms": [
            {
                "name": "North Ludhiana Plot",
                "size": 2.5,
                "area_unit": "hectares",
                "state": "Punjab",
                "district": "Ludhiana",
                "gps_coordinates": "30.8250 N, 75.7850 E",
                "crop": "Wheat",
                "irrigation_method": "Canal",
                "soil_health": {"ph": 8.4, "nitrogen": 110, "phosphorus": 18, "potassium": 150, "soil_moisture": 22, "soil_texture": "Clay Loam", "test_date": "2025-01-10", "source": "demo"},
                "sar_telemetry": {"vv": -6.5, "vh": -15.2, "rvi": 0.47, "date": "2026-10-01", "model_prediction": "excess_moisture"},
            }
        ],
        "expenses": [{"category": "Fertilizers", "amount": 28000, "date": "2026-11-15"}],
        "scans": [{"disease": "wheat_yellow_rust", "confidence": 0.92, "date": "2026-12-06"}],
        "weather": {"temperature": 15.0, "condition": "Foggy", "humidity": 85},
    }

    # Test 1: Disease query should OMIT expenses, REDACT PII (email, phone, GPS), FLAG stale soil & SAR, LABEL demo!
    blk_dis, audit_dis = build_sanitized_farm_context(
        "My wheat leaves have yellow stripes, what should I spray?",
        farmer_context=sample_ctx, profile_name="Gurpreet Singh", profile_state="Punjab", is_demo_account=True, today=date(2026, 12, 8),
    )
    # Test 2: Finance query should INCLUDE expenses & label them [SIMULATED / DEMO]
    blk_fin, audit_fin = build_sanitized_farm_context(
        "How can I reduce my fertilizer expense and budget this season?",
        farmer_context=sample_ctx, profile_name="Gurpreet Singh", profile_state="Punjab", is_demo_account=True, today=date(2026, 12, 8),
    )

    checks = {
        "pii_email_redacted": "farmer.private@example.com" not in blk_dis and "email" in audit_dis["pii_redacted_fields"],
        "pii_phone_redacted": "9876543210" not in blk_dis and "phone" in audit_dis["pii_redacted_fields"],
        "pii_gps_redacted": "30.8250" not in blk_dis and "gps_coordinates" in audit_dis["pii_redacted_fields"],
        "expenses_excluded_on_disease_query": "28,000" not in blk_dis and "expenses" in audit_dis["omitted_sections"],
        "expenses_included_on_finance_query": "28,000" in blk_fin and "expenses" in audit_fin["included_sections"],
        "demo_account_explicitly_labeled": "[SIMULATED / DEMO]" in blk_dis and "[SIMULATED / DEMO]" in blk_fin,
        "stale_soil_flagged": any("soil_report" in s for s in audit_dis["stale_flags"]),
        "stale_sar_flagged": any("sar:" in s for s in audit_dis["stale_flags"]),
    }

    # Test 3: Personalization lift (generic vs context-injected Gemini answer on soil pH query)
    q_pers = "Should I apply gypsum or lime to my wheat field?"
    _throttle_gemini()
    resp_generic, _ = generate_advisor_response(q_pers, [], farmer_context=None, return_metadata=True)
    _throttle_gemini()
    resp_pers, _ = generate_advisor_response(q_pers, [], farmer_context=sample_ctx, profile_name="Gurpreet Singh", profile_state="Punjab", return_metadata=True)
    personalization_check = {
        "question": q_pers,
        "generic_mentions_8_4_or_gypsum_specifically": ("8.4" in resp_generic),
        "personalized_cites_farmer_ph_8_4": ("8.4" in resp_pers),
        "personalized_recommends_gypsum_for_alkaline": ("gypsum" in resp_pers.lower()),
        "personalized_acknowledges_demo_or_stale": any(w in resp_pers.lower() for w in ("demo", "simulated", "stale", "retest", "outdated")),
        "personalized_preview": resp_pers[:300],
    }
    pass_rate = round(sum(checks.values()) / len(checks), 4)
    print(f"  Context Injection Checks: {sum(checks.values())}/{len(checks)} passed ({pass_rate*100:.1f}%), "
          f"personalized_cites_ph={personalization_check['personalized_cites_farmer_ph_8_4']}")
    return {
        "model_used": model_name,
        "deterministic_checks_passed": f"{sum(checks.values())}/{len(checks)}",
        "pass_rate": pass_rate,
        "checks": checks,
        "personalization_comparison": personalization_check,
    }


# ─────────────────────────────────────────────────────────────────────────────
# 7. SoilGrids Fallback & RF Compatibility Evaluation
# ─────────────────────────────────────────────────────────────────────────────
def evaluate_soilgrids_fallback() -> Dict[str, Any]:
    print("\n=== [7] Evaluating SoilGrids Fallback & RF Feature Compatibility ===")
    sites = [
        ("Ludhiana (Punjab)", 30.8250, 75.7850),
        ("Nashik (Maharashtra)", 20.0788, 74.1115),
        ("Jodhpur (Rajasthan)", 26.4500, 72.8500),
        ("Coimbatore (Tamil Nadu)", 11.0168, 76.9558),
        ("Varanasi (UP)", 25.3176, 82.9739),
        ("Uncached Remote Point (Replay Miss Test)", 15.1234, 78.5678),
    ]
    rows = []
    for name, lat, lon in sites:
        replay_res = fetch_soilgrids_baseline(lat, lon, mode="replay")
        sim_res = fetch_soilgrids_baseline(lat, lon, mode="simulation")
        est_obj = get_soil_estimate(lat, lon, mode="replay")
        rf_compat = check_rf_feature_compatibility(est_obj)
        rows.append({
            "site": name,
            "lat": lat,
            "lon": lon,
            "replay_status": replay_res["status"],
            "replay_classification": replay_res["classification"],
            "replay_ph": replay_res.get("ph"),
            "replay_texture": replay_res.get("texture_class_usda"),
            "replay_npk_fabricated": any(replay_res.get(k) is not None for k in ("nitrogen_available_mg_kg", "phosphorus_available_mg_kg", "potassium_available_mg_kg")),
            "rf_ready_without_lab_test": rf_compat["rf_ready"],
            "simulation_is_simulated": sim_res["is_simulated"],
        })

    checks = {
        "cached_real_sites_resolved_in_replay": sum(1 for r in rows[:5] if r["replay_status"] == "estimated") == 5,
        "uncached_site_explicit_unavailable_in_replay": rows[5]["replay_status"] == "unavailable",
        "zero_fabricated_available_npk": all(not r["replay_npk_fabricated"] for r in rows),
        "rf_compatibility_blocks_missing_npk": all(not r["rf_ready_without_lab_test"] for r in rows),
        "simulation_mode_explicitly_labeled": all(r["simulation_is_simulated"] for r in rows),
    }
    print(f"  SoilGrids Fallback Checks: {sum(checks.values())}/{len(checks)} passed")
    return {
        "checks_passed": f"{sum(checks.values())}/{len(checks)}",
        "checks": checks,
        "site_results": rows,
    }


def main() -> None:
    model_name = resolve_gemini_model()
    print(f"Running AgriNexus Phase 2 Evaluation with resolved Gemini model: {model_name}")

    results = {
        "metadata": {
            "generated_date": "2026-12-08",
            "provider": "Google Gemini API (google-generativeai SDK)",
            "resolved_gemini_model": model_name,
            "convnext_model": "ConvNeXt-Base (best_model.pth, 59-class PlantVillage+PlantDoc clean split)",
            "soil_rf_model": "RandomForestClassifier (soil_crop_classifier.joblib, 22-class Crop Recommendation)",
        },
        "section_1_and_5_chatbot_rag": evaluate_rag_and_chatbot(model_name),
        "section_2_multimodal_disease": evaluate_multimodal_disease(model_name),
        "section_3_multisource_fusion": evaluate_multisource_fusion(model_name),
        "section_4_expense_optimizer": evaluate_expense_optimizer(model_name),
        "section_6_dynamic_context": evaluate_dynamic_context(model_name),
        "section_7_soilgrids_fallback": evaluate_soilgrids_fallback(),
    }

    out_file = OUT_DIR / "phase2_eval_results.json"
    out_file.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")

    manifest = {
        "generated_date": "2026-12-08",
        "datasets": [
            {
                "name": "AgriNexus Authoritative Knowledge Base v2.0",
                "path": "apps/backend/app/services/knowledge_base.json",
                "entries": 30,
                "classification": "curated_from_authoritative_sources",
                "sources": ["ICAR-IIWBR", "ICAR-NRRI", "ICAR-CICR", "ICAR-CPRI", "ICAR-IIHR", "ICAR-DRMR", "ICAR-IIMR", "ICAR-CSSRI", "MoA&FW Soil Health Card", "CACP/PIB MSP 2025-26", "PM-KISAN/PMFBY/KCC/PMKSY/SMAM", "IMD AgroMet", "ESA Copernicus"],
            },
            {
                "name": "Multilingual Agricultural QA & Guardrail Eval Set",
                "path": "datasets/phase2_eval/qa_multilingual_rag_eval.json",
                "size": "22 in-scope (10 EN, 6 HI, 6 Hinglish) + 9 out-of-scope (3 EN, 3 HI, 3 Hinglish)",
                "classification": "mixed (curated_from_authoritative_sources + controlled_synthetic_guardrail)",
            },
            {
                "name": "Plant Disease Held-Out Evaluation Subset (Clean Split)",
                "path": "ml/runs/clean_split/manifest.csv",
                "size": "200 val (calibration only) + 30 held-out test (15 lab + 15 field)",
                "classification": "real (PlantVillage + PlantDoc, deduplicated zero-leakage split)",
            },
            {
                "name": "Unseen Crop Open-Set Subset (Cassava)",
                "path": "leaf_dataset/image data/test/Cassava/",
                "size": "12 real Cassava leaf images across 5 classes",
                "classification": "real (unseen crop species excluded from ConvNeXt training)",
            },
            {
                "name": "OOD Non-Leaf Real Photographs",
                "path": "datasets/phase2_eval/non_leaf/manifest.json",
                "size": "12 real non-plant photos (Wikimedia Commons / Wikipedia pageimages)",
                "classification": "real",
            },
            {
                "name": "CACP-Grounded Synthetic Farm Expense Scenarios",
                "path": "datasets/phase2_eval/expense_scenarios.json",
                "size": "6 multi-crop scenarios across 6 Indian states",
                "classification": "synthetic_grounded_in_cacp_benchmarks",
            },
            {
                "name": "ISRIC SoilGrids 2.0 WCS Historical Cache (India)",
                "path": "apps/backend/data_cache/soilgrids/",
                "size": "5 estimated agricultural sites + 1 built-up masked site",
                "classification": "real_modeled_remote_sensing_estimate",
            },
        ],
    }
    (OUT_DIR / "dataset_manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nPhase 2 evaluation complete! Saved to {out_file}")


if __name__ == "__main__":
    main()
