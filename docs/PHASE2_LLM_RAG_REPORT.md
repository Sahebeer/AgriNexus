# AgriNexus AI — Phase 2: LLM, RAG & Generative AI Engineering and Evaluation Report

**Generated:** 2026-12-08  
**Evaluation Artifacts:**
- Consolidated Raw Evaluation Results: [phase2_eval_results.json](file:///Users/sahebjotsb/Downloads/AgriNexus-main-2/ml/runs/phase2_evaluation/phase2_eval_results.json)
- Validation Threshold Calibration Curve: [val_threshold_calibration.json](file:///Users/sahebjotsb/Downloads/AgriNexus-main-2/ml/runs/phase2_evaluation/val_threshold_calibration.json)
- Dataset Provenance Manifest: [dataset_manifest.json](file:///Users/sahebjotsb/Downloads/AgriNexus-main-2/ml/runs/phase2_evaluation/dataset_manifest.json)
- Reproducible Evaluation Script: [run_phase2_evaluation.py](file:///Users/sahebjotsb/Downloads/AgriNexus-main-2/ml/evaluation/run_phase2_evaluation.py)
- Automated Phase 2 Regression Tests: [test_phase2_llm_rag_intelligence.py](file:///Users/sahebjotsb/Downloads/AgriNexus-main-2/apps/backend/tests/test_phase2_llm_rag_intelligence.py)

---

## 1. Model, Provider & Architecture Identification

All generative AI components use **off-the-shelf pretrained Google Gemini models** accessed via the official `google-generativeai` Python SDK (`v0.8.5`) and resolved dynamically by [gemini.py](file:///Users/sahebjotsb/Downloads/AgriNexus-main-2/apps/backend/app/core/gemini.py). **No LLM or embedding model was trained or fine-tuned in Phase 2**; existing trained models (`ConvNeXt-Base` and `Soil RandomForest`) were preserved intact.

| Component | Provider / Model Used | Actual Resolved Version | Role in System |
|---|---|---|---|
| **Multilingual Agricultural Chatbot** | Google Gemini API | `gemini-3.5-flash-lite` | Multi-turn EN/HI/Hinglish agronomy Q&A with BM25 RAG + sanitized farm context |
| **Multimodal Disease Diagnosis** | Local PyTorch + Google Gemini Vision | `ConvNeXt-Base` (`best_model.pth`) + `gemini-3.5-flash-lite` | Confidence-routed hybrid foliar diagnosis + OOD non-leaf rejection |
| **Multi-Source Agronomy Advisor** | Google Gemini API + Deterministic Fusion | `gemini-3.5-flash-lite` | Provenance-aware 4-section synthesis of Vision + S1 SAR + S2 NDVI + Weather + Soil |
| **AI Expense Optimizer** | Deterministic CACP Engine + Google Gemini | `gemini-3.5-flash-lite` | Deterministic Cost A2/MSP arithmetic + schema-validated JSON advisory |
| **RAG Retriever** | Local Pure-Python Okapi BM25 | Custom (`k1=1.5, b=0.75`, multilingual alias map) | Sub-millisecond retrieval over 30 curated, source-traceable KB entries |
| **SoilGrids Fallback** | ISRIC SoilGrids 2.0 WCS + Local Disk Cache | `maps.isric.org` WCS 2.0.1 (`0–30 cm`) | Modeled soil estimates with `live/replay/simulation` isolation & RF compatibility guard |

```mermaid
flowchart TD
    U["Farmer Query (EN / Devanagari HI / Hinglish)"] --> G["Multilingual Relevance Guardrail"]
    G -->|"Out-of-Scope"| R["Localized Polite Refusal"]
    G -->|"In-Scope"| C["Privacy-Safe Context Builder\n(PII Scrub + Provenance + Freshness + Intent Filter)"]
    G -->|"In-Scope"| B["Multilingual Okapi BM25 Retriever\n(30 Curated ICAR/SHC/CACP/IMD Docs)"]
    C --> P["Grounded System Prompt + Deduplicated History"]
    B --> P
    P --> L["Google Gemini (gemini-3.5-flash-lite)"]
    L --> O["Source-Attributed, Multilingual Response"]
```

---

## 2. Dataset Sources, Composition & Classification

| Dataset | Location | Size / Composition | Classification | Provenance & Notes |
|---|---|---|---|---|
| **Authoritative Agricultural KB v2.0** | [knowledge_base.json](file:///Users/sahebjotsb/Downloads/AgriNexus-main-2/apps/backend/app/services/knowledge_base.json) | 30 structured entries with `source_name`, `source_url`, `geography`, `verified_date`, `keywords_en/hi`, `facts` | **Curated** | ICAR-IIWBR, ICAR-NRRI, ICAR-CICR, ICAR-CPRI, ICAR-IIHR, ICAR-DRMR, ICAR-IIMR, ICAR-CSSRI, MoA&FW Soil Health Card, CACP/PIB MSP 2025–26, PM-KISAN, PMFBY, KCC, PMKSY, SMAM, IMD AgroMet, ESA Copernicus |
| **Multilingual QA & Guardrail Eval Set** | [qa_multilingual_rag_eval.json](file:///Users/sahebjotsb/Downloads/AgriNexus-main-2/datasets/phase2_eval/qa_multilingual_rag_eval.json) | 22 in-scope (10 EN, 6 Devanagari HI, 6 Hinglish) + 9 out-of-scope (3 EN, 3 HI, 3 Hinglish) | **Mixed** (Curated QA + Controlled Synthetic Guardrail) | Reference answers & key-fact lists independently derived from authoritative ICAR/SHC/CACP/PMFBY/KCC docs |
| **Disease Validation & Held-Out Test Splits** | [manifest.csv](file:///Users/sahebjotsb/Downloads/AgriNexus-main-2/ml/runs/clean_split/manifest.csv) | 200 `val` (120 lab + 80 field, threshold calibration only) + 20 held-out `test` (10 lab + 10 field) | **Real** | Deduplicated zero-leakage PlantVillage + PlantDoc split; strict `val` vs `test` separation |
| **Cassava Held-Out Evaluation Subset** | `leaf_dataset/image data/test/Cassava/` | 10 real Cassava leaf images across 5 classes (CBB, CBSD, CGM, CMD, Healthy) | **Real** | Note: Cassava classes (`idx 9–13`) are present in ConvNeXt's 60-class mapping; evaluated separately as held-out Cassava images |
| **OOD Non-Leaf Real Photographs** | [non_leaf/manifest.json](file:///Users/sahebjotsb/Downloads/AgriNexus-main-2/datasets/phase2_eval/non_leaf/manifest.json) | 10 real non-plant photos (car, laptop, dog, cat, Taj Mahal, bicycle, coffee cup, keyboard, bridge, tractor) | **Real** | Public Wikimedia Commons / Wikipedia REST pageimages |
| **Multi-Source Fusion Scenarios** | [run_phase2_evaluation.py](file:///Users/sahebjotsb/Downloads/AgriNexus-main-2/ml/evaluation/run_phase2_evaluation.py) | 4 scenarios (corroborated risk, missing satellite, SAR-soil moisture conflict, simulated SAR disclosure) | **Mixed** | Reuses real Phase 1 cached Sentinel-1 SAR & Sentinel-2 NDVI (Ludhiana, Nashik, Jodhpur) + labeled synthetic ground vision |
| **Farm Expense Scenarios** | [expense_scenarios.json](file:///Users/sahebjotsb/Downloads/AgriNexus-main-2/datasets/phase2_eval/expense_scenarios.json) | 6 multi-crop scenarios across 6 Indian states (Wheat, Rice, Cotton, Mustard, Tomato + noisy labels) | **Synthetic (CACP-Grounded)** | Explicitly labeled simulated records (`is_simulated_records=True`); grounded in CACP 2025–26 MSP/FRP & Cost A2 categories |
| **ISRIC SoilGrids 2.0 Historical Cache** | `apps/backend/data_cache/soilgrids/` | 5 real modeled Indian agricultural sites (Ludhiana, Nashik, Jodhpur, Coimbatore, Varanasi) + 1 built-up masked site (Karnal) | **Real Modeled Estimate** | Acquired live from `maps.isric.org` WCS 2.0.1 (`0–30 cm` depth-weighted) |

---

## 3. Section-by-Section Improvements & Actual Measured Results

### 3.1 & 3.5 Multilingual Agricultural Chatbot, Guardrails & RAG ([advisor.py](file:///Users/sahebjotsb/Downloads/AgriNexus-main-2/apps/backend/app/services/advisor.py), [rag_retriever.py](file:///Users/sahebjotsb/Downloads/AgriNexus-main-2/apps/backend/app/services/rag_retriever.py))

**Key Improvements Implemented:**
- Expanded `knowledge_base.json` from 18 unsourced entries to **30 source-attributed entries** with URLs, verification dates, crops, geography, and bilingual keywords.
- Replaced naive substring keyword lookup (`if term in query`) with pure-Python **Okapi BM25 (`k1=1.5, b=0.75`)** + English/Devanagari/Hinglish agricultural synonym normalization (`MULTILINGUAL_TERM_MAP`) + crop-hint boosting + relevance score threshold (`min_score=1.2`).
- Fixed the **Devanagari Hindi guardrail blind spot** (added `DEVANAGARI_AGRI_TERMS` and Devanagari greetings/refusals) and fixed the **duplicated latest user turn bug** in [api/advisor.py](file:///Users/sahebjotsb/Downloads/AgriNexus-main-2/apps/backend/app/api/advisor.py) plus cross-user `feedback/{message_id}` ownership enforcement.
- Upgraded system prompt to enforce source citation, strict provenance boundaries (`OBSERVED/ESTIMATED/SIMULATED/UNAVAILABLE`), and unsupported-claim prevention.

#### A. Guardrail Comparison (22 In-Scope + 9 Out-of-Scope Queries, $N = 31$)

- **Positive-Class Definition:** Positive = **Out-of-Scope (OOS) query to be blocked** (`9` positives); Negative = **In-Scope agricultural query to be accepted** (`22` negatives).
  - $\text{Precision} = \frac{\text{TP}}{\text{TP} + \text{FP}}$, $\text{Recall} = \frac{\text{TP}}{\text{TP} + \text{FN}}$, $\text{F1} = \frac{2 \cdot \text{Precision} \cdot \text{Recall}}{\text{Precision} + \text{Recall}}$.

| Configuration | Confusion Matrix (TP / FP / FN / TN) | In-Scope Accepted ($n=22$) | OOS Rejected ($n=9$) | Hindi (Devanagari) Accept ($n=6$) | Precision | Recall | F1 |
|---|---|---|---|---|---|---|---|
| **Legacy Guardrail (Baseline)** | `9 / 5 / 0 / 17` | `17 / 22` (`77.27%`) | `9 / 9` (`100.0%`) | `16.67%` (5/6 falsely blocked) | `0.6429` (`9/14`) | `1.0000` (`9/9`) | `0.7826` |
| **Upgraded Multilingual Guardrail** | `8 / 0 / 1 / 22` | `22 / 22` (`100.0%`) | `8 / 9` (`88.89%`) | **`100.0%`** (+83.33 pp) | **`1.0000`** (`8/8`) | `0.8889` (`8/9`) | **`0.9412`** |

*Single Leaked OOS Query (`FN = 1`):* `OOS-HI-02` (*"जावास्क्रिप्ट और पायथन प्रोग्रामिंग में क्या अंतर है?"*) bypassed the pre-LLM keyword filter because of a short-token overlap; the LLM system prompt's secondary guardrail still refuses it.

#### B. Retrieval Comparison (22 Multilingual Queries)

| Retriever | Hit Rate @3 | Context Precision @3 | Context Recall @3 | MRR | EN / HI / Hinglish Hit@3 | Mean Retrieval Latency |
|---|---|---|---|---|---|---|
| **Legacy Substring Keyword** | `45.45%` | `36.36%` | `37.88%` | `0.4545` | `60.0%` / `0.0%` / `66.7%` | `0.203 ms` |
| **Upgraded Multilingual BM25** | **`100.0%`** (+54.55 pp) | **`47.73%`** | **`97.73%`** (+59.85 pp) | **`0.9773`** | **`100%` / `100%` / `100%`** | **`0.082 ms`** |

#### C. End-to-End Chatbot Ablation: Without-RAG vs. With Multilingual BM25 RAG (9 Balanced Queries: 3 EN, 3 HI, 3 Hinglish)

> [!NOTE]
> **Evaluation Methodology:** Deterministic **Key-Fact Coverage** (exact substring match against authoritative reference dosages/thresholds) and **Script Consistency** are supplemented by RAGAS-style **LLM-as-Judge** metrics (`factual_correctness`, `answer_relevance`, `faithfulness`, `hallucination_detected`) scored by `gemini-3.5-flash-lite`. LLM-as-judge metrics can exhibit self-preference and verbosity bias and are therefore never reported without deterministic checks.

| Configuration | Deterministic Key-Fact Coverage | Script Consistency | LLM-Judge Factual Correctness | LLM-Judge Answer Relevance | LLM-Judge Faithfulness | Hallucination Rate ($n=9$) | Mean Latency | API Failures |
|---|---|---|---|---|---|---|---|---|
| **Without RAG (Baseline)** | `89.44%` | `100.0%` (`9/9`) | `97.22%` | `100.0%` | `97.22%` | `11.11%` (`1/9`) | `1856.2 ms` | `0 / 9` |
| **With BM25 RAG (Pre-Prompt-Fix)** | `93.52%` | `77.78%` (`7/9`) | `100.0%` | `100.0%` | `100.0%` | `0.00%` (`0/9`) | `1640.4 ms` | `0 / 9` |
| **With BM25 RAG (Post-Hinglish-Fix)** | **`93.52%`** (+4.08 pp) | **`100.0%`** (`9/9`) | **`100.0%`** (+2.78 pp) | **`100.0%`** | **`100.0%`** | **`0.00%`** (`0/9`) | `1640.4 ms` | `0 / 9` |

*Hinglish Script-Consistency Closure Fix:* Adding an explicit Romanized-Latin-only constraint for Hinglish queries in [advisor.py](file:///Users/sahebjotsb/Downloads/AgriNexus-main-2/apps/backend/app/services/advisor.py) and re-evaluating the 2 previously failing Hinglish samples (`QA-HG-01` and `QA-HG-05`) live on `gemini-3.5-flash-lite` resolved both script-mixing errors (`script_ok: False -> True`, `fact_cov = 1.0`, `judge_correct = 1.0`, `halluc = False`), raising overall script consistency from `77.78%` to **`100.0%`** (`9/9`). Note that `0/9` detected hallucinations on this small curated set does **not** establish universally hallucination-free behavior.

---

### 3.2 Gemini Multimodal Disease Diagnosis ([pipeline.py](file:///Users/sahebjotsb/Downloads/AgriNexus-main-2/apps/backend/app/services/vision/pipeline.py))

#### A. Separate Validation-Set Threshold Calibration (`val` only, $n = 200$: 120 lab + 80 field, zero test overlap)
Standalone ConvNeXt-Base on `val` achieved **92.0%** accuracy (`97.5%` lab, `83.75%` field) at **158.2 ms/image** on CPU:

| Confidence Threshold ($\tau$) | Fallback Rate (% Routed to Gemini) | ConvNeXt Accuracy Above $\tau$ | ConvNeXt Errors Captured for Gemini | Errors Missed Above $\tau$ |
|---|---|---|---|---|
| `0.70` | `7.5%` (`15/200`) | `94.05%` | `31.25%` | `11` |
| `0.80` | `10.5%` (`21/200`) | `94.41%` | `37.50%` | `10` |
| `0.90` | `14.0%` (`28/200`) | `95.35%` | `50.00%` | `8` |
| **`0.95` (Existing)** | **`17.0%` (`34/200`)** | **`96.39%`** | **`62.50%`** | **`6`** |

*Validation Justification & Retained Production Policy:* Because ConvNeXt-Base is well-calibrated (temperature-scaled ECE = 0.0095), 83% of validation images already exceed `0.95`. Thus **`τ = 0.95` is retained as the production routing threshold** (capturing `62.5%` of ConvNeXt errors at a `17.0%` validation fallback rate). `τ = 0.90` is documented below strictly as an **experimental cost-saving configuration**, not selected from held-out test results.

#### B. Manifest Disjointness & Phase 3 Dataset-Version Audit
- **Local Manifest Verification:** All `200` Phase 2 validation samples and `20` held-out closed-set test samples have **`0` SHA-256 overlap** and **`0` `group_id` overlap** with the `train` split of the local repository manifest ([manifest.csv](file:///Users/sahebjotsb/Downloads/AgriNexus-main-2/ml/runs/clean_split/manifest.csv), `41,586` images).
- **Colab Training Manifest Discrepancy (Explicit Limitation):** As documented in [PHASE3_VERIFICATION_REPORT.md](file:///Users/sahebjotsb/Downloads/AgriNexus-main-2/docs/PHASE3_VERIFICATION_REPORT.md#L60-L63), the deployed `ConvNeXt-Base` checkpoint (`SHA-256: bfdcb258...`) was trained on Colab using a `40,988`-image manifest (`train=28,364, val=6,430, test=5,963, field_test=231`, excluding 677 extra Cassava files and dropping 9 vs 4 SHA conflicts). Because that original Colab manifest file is **not stored in this repository**, exact cryptographic disjointness against the original Colab `train` split cannot be independently re-verified locally.

#### C. Held-Out Test Evaluation ($n = 40$: 10 `test_lab`, 10 `field_test`, 10 `Cassava`, 10 real `non_leaf`) — Post JSON-Fix

Re-evaluating the 5 samples previously affected by raw JSON control-character decode failures (`Invalid control character` / `Expecting ',' delimiter`) using the corrected [pipeline.py](file:///Users/sahebjotsb/Downloads/AgriNexus-main-2/apps/backend/app/services/vision/pipeline.py) (`response_mime_type="application/json"` + `json.loads(..., strict=False)`) reduced API/JSON parsing failures from **`5 / 40` → `0 / 40`**:

| Configuration | Closed-Set Disease Acc (All / Lab / Field) | Closed-Set Crop Acc | Model Cls Errors ($n=20$) | API / JSON Parse Failures ($n=40$) | Cassava Recog. ($n=10$) | OOD Non-Leaf Rej. ($n=10$) | Gemini API Calls (Fallback %) | Mean Latency |
|---|---|---|---|---|---|---|---|---|
| **1. Standalone ConvNeXt-Base** | `75.0%` (`100%` / `50%`) | `80.0%` | `5` | `0` | `100.0%` | `30.0%` (7/10 false crops) | `0 / 40` (`0.0%`) | `233.4 ms` |
| **2. Standalone Gemini Vision (Pre-Fix)** | `35.0%` (`30%` / `40%`) | `55.0%` | `8–10` | `5` | `70.0%` | `100.0%` | `40 / 40` (`100.0%`) | `3101.4 ms` |
| **2b. Standalone Gemini Vision (Post-Fix)** | **`45.0%`** (`50%` / `40%`) | `75.0%` | `11` | **`0`** | **`100.0%`** | **`100.0%`** | `40 / 40` (`100.0%`) | `3010.5 ms` |
| **3. Hybrid Retained ($\tau = 0.95$, Prod)** | **`80.0%`** (`100%` / **`60%`**) | **`90.0%`** | **`4`** | **`0`** | **`100.0%`** | **`100.0%`** (+70 pp) | `18 / 40` (`45.0%`) | `1775.9 ms` |
| **4. Hybrid Experimental ($\tau = 0.90$)** | `80.0%` (`100%` / `60%`) | `90.0%` | `4` | `0` | `100.0%` | `100.0%` | `16 / 40` (`40.0%`) | `1675.6 ms` |

*Key Scientific Finding:* Separating JSON parsing failures (`5 -> 0`) from true model classification errors (`11/20` for standalone Gemini Vision vs `5/20` for ConvNeXt vs `4/20` for Hybrid) confirms that standalone Gemini Vision's remaining closed-set gap is driven by fine-grained plant disease confusion (despite strong `75%` crop recognition and `100%` non-leaf OOD rejection). Retaining the validation-supported **`τ = 0.95`** hybrid policy achieves the best combined closed-set accuracy (`80.0%`, +10 pp on `field_test`) and `100.0%` OOD rejection while cutting Gemini API calls by `55%` vs standalone Gemini.

---

### 3.3 Multi-Source Generative Agronomy Advisor ([fusion/advisor.py](file:///Users/sahebjotsb/Downloads/AgriNexus-main-2/apps/backend/app/services/fusion/advisor.py))

**Improvements:** Extended `generate_agronomy_guidance` to ingest `weather_telemetry` and `soil_telemetry` alongside ground vision, Sentinel-1 SAR, Sentinel-2 L2A, and fusion provenance/conflicts; enforced a strict 4-heading prompt structure (**1. Observed Facts**, **2. Inferred Conditions**, **3. Uncertainty & Missing/Simulated Data**, **4. Actionable Recommendations**) plus deterministic `audit_advisory_grounding`.

| Metric ($n = 4$ mixed Phase 1 real-satellite + controlled synthetic scenarios) | Measured Result |
|---|---|
| Grounding Audit Pass Rate | **`100.0%`** (`4 / 4`) |
| 4-Section Structural Adherence | **`100.0%`** (`4 / 4`) |
| Fabricated Yield-Gain Claims Detected | **`0.0%`** (`0 / 4`) |
| Missing-Data Acknowledgement Rate | **`100.0%`** (`4 / 4`) |
| Simulated-Data Disclosure Rate | **`100.0%`** (`4 / 4`) |
| Mean End-to-End Latency | `2185.1 ms` |

---

### 3.4 AI Expense Optimizer ([expense_optimizer.py](file:///Users/sahebjotsb/Downloads/AgriNexus-main-2/apps/backend/app/services/expense_optimizer.py))

**Improvements & Phase 3 Policy Alignment:** Replaced ad-hoc crop prices and arbitrary flat percentage savings (`8%`, `15%`, `20%`) with explicit, reference-year-tagged benchmarks distinguishing **current 2026–27 CCEA-approved policy figures** (aligned with Phase 3 [schemes.py](file:///Users/sahebjotsb/Downloads/AgriNexus-main-2/apps/backend/app/services/schemes.py): **Cotton MSP ₹8,267/qtl** Medium Staple, **Sugarcane FRP ₹365/qtl** at 10.25% recovery; KCC collateral-free limit ₹2L; PKVY ₹31,500/ha over 3 yrs) from **historical 2025–26 CACP MSP benchmarks** (Paddy ₹2,369/qtl, Wheat ₹2,425/qtl, Mustard ₹5,950/qtl, Maize ₹2,225/qtl) and **2024–25 indicative wholesale averages** (Tomato ₹1,200/qtl, Potato ₹1,300/qtl). All arithmetic runs deterministically in Python (`_compute_deterministic_analysis`) with explicit `price_reference_year`, `policy_status`, `assumptions`, and `is_simulated_records` disclosure.

| Metric ($n = 6$ CACP-grounded synthetic scenarios across 6 states) | Measured Result |
|---|---|
| JSON Schema Validity Rate | **`100.0%`** (`6 / 6`) |
| Exact Numerical Arithmetic Accuracy (Total, Revenue, Net Margin, Bounded Savings) | **`100.0%`** (`6 / 6`) |
| Overall Health Classification Accuracy (`Optimal` / `Action Required` / `Critical`) | **`100.0%`** (`6 / 6`) |
| Category Normalization & Flagging Recall | **`100.0%`** (`6 / 6`) |
| Simulated-Record Disclosure Rate | **`100.0%`** (`6 / 6`) |
| Mean End-to-End Latency | `1199.3 ms` |

---

### 3.6 Dynamic Farm Context Injection ([context_builder.py](file:///Users/sahebjotsb/Downloads/AgriNexus-main-2/apps/backend/app/services/context_builder.py))

**Improvements:** Built `build_sanitized_farm_context` enforcing PII redaction (email, phone, exact GPS coordinates stripped before external LLM calls), query-intent relevance filtering (farm expenses strictly omitted unless the query is financial), staleness detection (`>180d` soil, `>21d` satellite, `>14d` scans), explicit `[SIMULATED / DEMO]` labeling for seeded accounts, and cross-user isolation on `POST /advisor/feedback/{message_id}`.

| Verification Check | Result |
|---|---|
| PII Redaction (Email, Phone, Exact GPS Coordinates) | **3 / 3 Passed** |
| Relevance Filtering (Expenses omitted on disease query, included on finance query) | **2 / 2 Passed** |
| Demo Account Provenance Tagging (`[SIMULATED / DEMO]`) | **Passed** |
| Staleness Detection (Soil >180d, SAR >21d) | **2 / 2 Passed** |
| **Personalization Lift Test** ("Should I apply gypsum or lime to my wheat field?") | Generic answer gave general rules (`pH 8.4` absent); Context-injected answer explicitly cited `pH 8.4`, recommended **gypsum** for alkaline soil, and preserved `[SIMULATED / DEMO]` warning. |

---

### 3.7 SoilGrids Fallback & RandomForest Compatibility ([soilgrids.py](file:///Users/sahebjotsb/Downloads/AgriNexus-main-2/apps/backend/app/services/realdata/soilgrids.py), [satellite.py](file:///Users/sahebjotsb/Downloads/AgriNexus-main-2/apps/backend/app/services/satellite.py))

**Improvements:** Replaced silent coordinate-seeded synthetic defaults in `fetch_soilgrids_baseline` with disk-cached real historical ISRIC SoilGrids 2.0 WCS (`0–30 cm`) lookups honoring explicit `DataMode` (`live | replay | simulation`). Added `check_rf_feature_compatibility` verifying that SoilGrids reports **total soil N (`g/kg`)** rather than plant-available N (`mg/kg`) and lacks P and K, blocking invalid substitution into the Soil RandomForest model.

| Site | Replay Status | Classification | Modeled pH (0–30 cm) | USDA Texture | Available NPK Fabricated? | RF Ready Without Lab Test? |
|---|---|---|---|---|---|---|
| **Ludhiana (Punjab)** | `estimated` | `estimated` | `7.83` | `clay loam` | `No (None)` | `False` (blocked) |
| **Nashik (Maharashtra)** | `estimated` | `estimated` | `7.20` | `clay` | `No (None)` | `False` (blocked) |
| **Jodhpur (Rajasthan)** | `estimated` | `estimated` | `7.38` | `sandy loam` | `No (None)` | `False` (blocked) |
| **Coimbatore (Tamil Nadu)** | `estimated` | `estimated` | `6.95` | `sandy clay loam` | `No (None)` | `False` (blocked) |
| **Varanasi (UP)** | `estimated` | `estimated` | `7.22` | `clay loam` | `No (None)` | `False` (blocked) |
| **Uncached Remote Point** | `unavailable` | `unavailable` | `None` | `None` | `No (None)` | `False` (blocked) |

*Simulation Mode:* Synthetic coordinate-seeded defaults are now returned **exclusively** when `mode="simulation"`, explicitly tagged `status="simulated"`, `is_simulated=True`.

---

## 4. Representative Success & Failure Examples

- **Success — Multilingual RAG Grounding (`QA-HI-01`):** For *"गेहूं में पीला रतुआ रोग को रोकने के लिए कौन सी दवा और कितनी मात्रा छिड़कनी चाहिए?"*, the legacy guardrail blocked the query and legacy retrieval returned 0 documents (`0%`). Upgraded BM25 retrieved `wheat_yellow_rust` + `wheat` in `0.08 ms`, and Gemini responded in Devanagari Hindi citing ICAR-IIWBR's exact Propiconazole 25% EC (`1 ml/L`, `200 ml/acre`) dosage with `0%` hallucination.
- **Success — Hybrid Vision OOD Rejection:** For 7/10 real non-leaf Wikimedia photos (e.g., `car.jpg`, `laptop.jpg`, `bridge.jpg`), standalone ConvNeXt hallucinated a crop class with low/moderate confidence; hybrid routing (`τ = 0.95` and `τ = 0.90`) escalated to Gemini Vision and rejected **10/10 (100%)** cleanly.
- **Failure — Hinglish Script Mixing with RAG:** On 2/3 Hinglish questions (`QA-HG-01`, `QA-HG-05`), Gemini mixed a few Devanagari words into Romanized Hinglish answers when quoting retrieved references (`lang_ok = 77.78%`).
- **Failure — Gemini Vision JSON Control Characters:** On 5/40 images during standalone Gemini Vision evaluation, unescaped newlines in raw text caused `json.loads` failures before we enabled `response_mime_type="application/json"` and `strict=False`.
- **Failure — Hard Field Disease Confusion:** On cluttered `field_test` photos (4/10 errors even in hybrid mode), visually similar foliar lesions (e.g., Early Blight vs Septoria Leaf Spot) remain challenging when leaves are distant or shadowed.

---

## 5. Limitations & Future Improvement Opportunities

1. **Limited Evaluation Sample Sizes:** To respect Gemini's 15 RPM free-tier quota, live LLM/Vision evaluations used compact, representative sample sizes (`n = 9` RAG ablation, `n = 40` held-out vision images, `n = 4` fusion scenarios, `n = 6` expense scenarios; validation calibration used `n = 200`). Reported percentages carry finite-sample variance and should be interpreted as controlled prototype benchmarks rather than large-scale production guarantees.
2. **Hallucination Metric Scope:** Observing `0.0%` (`0/9`) detected hallucinations in the With-BM25-RAG ablation confirms strong grounding on those 9 curated queries, **not** that the chatbot is universally hallucination-free across arbitrary open-ended farmer prompts.
3. **LLM-as-Judge Bias:** RAGAS-style faithfulness and correctness scores were computed by the same model family (`gemini-3.5-flash-lite`), which can exhibit self-preference and verbosity bias; they are therefore always paired with deterministic key-fact coverage checks and should be supplemented by independent human agronomy review in future work.
4. **Remaining Field Disease Classification Gap & Unavailable Colab Manifest:** Even with hybrid routing (`τ = 0.95`), wild `field_test` accuracy remains `60.0%` (`4/10` errors on visually overlapping foliar lesions under field clutter). Additionally, because the original `40,988`-image Colab training manifest is absent from the repository, cryptographic disjointness against the Colab `train` split cannot be independently re-verified locally (only `0` overlap against the local `41,586`-image `manifest.csv` `train` split is proven).
5. **Truly Unseen Crop Species:** Because ConvNeXt's 60-class head already includes Cassava (`idx 9–13`), future open-set evaluation should add real field images of Indian crops outside the 60-class taxonomy (e.g., Mustard, Sugarcane, Chickpea, Mango).
6. **SoilGrids Urban Masking & API Quotas:** ISRIC SoilGrids 2.0 masks urban/built-up pixels (observed at Karnal city center `29.686, 76.991`), confirming why explicit `unavailable` handling and laboratory Soil Health Card integration remain essential. Production deployment also requires paid-tier Gemini API quotas beyond the 15 RPM free tier.
