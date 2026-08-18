# Phase 0 — Financial Statement Extraction

Turns one or more audited/in-house financial statement PDFs for a borrower
into a filled "Financial Spreads" Excel workbook: 49 canonical balance
sheet and P&L line items per fiscal year, merged across files, checked
against the source's own printed subtotals, and written into the firm's
standard template with ratios computed by the workbook's own formulas.

This is the actively developed, deployed app (`streamlit run phase0/app.py`).
The `pipeline/` package and root `README.md` describe an earlier, separate
skeleton and are not what's running in production.

## Pipeline

```
PDF(s) --pdf_text.py--> page text (OCR fallback per page)
       --prompt.py + llm_client.py--> one LLM call per PDF, JSON extraction
       --extract.py--> parse/repair-retry, currency conversion, validation
       --merge.py--> one record per distinct FYE year, across all uploaded PDFs
       --fill_template.py--> "Financial spreads final.xlsx" written
       --email_sender.py--> (optional) emailed to a recipient
```

Model: `google/gemini-2.5-flash` via OpenRouter (`phase0/llm_client.py`,
override with `--model` on the CLI or edit `DEFAULT_MODEL`). Typical cost is
1–2¢ per statement (~23K input + ~3K output tokens per call at OpenRouter's
published $0.30/M input, $2.50/M output rates); OCR is local (Tesseract) and
free.

## Field schema (`phase0/fields.py`)

49 canonical fields, single source of truth shared by the extraction prompt
and the template filler so they can't drift apart. One-to-one with the
"Spreads" sheet's raw input rows (4 year-columns each: assets C/E/G/I,
liabilities & equity L/N/P/R, income statement C/E/G/I).

| Section | Rows | Count |
|---|---|---|
| Non-current assets | PPE, due from related parties, right-of-use assets, intangibles, CWIP, other | 6 |
| Current assets | cash, advances to suppliers, trade debtors, due from related parties, inventories, bank margin deposits, prepayments, other | 8 |
| Equity | share capital, statutory reserve, partner's current account, retained earnings, translation reserve, revaluation reserve | 6 |
| Non-current liabilities | gratuity provision, lease liabilities, deferred tax, due to related parties, long-term debt | 5 |
| Current liabilities | short-term bank borrowings, current portion of LT debt, trade payables, advances received, due to related parties, lease liabilities, related-party loans, accrued expenses | 8 |
| Income statement | net/3rd-party/related-party revenue, cost of sales, COGS depreciation, other operating income/exp, impairment on receivables, G&A, management remuneration, interest expense, related-party interest, tax, depreciation, other non-operating income, shareholder-loan interest, revaluations | 16 |

Every field the model returns also gets a source page number (`provenance`)
and, where relevant, a `Flag` (`MISSING` / `UNCLEAR` / `CONVERTED` /
`NETTED` / `OTHER`) explaining why a value needed a note instead of a clean
number — both surface in the Review & Approve screen.

## Multi-document merge (`phase0/merge.py`)

Each uploaded PDF is extracted independently, then merged into one row per
distinct FYE date across *all* uploaded files for a borrower:

- The document that treats a given FYE as its **primary** reporting period
  wins that year outright; a comparative-only column just fills in fields
  the primary source left blank.
- If two sources disagree on a field for the same year, the source with the
  **more recent own report date** wins (a company restating a prior-year
  comparative in its newest audit should override an older document) — this
  is logged as a `Restatement`, visible in the review screen.
- If recency can't resolve it, it's logged as a `CrossCheckConflict` for a
  human to pick between.
- Up to 4 years land in the template: 3 audited years (oldest→newest,
  right-aligned into slots C/E/G, leaving earlier slots blank if fewer than
  3 exist) plus 1 interim/in-house period in slot I (`assign_year_columns`).

## Validation (`phase0/identity_check.py`)

Two deterministic, code-side checks run on every year (not trusted to the
LLM):

- **Balance sheet identity**: Assets = Liabilities + Equity, replicating the
  template's own SUM formulas, compared against the source document's own
  printed subtotals where available.
- **P&L reconciliation**: replicates the template's exact Gross Profit →
  Operating Profit → Net Profit → EBITDA formula chain from the raw line
  items and compares against the source's printed Gross Profit / Net Profit.

Both re-run live in the Review & Approve screen as an analyst edits values,
so the balance indicator updates immediately.

## Currency (`phase0/currency.py`)

Only currencies with a reliable fixed rate are auto-converted to AED
(currently just USD, pegged at 3.6725 since 1997) — computed in Python, never
asked of the LLM. Anything else is left as-is and flagged for a human to
convert manually rather than guessing a floating market rate.

## Reliability

- JSON parsing retries the model call up to 3 times before giving up
  (`extract.py:_call_and_parse_with_retry`), and every downstream repair
  retry (field-name remap, flag-contradiction fix, reconciliation fix) falls
  back to the last good parse instead of crashing the run on a second
  malformed response (`_retry_and_parse`).
- Per-document raw extractions are cached to disk (`raw_output_dir`) so a
  reprocessed PDF skips the LLM call entirely; cache writes are atomic
  (temp file + rename) and a corrupt/truncated cache file is treated as a
  miss and re-extracted, rather than crashing every run that touches it.
- Non-canonical field names from the model trigger a dedicated repair retry
  before falling back to dropping the field (logged loudly if it comes to
  that — `schema.py:drop_unknown_fields`).

## UI (`phase0/app.py`)

Single-page Streamlit app, in order:

1. **Upload** — one or more PDFs + an optional recipient email.
2. **Company details** — editable company/auditor name, pre-filled from the
   extraction.
3. **Review & approve** — per-year tabs, editable line items
   (`st.data_editor`), cross-check conflicts and restatements surfaced as
   expanders, live balance-sheet and P&L check indicators.
4. **Workbook** — regenerates automatically as review data changes (no
   button); if a recipient email was given, emails the workbook
   automatically on every regeneration. Download button always available.

A CLI alternative (`python -m phase0.run --input-dir ... --template ...
--output-dir ...`) runs the same pipeline non-interactively over a folder of
PDFs — no review step, just extraction + merge + fill, plus a `_merged.json`
dump of every check result for offline inspection.

## Setup

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env   # then edit — see below
brew install tesseract  # OCR for scanned PDFs
streamlit run phase0/app.py
```

Environment variables (`.env` locally, or Streamlit Cloud's Secrets panel —
root-level keys there are auto-exposed as env vars):

| Variable | Required for | Notes |
|---|---|---|
| `OPENROUTER_API_KEY` | extraction | any OpenRouter account |
| `GMAIL_SENDER_ADDRESS` | email delivery | only needed if a recipient email is used |
| `GMAIL_APP_PASSWORD` | email delivery | a Google **App Password**, not the account login password — requires 2-Step Verification enabled first |

Email is optional end-to-end: leave the recipient field blank and the app
just generates the workbook for download.

## Not yet implemented

- Excel/scanned-image **uploads** as a source (PDF only — OCR handles
  scanned *pages within* a PDF, not `.xlsx`/image file uploads).
- A second LLM provider fallback if the primary model/OpenRouter is down.
- Anything beyond the single-pass Review & Approve screen (no persistence
  of prior review decisions, no multi-user workflow).
