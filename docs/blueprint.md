# Multi-Agent Financial Statement Extraction System
## Hackathon Architecture Blueprint

**Purpose:** Accept audited financial statements (PDF / Excel / image), orchestrate a team of LLM agents to extract balance-sheet line items across 2–3 fiscal years, validate and reconcile the numbers, apply user-defined formulas, and emit a downloadable Excel workbook.

**Hard rules baked into every agent:**
1. Never infer, interpolate, or fabricate missing data — output `MISSING` with a flag instead.
2. Preserve original currency, unit scale (thousands/millions), and fiscal year-end dates exactly as printed.
3. Every extracted value must carry provenance (file, page/sheet, table/cell, raw text snippet).

---

## 1. Workflow Diagram — Agent Interactions & Data Flow

```
                                ┌───────────────────────────┐
                                │        USER (UI)         │
                                │  upload files + formulas │
                                └─────────────┬─────────────┘
                                             │ files[] (pdf/xlsx/png/jpg)
                                             ▼
┌──────────────────────────────────────────────────────────────────────────┐
│  STAGE 0 — INGESTION SERVICE (deterministic Python, no LLM)                │
│  • hash + dedupe files      • detect type (magic bytes, not extension)     │
│  • split PDFs into pages    • classify page: native-text vs scanned-image  │
│  • write job manifest JSON to local job store                              │
└──────────────┬──────────────────────┬───────────────────────┬──────────────┘
               │ native-text PDF     │ scanned PDF / image   │ Excel
               ▼                     ▼                       ▼
      ┌────────────────┐    ┌────────────────┐     ┌────────────────┐
      │ PDF PARSER     │    │ OCR PARSER     │     │ EXCEL PARSER   │
      │ AGENT          │    │ AGENT          │     │ AGENT          │
      │ (pdfplumber /  │    │ (Tesseract or  │     │ (openpyxl +    │
      │  PyMuPDF +LLM) │    │  PaddleOCR+LLM)│     │  LLM)          │
      └───────┬────────┘    └───────┬────────┘     └───────┬────────┘
              └──────────────┬───────┴────────────────┬───────┘
                             ▼                      │
              STAGE 1 output: normalized "Document Blocks"
              (per-page text + reconstructed tables + coordinates)
                             │
                             ▼
┌──────────────────────────────────────────────────────────────────────────┐
│  STAGE 2 — LOCATOR AGENT                                                   │
│  Finds the statement pages: Balance Sheet / Statement of Financial         │
│  Position, Income Statement, Notes. Tags fiscal years, currency, unit      │
│  scale ("AED '000"), year-end dates, audit opinion page.                   │
└──────────────┬──────────────────────────────────────────────────────────────┘
               ▼
┌──────────────────────────────────────────────────────────────────────────┐
│  STAGE 3 — EXTRACTION AGENTS (run in parallel, 2 independent passes)       │
│  Pass A: table-structured extraction (works on reconstructed tables)       │
│  Pass B: text-context extraction (works on raw page text)                  │
│  Both emit the same canonical JSON schema (see §3 schema).                 │
└──────────────┬──────────────────────────────────────────────────────────────┘
               ▼
┌──────────────────────────────────────────────────────────────────────────┐
│  STAGE 4 — VALIDATOR / RECONCILER AGENT                                    │
│  • merge Pass A + Pass B → consensus & confidence scores (§4)              │
│  • cross-document contradiction detection (§5)                            │
│  • accounting-identity checks (Assets = Liabilities + Equity, etc.)        │
│  • emit flags: MISSING, UNCLEAR, CONFLICT, IDENTITY_MISMATCH               │
└──────────────┬──────────────────────────────────────────────────────────────┘
               ▼
┌──────────────────────────────────────────────────────────────────────────┐
│  STAGE 5 — FORMULA ENGINE (deterministic, no LLM)                          │
│  Parses user formula definitions, resolves canonical keys per fiscal       │
│  year, evaluates safely (simpleeval), propagates flags                     │
│  (any input MISSING → result MISSING).                                     │
└──────────────┬──────────────────────────────────────────────────────────────┘
               ▼
┌──────────────────────────────────────────────────────────────────────────┐
│  STAGE 6 — EXCEL WRITER (openpyxl)                                         │
│  Sheet 1: Extracted Data (years as columns, provenance + confidence)       │
│  Sheet 2: Ratios/Formulas (native Excel formulas referencing Sheet 1)      │
│  Sheet 3: Flags & Audit Trail    Sheet 4: Raw provenance snippets          │
└──────────────┬──────────────────────────────────────────────────────────────┘
               ▼
                     Download link + on-screen summary to user
```

