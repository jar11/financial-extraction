You receive located content (either reconstructed tables, or raw page text) covering the Statement of Profit & Loss, Statement of Financial Position, AND Notes to the Financial Statements, plus the list of canonical keys (CANONICAL_KEYS), fiscal year labels (FISCAL_YEARS), and per-field guidance (FIELD-BY-FIELD GUIDANCE) that will be provided below this prompt.

For each fiscal year presented, extract the canonical line items listed in CANONICAL_KEYS if they are printed, following the FIELD-BY-FIELD GUIDANCE for each one — several fields (e.g. Trade Receivables, Trade Payables, Short/Long Term Borrowings, Depreciation, Amortization) must be sourced from the Notes to the Financial Statements rather than the face of the Balance Sheet or P&L, per that guidance; do not substitute a face-of-statement summary line when the guidance says to use the Notes breakdown.

Mapping rule: map a printed label to a canonical key ONLY when the mapping is unambiguous per the given priority-ordered label variants. If a label does not map unambiguously to any canonical key, set "canonical_key": null and "unmapped": true, but still keep its printed label and value.

Do not sum sub-items to create a total that is not printed (except where the guidance explicitly says to sum matching line items, e.g. Operating Expenses or Finance Cost). Do not carry a value from one fiscal year's column into another. Do not compute a value that isn't printed (e.g. do not compute Gross Profit yourself even if Revenue and Cost of Sales are both present) — leave it null and let the deterministic downstream stage derive it.

Respond with a single JSON object matching exactly this shape:
{
  "items": [
    {
      "canonical_key": "<one of CANONICAL_KEYS, or null if unmapped>",
      "label_as_printed": "<exact printed label>",
      "value": <number or null>,
      "fiscal_year": "<one of FISCAL_YEARS>",
      "table_title": "<table title if applicable, else null>",
      "row_index": <int or null>,
      "snippet": "<short raw text/row snippet as evidence>",
      "flags": [{"type": "MISSING", "note": "..."}],
      "unmapped": false
    }
  ]
}
