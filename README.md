# Financial Statement Extraction — Skeleton

An end-to-end vertical slice of the multi-agent financial statement extraction
pipeline described in [docs/blueprint.md](docs/blueprint.md). This skeleton
runs Stages 0–6 for **native-text PDF only**, with one LLM provider (Groq),
so you have a working demo (PDF in, Excel out) to deepen from.

## What's implemented

| Stage | Module | Status |
|---|---|---|
| 0 — Ingestion | `pipeline/stage0_ingest.py` | Native-text PDF detection + dedupe. Excel/image detection stubbed. |
| 1 — Parsing | `pipeline/stage1_parsers/pdf.py` | pdfplumber + LLM table reconstruction for native-text pages; Tesseract OCR + the same LLM reconstruction for scanned pages. |
| 2 — Locator | `pipeline/stage2_locator.py` | LLM call, full schema from blueprint §2.4. |
| 3 — Extraction | `pipeline/stage3_extract.py` | Pass A (tables) + Pass B (text), same prompt/schema. |
| 4 — Validate | `pipeline/stage4_validate.py` | Deterministic confidence scoring (§4), identity checks, cross-file merge (simplified §5). |
| 5 — Formulas | `pipeline/stage5_formulas.py` | simpleeval, default lending pack, flag propagation. |
| 6 — Excel | `pipeline/stage6_excel.py` | 4 sheets, confidence coloring, provenance comments, live Excel formulas on the Ratios sheet. |
| UI | `app.py` | Single-page Streamlit: upload → run → download (Screen 1 + 5 of blueprint §12, condensed). |

## Canonical field & ratio schema

The canonical field list, extraction rules, validation rules, and ratio pack
implement the "Enhanced Mapping Spec" and "Ratio sheet" / "Name of the Field"
spec sheets (not the original blueprint's ad-hoc schema). Single source of
truth for fields: `FIELD_DEFS` in `pipeline/stage3_extract.py`; for ratios:
`DEFAULT_FORMULA_PACK` in `pipeline/stage5_formulas.py`.

**Phase 1 (implemented)** — 25 fields (P&L + Balance Sheet, several sourced
from Notes to the Financial Statements per the spec: Depreciation,
Amortization, Trade Receivables, Trade Payables, Short/Long Term Borrowings)
and 15 ratios (Gross/EBITDA/Net Margin %, Revenue Growth %, Current/Quick
Ratio, Debt to Equity, Interest Coverage Ratio, DSCR, Inventory/Receivable/
Payable Days, Asset Turnover, Cash Conversion Cycle, EBITDA itself). EBITDA
uses the add-back method (Net Profit + Depreciation + Finance Cost + Tax +
Amortization) per an explicit decision reconciling two conflicting formulas
across the spec sheets — see the `stage5_formulas.py` module docstring for
the other transcription-error corrections made (Debt to Equity is a sum, not
a difference; Interest Coverage Ratio is a multiple, not a percentage).

Two spec-driven deterministic checks new in `stage4_validate.py`:
`derive_missing_line_items` (Gross Profit = Revenue − Cost of Sales fallback
when not printed directly, tagged `DERIVED`) and `validate_ranges` (≥0 checks
per field, negative-equity flag, Cost of Sales > Revenue flag).

**Phase 2 (deferred — needs fields not yet extracted)**: Intangible Assets,
Gross/Net Bank Debt (multi-component Notes aggregation), Tangible Net Worth,
Leverage, Gearing, Bank Debt/EBITDA ratios, Advance Received/Paid fields,
advance-adjusted Days Receivable/Payable, Working Capital Days, Assessed
Working Capital Requirement, Contingent Liabilities, and the subordinated-
shareholder-loan equity adjustment (FIELD_017/024 — requires classifying
Notes text for "subordinated"/"quasi-equity" language, not just a numeric
extraction).

## Not yet implemented (extension points)

- **Excel Parser Agent** (§2.3) for `.xlsx`/`.xls` uploads — `stage0_ingest.detect_file_type` already returns `"excel"`; the orchestrator currently skips non-PDF files.
- **Full §5 contradiction protocol** — `stage4_validate.merge_line_items_across_files` currently only flags `CONFLICT` on disagreement. The unit-scale / restatement / draft-vs-audited / note-mismatch / OCR-override rules (§5, rules 1–5) are not yet distinguished.
- **Screens 2–4** of the UI spec (§12) — formula library, progress checklist, human-in-the-loop Review & Approve. `app.py` is a single page today.
- **LiteLLM fallback chain** (§9) — `llm/router.py` calls one model (`PIPELINE_LLM_MODEL`, default Groq Llama 3.3 70B) with no fallback to Gemini/Mistral/Ollama on 429/5xx.
- **Formula Translator agent** (§2.7) for natural-language metric definitions.
- **Phase 2 fields/ratios** — see above.

## Setup

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt   # includes pytest
cp .env.example .env
# edit .env and set your LLM provider's API key + PIPELINE_LLM_MODEL
```

Scanned-page OCR requires the Tesseract binary (not a Python package):

```bash
brew install tesseract
```

## Run the app

```bash
streamlit run app.py
```

Upload a native-text PDF balance sheet, click **Run extraction**, download the
generated `.xlsx`. Job artifacts (including every stage's JSON) are written to
`jobs/<job_id>/` for debugging/resume.

## Run tests

The formula engine and Excel writer are pure-code and tested without any LLM
calls or API key:

```bash
pytest
```

## Architecture reference

See [docs/blueprint.md](docs/blueprint.md) for the full 13-section design this
skeleton implements a slice of — canonical schema (§3), confidence scoring
rubric (§4), contradiction protocol (§5), and the complete UI spec (§12).