**Data flow contract:** every stage reads and writes JSON to a shared job directory (`jobs/<job_id>/stage_N.json`). This makes each stage independently testable and re-runnable — critical when a hackathon demo breaks mid-pipeline: you re-run one stage, not the whole job.

**Orchestration model:** a simple sequential state machine with parallel fan-out inside Stage 1 (one parser per file) and Stage 3 (Pass A ∥ Pass B). No agent talks to another agent directly; all communication is through the typed JSON artifacts. This "blackboard" pattern beats free-form agent chat for reliability and debuggability.

---

## 2. Agent Role Prompts

All extraction agents share a **common system preamble** prepended to their role prompt:

> You are a component in a financial data extraction pipeline for lending analysis. You must respond with valid JSON only, matching the schema provided — no prose, no markdown fences. NEVER guess, infer, estimate, or compute a value that is not explicitly printed in the source. If a value is absent, output `null` and add a flag object with reason "MISSING". If a value is present but ambiguous (smudged OCR, unclear label, overlapping columns), output your best literal reading and add a flag with reason "UNCLEAR" and an explanation. Preserve numbers exactly as printed, including negative signs shown as parentheses, e.g. (1,250) → -1250. Record the unit scale stated in the document header (e.g. "in thousands of AED") separately — do not multiply values yourself.

### 2.1 PDF Parser Agent (native-text PDFs)

> **Role:** You receive raw text and table candidates extracted by pdfplumber from one PDF page, including word coordinates.
> **Task:** Reconstruct any financial tables on this page into clean row/column structure. For each table output: title (as printed), column headers (fiscal years / dates exactly as printed), rows as `{label, values[], row_note_refs[]}`. Repair common extraction artifacts: merged cells, wrapped labels spanning two lines, subtotal indentation. Do not rename labels — keep the exact wording from the document.
> **Output schema:** `{page: int, tables: [...], loose_text: str, currency_mentions: [...], unit_scale_mentions: [...]}`

### 2.2 OCR Parser Agent (scanned PDFs / images)

> **Role:** You receive OCR output (Tesseract TSV: word, confidence, bounding box) for one page image.
> **Task:** Same as PDF Parser Agent, plus: use word-level OCR confidence to mark suspect tokens. Any numeric token with OCR confidence < 80 must be wrapped as `{"value": "...", "ocr_suspect": true}`. Common OCR confusions to watch (flag, never silently correct): 0↔O, 1↔l↔I, 5↔S, 8↔B, misplaced thousands separators.
> **Output schema:** identical to 2.1 plus `ocr_suspect` markers.

### 2.3 Excel Parser Agent

> **Role:** You receive a JSON dump of an Excel workbook (per sheet: used range, cell values, number formats, merged ranges) produced by openpyxl.
> **Task:** Identify which sheets contain financial statements vs. supporting schedules. Reconstruct each statement as in 2.1. Read displayed values, but if a cell contains a formula, report both the cached value and the formula string in provenance. Note the cell address of every reported value.

### 2.4 Locator Agent

