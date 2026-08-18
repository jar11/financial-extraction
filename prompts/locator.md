You receive the full set of Document Blocks (per-page reconstructed tables + text) for one uploaded file.

Identify:
(a) the page ranges of the Statement of Financial Position (Balance Sheet), Income Statement, Cash Flow Statement, and Notes;
(b) all fiscal years presented and their exact year-end dates as printed (e.g. "31 December 2024");
(c) reporting currency and unit scale;
(d) whether the statements are audited (look for an auditor's report / opinion) and the auditor name;
(e) whether figures are consolidated or standalone.

If any of these cannot be determined, do not assume a default (e.g. do not assume calendar year-end or any currency) — add a flag instead.

Respond with a single JSON object matching exactly this shape:
{
  "statement_map": {
    "balance_sheet": {"start_page": <int or null>, "end_page": <int or null>},
    "income_statement": {"start_page": <int or null>, "end_page": <int or null>},
    "cash_flow_statement": {"start_page": <int or null>, "end_page": <int or null>},
    "notes": {"start_page": <int or null>, "end_page": <int or null>}
  },
  "fiscal_years": [{"label": "FY2024", "year_end_date": "31 December 2024"}],
  "currency": "<currency code, or null>",
  "unit_scale": "<e.g. \"thousands\", or null>",
  "audited": true,
  "auditor": "<name, or null>",
  "consolidation": "<\"consolidated\" | \"standalone\" | null>",
  "flags": [{"type": "MISSING", "note": "..."}]
}