> **Role:** You receive the full set of Document Blocks for one uploaded file.
> **Task:** Identify: (a) the page/sheet ranges of the Statement of Financial Position (Balance Sheet), Income Statement, Cash Flow Statement, and Notes; (b) all fiscal years presented and their exact year-end dates as printed (e.g. "31 December 2024"); (c) reporting currency and unit scale; (d) whether the statements are audited (look for auditor's report / opinion) and the auditor name; (e) whether figures are consolidated or standalone. If any of these cannot be determined, flag it — do not assume calendar year-end or any currency.
> **Output schema:** `{statement_map: {...}, fiscal_years: [{label, year_end_date}], currency, unit_scale, audited: bool|null, consolidation: str|null, flags: [...]}`

### 2.5 Data Extractor Agent (Pass A — table mode, and Pass B — text mode; same prompt, different input payload)

> **Role:** You receive the located Balance Sheet content (Pass A: reconstructed tables; Pass B: raw page text) plus the Locator's fiscal-year/currency metadata.
> **Task:** Extract the following canonical line items **for each fiscal year presented**:
> `cash_and_equivalents, accounts_receivable, inventory, other_current_assets, total_current_assets, total_assets, accounts_payable, short_term_debt, other_current_liabilities, total_current_liabilities, long_term_debt, total_liabilities, total_equity, retained_earnings`
> Additionally extract any **material items for lending analysis** if printed: `revenue, net_income, ebitda_if_stated, interest_expense, operating_cash_flow, related_party_receivables, related_party_payables, contingent_liabilities_noted, pledged_assets_noted`.
> For each item output: `{canonical_key, label_as_printed, value|null, fiscal_year, source: {file, page, table_title, row_index}, flags: []}`.
> Rules: map printed labels to canonical keys only when the mapping is unambiguous (e.g. "Trade and other receivables" → accounts_receivable is acceptable; "Other receivables" alone is NOT accounts_receivable — put it in an `unmapped_items` list with its printed label). Do not sum sub-items to create a total that is not printed. Do not carry a value from one year's column into another.

### 2.6 Validator / Reconciler Agent

> **Role:** You receive Pass A and Pass B extractions for all files, plus Locator metadata.
> **Task:** (1) For each (canonical_key, fiscal_year, file): compare Pass A vs Pass B values and produce a consensus record with a confidence score using the rubric provided (§4). (2) Across files: detect the same (canonical_key, fiscal_year) appearing with different values and classify per the contradiction protocol (§5). (3) Run arithmetic identity checks listed below; report each as PASS / FAIL(diff) / SKIPPED(missing inputs). (4) Never alter an extracted value to force an identity to pass — report the mismatch.
> **Identity checks:** `total_assets ≈ total_liabilities + total_equity` (tolerance: 1 unit for rounding); `total_current_assets ≥ cash + AR + inventory components printed within it`; comparative-year consistency (FY2023 column in the 2024 report vs. FY2023 column in the 2023 report).

### 2.7 Formula Applier (deterministic code, with an optional LLM "Formula Translator" front-end)

> **Formula Translator prompt (optional, only when user writes natural language):** You receive a user's natural-language metric definition and the list of canonical keys. Translate it into a formula expression using only canonical keys and operators `+ - * / ( )`. If the definition references data not in the canonical list, respond with `{"error": "UNAVAILABLE_INPUT", "missing": [...]}`. Do not invent proxies.

---
## 3. Canonical Data Schema (the contract everything shares)

```json
{
  "job_id": "j_20260718_001",
  "files": [{"file_id": "f1", "name": "ABC_FS_2024.pdf", "sha256": "..."}],
  "metadata": {
    "currency": "AED",
    "unit_scale": "thousands",
    "fiscal_years": [
      {"label": "FY2024", "year_end_date": "31 December 2024"},
      {"label": "FY2023", "year_end_date": "31 December 2023"}
    ],
    "audited": true,
    "auditor": "XYZ & Co",
    "consolidation": "consolidated"
  },
  "line_items": [
    {
      "canonical_key": "total_current_assets",
      "label_as_printed": "Total current assets",
      "values": {
        "FY2024": {
          "value": 148250,
          "confidence": 0.94,
          "flags": [],
          "provenance": [
            {"file_id": "f1", "page": 4, "table": "Statement of Financial Position",
             "row": 9, "snippet": "Total current assets   148,250   131,020",
             "pass": ["A", "B"]}
          ]
        },
        "FY2023": {"value": 131020, "confidence": 0.94, "flags": [], "provenance": ["..."]}
      }
    },
    {
      "canonical_key": "inventory",
      "values": {
        "FY2024": {"value": null, "confidence": 0.0,
                   "flags": [{"type": "MISSING", "note": "No inventory line on balance sheet; entity may be a services business — not inferred."}]}
      }
    }
  ],
  "unmapped_items": [
    {"label_as_printed": "Amounts due from related parties", "values": {"FY2024": 12400}, "provenance": ["..."]}
  ],
  "identity_checks": [
    {"check": "assets_eq_liab_plus_equity", "FY2024": "PASS", "FY2023": "FAIL", "diff_FY2023": 10}
  ]
}
```

Canonical keys are the join keys for everything downstream: consensus scoring, contradiction detection, formulas, and Excel cell placement.

---

## 4. Confidence Scoring Mechanism

Confidence is computed **deterministically in code** from observable signals — never by asking an LLM "how confident are you" (LLM self-reported confidence is poorly calibrated). Score ∈ [0, 1]:

```
confidence = base_source × agreement × validation_multiplier
```

**base_source (clarity of the source):**
| Source condition | base |
|---|---|
| Native-text PDF or Excel cell | 0.95 |
| Excel cell that is a formula (cached value) | 0.90 |
| OCR, all tokens ≥ 90 OCR confidence | 0.85 |
| OCR, any token 80–90 | 0.70 |
| OCR, any token < 80 (`ocr_suspect`) | 0.50 |

**agreement (multi-pass / multi-agent consensus):**
| Condition | factor |
|---|---|
| Pass A == Pass B exactly | 1.00 |
| Only one pass found the item | 0.80 |
| Pass A ≠ Pass B (after normalizing separators/parentheses) | 0.40 — auto-flag `UNCLEAR`, keep both candidates |

**validation_multiplier (arithmetic corroboration):**
| Condition | factor |
|---|---|
| Value participates in an identity check that PASSES | 1.05 (cap total at 0.99) |
| Participates in a FAILED identity check | 0.75 — flag `IDENTITY_MISMATCH` |
| No applicable check | 1.00 |

**Cross-document bonus:** if the same (key, year) matches across two independent files (e.g., FY2023 comparative column in both the 2023 and 2024 audited statements), multiply by 1.05 (cap 0.99). If they conflict → §5.

**Thresholds for the UI/Excel output:**
- ≥ 0.85 → green (accepted)
- 0.60–0.85 → amber (accepted, review advised)
- < 0.60 → red (value shown but marked `UNCLEAR`; excluded from formulas unless user opts in)

---

## 5. Source Validation & Contradiction Detection

**Detection:** after consensus, group all records by `(canonical_key, fiscal_year)`. Normalize before comparing: strip separators, resolve parentheses to negatives, convert to a common unit scale using each file's declared scale. Any group with > 1 distinct normalized value is a **conflict**.

**Classification & resolution protocol (in order):**

1. **Unit-scale artifact** — values differ by exactly 1,000× or 1,000,000×: almost certainly a scale-declaration error. Do NOT auto-resolve; flag `SCALE_CONFLICT` with both readings and the scale evidence from each file. (Auto-resolving scale is how lending demos produce 1000× errors.)
2. **Comparative-restatement** — the older figure in the newer report differs from the original report, and the newer report contains words like "restated"/"reclassified" near the column header or in notes: prefer the **most recent audited report's** figure, flag `RESTATED`, keep the superseded value in the audit trail.
3. **Draft vs. audited** — if one file is flagged audited and another is not: prefer audited, flag `SUPERSEDED_SOURCE` on the other.
4. **Statement vs. note disagreement within one file** — prefer the face of the statement, flag `NOTE_MISMATCH`.
5. **OCR-suspect conflict** — if exactly one side carries `ocr_suspect` and the other is native text: prefer native text, flag `OCR_OVERRIDDEN`.
6. **Unresolvable** — none of the above applies: output `value: null`, `flags: [CONFLICT]`, list all candidates with provenance, confidence 0. **The system never picks arbitrarily**, consistent with the no-inference rule. The Excel output shows both candidates side-by-side for the analyst.

Every resolution — including automatic ones — is written to the Flags & Audit Trail sheet with the rule number that fired, both values, and provenance. Nothing is silently discarded.

---

## 6. Implementation Frameworks — Recommended Stack & Justification

**Recommendation: plain Python + LangGraph for orchestration. Skip CrewAI/AutoGen.**

| Layer | Choice | Why (hackathon lens) |
|---|---|---|
| Orchestration | **LangGraph** (or plain Python state machine if the team is small) | The pipeline is a mostly-linear DAG with fan-out — LangGraph gives you retries, checkpointing per node, and visualization for the demo, without the "agents chatting" nondeterminism of CrewAI/AutoGen. If nobody knows LangGraph, a 100-line asyncio state machine over the stage JSON files is equally fine. |
| LLM access | **LiteLLM** | One interface over Groq / Gemini / Ollama — trivial fallback chains (see §9). |
| PDF text/tables | **pdfplumber** (primary), **PyMuPDF** (fast text + page rasterization), **camelot** (fallback for stubborn ruled tables) | Pure Python, pip-installable, no Java (avoid tabula-py's JVM dependency at a hackathon). |
| OCR | **Tesseract** via pytesseract (TSV mode for word confidences); **PaddleOCR** as the accuracy upgrade if time permits | Both free/open-source; Tesseract installs in one apt command. |
| Excel I/O | **openpyxl** | Reads formulas + cached values; writes native Excel formulas for the output workbook. |
| Formula evaluation | **simpleeval** (or asteval) | Safe sandboxed arithmetic — never `eval()` user input. |
| API layer | **FastAPI** | Async, quick, auto-docs for the demo. |
| UI | **Streamlit** | File-upload widget, dataframes, download button — a working UI in ~150 lines. |
| Validation models | **Pydantic v2** | Enforce the §3 schema at every stage boundary; LLM JSON that fails validation triggers one repair-retry, then a flag. |

**Why not CrewAI / AutoGen:** their value is emergent multi-agent conversation. This problem is a *pipeline* with strict schemas; conversation adds latency, token cost, and nondeterminism — the three things that kill live demos. "Multi-agent" here means *specialized roles with independent passes and a reconciler*, which the blackboard architecture delivers deterministically.

---

## 7. Recommended Free LLMs & Trade-offs

| Option | Access | Strengths for this use case | Weaknesses | Verdict |
|---|---|---|---|---|
| **Llama 3.3 70B on Groq free tier** | API, free tier (rate-limited) | Very fast inference (great for live demos), strong JSON compliance, good table reasoning | Free-tier rate limits (queue jobs; add backoff), context ~8–128k depending on endpoint | **Primary workhorse** for Extractor/Validator |
| **Gemini 1.5/2.x Flash free tier** | API, generous free quota | Native PDF/image input (can double as OCR+extraction in one shot), long context for whole statements | Rate limits; occasional over-helpfulness (may "helpfully" compute totals — your no-inference prompt must be strict) | **Primary for vision/scanned docs**; fallback text model |
| **Mistral Small / open-weights Mistral & Mixtral** | Free API tier (La Plateforme) or self-host | Solid structured output, EU-friendly | Weaker than 70B-class on messy tables | Secondary fallback |
| **Qwen 2.5 72B / 7B (open weights)** | Ollama / HF | Notably good at numeric/table tasks among open models | Self-hosting a 72B needs GPU you won't have at a hackathon; 7B fits a laptop but drops accuracy | 7B via Ollama as **offline emergency fallback** |
| **Llama 3.1 8B local (Ollama)** | Local | Zero network dependency — demo survives dead WiFi | Materially worse extraction accuracy; keep tasks small (one table at a time) | Emergency fallback only |
| **GPT-4o "free tier" (ChatGPT)** | Chat UI only | — | No free *API* access; unusable for a pipeline | Exclude |
| Llama 2 | Open weights | — | Obsolete; poor JSON reliability vs Llama 3.x | Exclude |

**Trade-off summary:** accuracy (Gemini Flash / Llama-70B) vs. speed (Groq is fastest) vs. reliability (local Ollama never rate-limits you). The pipeline should treat the model as a config value per agent role — Extractors on Groq Llama-70B, OCR-page understanding on Gemini Flash, everything falling back down the chain in §9.

---

## 8. Free Tools & APIs

| Need | Tool | Notes |
|---|---|---|
| OCR | **Tesseract** (pytesseract, `--oem 1 --psm 6`, TSV output) | Word-level confidences feed §4 scoring. Preprocess with OpenCV (deskew, binarize) for +accuracy. |
| OCR (better tables) | **PaddleOCR / PP-Structure** | Table structure recognition; heavier install — stretch goal. |
| PDF parsing | **pdfplumber, PyMuPDF, camelot** | All pip-installable, MIT/AGPL-friendly for a demo. |
| Web search (auditor lookup, currency sanity checks) | **DuckDuckGo — `ddgs` Python package** | No API key. Use sparingly; unofficial and can throttle. |
| Email delivery of the Excel | **SendGrid free tier** (100 emails/day) | One REST call with base64 attachment. Alternative with zero signup friction: plain SMTP via a Gmail app password. |
| Market/company data enrichment | **Financial Modeling Prep free tier** (~250 req/day) | Optional: benchmark ratios for listed peers. **Do not** use it to fill missing extracted values — no-inference rule. Alternatives: Alpha Vantage free (25/day), yfinance (unofficial). |
| Currency reference | **exchangerate.host / frankfurter.app** | Free, keyless — only for *display* conversion, never mutate extracted values. |
| Job queue / state | Filesystem JSON + SQLite | Zero infra. Do not stand up Redis/Postgres for a hackathon. |

---

## 9. Deployment Considerations (Hackathon Mode)

**Speed of setup (target: running skeleton in < 1 hour):**
- One repo, one `requirements.txt`, one `Dockerfile` (python:3.12-slim + `apt install tesseract-ocr`).
- Local-first: `streamlit run app.py` is the demo. Deploy to **Hugging Face Spaces** (free, Docker support, Tesseract installable) or Streamlit Community Cloud only if you must show a public URL.
- All secrets (Groq/Gemini/SendGrid keys) via `.env`; commit a `.env.example`.

**Cost:** $0 — Groq free tier + Gemini free tier + Tesseract + SendGrid free + HF Spaces free. Guard rate limits: global token-bucket limiter in the LiteLLM config, and cache every LLM call keyed on (prompt hash) so re-running a demo job costs zero quota.

**Reliability / fallback strategy (the section that saves your demo):**
1. **Model fallback chain** (via LiteLLM router): Groq Llama-70B → Gemini Flash → Mistral free → local Ollama 8B. Trigger on 429/5xx/timeout.
2. **Parser fallback chain:** pdfplumber tables → camelot → rasterize page (PyMuPDF) → OCR path. A native PDF that defeats table extraction is just treated as an image.
3. **JSON repair loop:** Pydantic validation failure → one retry with the validation error appended → then flag the block `PARSER_FAILED` and continue. The pipeline must never crash on one bad page.
4. **Checkpointing:** every stage persists JSON; the UI has a "resume job" button.
5. **Canned demo job:** pre-run one job and keep its artifacts committed. If WiFi dies on stage, replay from checkpoints — the demo still shows the full flow.
6. **Timeouts everywhere:** 60s per LLM call, 5 min per job; surface partial results with flags rather than spinning.

---

## 10. User-Defined Formulas — How the System Accepts & Applies Them

**Definition format (YAML or the UI form), referencing canonical keys only:**

```yaml
formulas:
  - name: Current Ratio
    key: current_ratio
    expression: total_current_assets / total_current_liabilities
    format: "0.00x"
  - name: Working Capital
    key: working_capital
    expression: total_current_assets - total_current_liabilities
    format: "#,##0"
  - name: Quick Ratio
    key: quick_ratio
    expression: (cash_and_equivalents + accounts_receivable) / total_current_liabilities
  - name: Leverage
    key: debt_to_equity
    expression: total_liabilities / total_equity
```

Natural-language input ("gearing = total debt over equity") goes through the Formula Translator agent (§2.7) and is echoed back for user confirmation before use.

**Application rules (deterministic engine):**
1. Validate expression: only canonical keys, numbers, `+ - * / ( )`. Reject anything else (no functions, no attribute access) — evaluate with **simpleeval**.
2. Evaluate **per fiscal year**, using consensus values with confidence ≥ 0.60 (user-adjustable threshold).
3. **Flag propagation:** any input `MISSING`/`CONFLICT` → result is `MISSING` with a note listing the missing inputs. Never substitute zero. Division by zero → `UNDEFINED` flag.
4. **Dual write to Excel:** the computed value goes in the audit trail, but Sheet 2 cells contain **native Excel formulas** referencing Sheet 1 cells (e.g. `='Extracted Data'!C5/'Extracted Data'!C9`) so the analyst can trace and edit live.
5. Result confidence = min(confidence of inputs), displayed alongside.

---

## 11. Example End-to-End Workflow

**Scenario:** A credit analyst uploads `ABC_Trading_FS_2024.pdf` (audited, native text, FY2024 with FY2023 comparatives, "AED '000") and `ABC_Trading_FS_2023_scan.pdf` (scanned image, FY2023 with FY2022 comparatives), defines Current Ratio and Working Capital, clicks **Run**.

1. **Ingestion (t≈2s):** types detected; 2024 file → native-text route; 2023 scan → OCR route. Manifest written: `jobs/j_001/stage_0.json`.
2. **Parsing (t≈40s, parallel):** pdfplumber + PDF Parser Agent reconstruct the 2024 balance sheet table. Tesseract runs on the 2023 scan; word "Inventorles" and the digit string `2S,410` come back with OCR confidence 62 → OCR Parser Agent marks `ocr_suspect`.
3. **Locator (t≈10s/file):** File 1 → Balance Sheet p.4, currency AED, scale thousands, year-ends 31 Dec 2024 / 31 Dec 2023, audited ✓ (XYZ & Co, p.1–2). File 2 → Balance Sheet p.3, AED '000, 31 Dec 2023 / 31 Dec 2022, audited ✓.
4. **Extraction (t≈30s, Pass A ∥ Pass B per file):** e.g. File 1, FY2024: cash 41,300; AR 58,900; inventory 25,600; total current assets 148,250; total current liabilities 96,400; total liabilities 152,800; equity 87,300; AP 47,200. `unmapped_items`: "Amounts due from related parties 12,400" (kept, not forced into AR). FY2022 comes only from File 2's comparative column.
5. **Validation:** Pass A = Pass B on all File 1 items → base 0.95 × 1.0. Identity check FY2024: 240,100 = 152,800 + 87,300 ✓ → ×1.05 → confidence 0.99 (capped). Cross-document check on FY2023: File 1 comparative inventory = 25,410; File 2 OCR read `2S,410` — suspect token; rule 5 fires → prefer native-text 25,410, flag `OCR_OVERRIDDEN`, confidence 0.85. FY2022 `accounts_payable` not separately printed (merged into "Trade and other payables") — mapped per rules? Label ambiguous → `unmapped_items` + `MISSING` flag on accounts_payable FY2022. Nothing inferred.
6. **Formulas:** Current Ratio FY2024 = 148,250 / 96,400 = 1.54x; FY2023 = 1.47x; FY2022 computed only if both inputs present, else `MISSING (total_current_liabilities unavailable)`. Working Capital FY2024 = 51,850 (AED '000).
7. **Excel Writer (t≈3s):** `ABC_Trading_analysis.xlsx` —
   - *Extracted Data*: rows = canonical items (label-as-printed alongside), columns = FY2022/FY2023/FY2024, each cell color-coded by confidence, comment = provenance snippet; header rows state currency AED, units '000, year-end dates.
   - *Ratios*: live Excel formulas referencing Sheet 1.
   - *Flags & Audit Trail*: the `OCR_OVERRIDDEN` event with both candidate values, the FY2022 `MISSING` items, identity-check results.
   - *Provenance*: file/page/row + raw snippets per value.
8. **Delivery:** Streamlit shows the summary table + red/amber/green flags, offers **Download Excel**, and optionally emails it via SendGrid. Total wall time ≈ 1.5–2 min.

---

## 12. UI Specification — Built for a Finance User, Not a Developer

The UI is the only entry point to the system. The persona is a credit analyst / financial person: no JSON, no API calls, no config files. Everything in §1–§11 sits behind five screens.

**Screen 1 — Upload.**
- Drag-and-drop zone accepting `.pdf, .xlsx, .xls, .png, .jpg` (multi-file). Per-file card shows: detected type, page count, and a "native text ✓ / scanned → will OCR" badge so the analyst knows a scan will take longer and score lower confidence.
- Optional fields per file: entity name and "statement year" label (free text, used only for display grouping — pipeline still reads the real dates from the document).
- Guardrails: reject password-protected PDFs with a plain-language message ("This PDF is locked — please upload an unlocked copy"); warn (not block) on files > 25 MB; dedupe by hash with "You already uploaded this file."

**Screen 2 — Calculations & Formula Library (optional, can be skipped).**

The analyst can bring formulas in three ways, all landing in the same validated library:

*(a) Bulk upload — "upload all my calculations at once."*
- A second drag-and-drop zone (distinct from Screen 1, labeled "Upload calculations — not financial statements"; the ingestion type-detector routes a misplaced financial statement back to Screen 1 with a friendly message rather than trying to parse it as formulas).
- Accepted formats: `.xlsx` / `.csv` in the provided template, or `.yaml` for technical users.
- **Download template** button produces `calculation_template.xlsx` with two sheets:
  - *Calculations*: columns `Metric Name | Expression | Number Format | Notes`. Expressions may use canonical keys (`total_current_assets / total_current_liabilities`) **or plain English** ("current assets divided by current liabilities") — English rows are routed through the Formula Translator (§2.7).
  - *Available Items* (read-only reference): every canonical key with its plain-English description, so the analyst can copy-paste keys without memorizing them.
- On upload, each row passes the validation pipeline: parse → resolve keys (exact key match, else Translator, else fuzzy-suggest) → simpleeval dry-run against dummy values → duplicate-name check against the library.
- Results render as a per-row status table: ✅ Valid (expression echoed back in pill form) · ⚠️ Needs confirmation (Translator output or fuzzy key match — analyst confirms with one click) · ❌ Error ("Unknown item 'net debt' — closest available: short_term_debt + long_term_debt − cash_and_equivalents; edit or remove"). Rows are fixable inline; nothing enters the library unconfirmed, and no invalid row blocks the valid ones.

*(b) Interactive builder* — metric name + expression composed by picking canonical items from a dropdown and operator buttons; the analyst never types `total_current_assets` by hand. Live preview evaluates against the current job's extracted values if extraction has already run.

*(c) Natural-language box* — "describe the ratio in words," routed through the Formula Translator (§2.7); the translated expression is echoed back in dropdown-pill format for one-click confirm/edit.

*Library behavior (applies to all three):*
- Ships with a default lending pack pre-ticked (Current Ratio, Quick Ratio, Working Capital, Debt/Equity), so skipping this screen still yields a useful workbook.
- Confirmed formulas persist as named **packs** in SQLite (e.g. "SME term-loan pack v2") and are reusable across jobs — the analyst uploads calculations once, not per statement. Packs are exportable back to the same template format for sharing.
- Each formula stores: name, key (slugified), expression, number format, author, created/edited timestamps; edits create a new version so an old job's workbook remains reproducible.
- Guardrails: only canonical keys, numbers, and `+ - * / ( )` (rejected otherwise — no Excel functions, no free code); duplicate metric names prompt "replace / keep both (rename)"; circular references between user metrics are rejected at save time.

**Screen 3 — Progress.**
- Stage checklist mirroring §1 (Reading files → Finding statements → Extracting → Checking → Building Excel) with per-file status. Wording is analyst-language, not pipeline-language ("Checking the numbers add up", not "Stage 4 reconciler").
- Failures degrade gracefully on-screen: "Page 7 couldn't be read — continuing without it (see Flags)".

**Screen 4 — Review & Approve (the human-in-the-loop step; this is the demo's money shot).**
- The extracted table exactly as it will appear in Excel: canonical items as rows, fiscal years as columns, red/amber/green confidence coloring, currency/scale/year-end banner on top.
- Clicking any value opens a side panel: the source snippet (page image crop or text excerpt), provenance, and the flag explanation. For `CONFLICT` and `UNCLEAR` cells, both candidates are shown as radio buttons plus a manual-entry box.
- Analyst actions: **Accept**, **Override** (typed value recorded as `ANALYST_OVERRIDE` in the audit trail — the extracted value is never deleted), or **Leave flagged**. Overrides set confidence display to "manual".
- Unmapped items (§2.5) appear in a tray: the analyst can drag one onto a canonical row ("Trade and other payables" → accounts_payable), recorded as `ANALYST_MAPPED`. This is how ambiguity gets resolved by a human instead of by inference — the UI is the enforcement mechanism for the no-inference rule, not a workaround to it.
- "Recalculate formulas" re-runs Stage 5 only (checkpointing from §9 makes this instant).

**Screen 5 — Results.**
- Ratio cards per fiscal year, the flags summary, **Download Excel**, and optional "Email me the workbook" (SendGrid, §8).

**Implementation notes:** all five screens are Streamlit-native (file_uploader, status, data_editor, popover/expander, download_button) — no custom frontend needed for the hackathon. Session state holds only the job_id; everything else reads from the job's JSON artifacts, so a browser refresh resumes cleanly. If the team outgrows Streamlit post-hackathon, the screens map 1:1 onto a FastAPI backend + React frontend without touching the pipeline.

**Audit-trail consequence:** analyst actions (override, mapping, conflict pick) become first-class events in the Flags & Audit Trail sheet with a timestamp and the value they replaced — important for a lending context where a human decision must be distinguishable from a machine extraction.

---

## 13. Suggested Repo Layout & Team Split

```
repo/
  app.py                 # Streamlit UI
  ui/screens/            # upload, formulas, progress, review, results (Streamlit pages)
  pipeline/
    stage0_ingest.py
    stage1_parsers/      # pdf.py, ocr.py, excel.py
    stage2_locator.py
    stage3_extract.py    # runs Pass A + Pass B
    stage4_validate.py   # consensus, confidence, contradictions
    stage5_formulas.py
    stage6_excel.py
  schemas/               # Pydantic models (§3)
  prompts/               # one .md per agent (§2)
  llm/router.py           # LiteLLM fallback chain
  jobs/                  # per-job JSON artifacts (gitignore, keep one demo job)
  tests/fixtures/        # 2–3 sample statements incl. one scan
```

**4-person split:** (1) parsers + OCR, (2) extraction/validation agents + prompts, (3) formula engine + Excel writer, (4) UI screens (esp. Review & Approve) + orchestration + demo script. The §3 schema is the interface contract — freeze it in hour one.
