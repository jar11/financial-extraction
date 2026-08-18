"""STAGE 3 — Data Extractor Agent, run twice per file as independent passes
(blueprint §2.5): Pass A over reconstructed tables, Pass B over raw page text.
Both share the same prompt and canonical schema; only the input payload differs.

Canonical field list is the "Enhanced Mapping Spec" (Phase 1 — the mapping
spec's 24 fields, minus FIELD_006 which is now purely a stage 5 derived value
(EBITDA via the add-back method), plus tax_expense/amortization needed for
that formula). Phase 2 (deferred): Intangible Assets, Gross/Net Bank Debt,
Tangible Net Worth, Gearing, Leverage, advance-adjusted receivable/payable
days, Working Capital Days, Assessed Working Capital Requirement, Contingent
Liabilities, subordinated-shareholder-loan equity adjustment — see README.
"""
from __future__ import annotations

import json

from llm.router import call_llm_json, load_prompt
from schemas.models import DocumentBlock, ExtractionListResult, ExtractionPassResult, LocatorOutput

# (canonical_key, field_id, section, label variants to search for in priority order, extraction note)
# field_id traces each row back to the mapping spec for auditability.
FIELD_DEFS = [
    ("revenue", "FIELD_001", "P&L",
     ["Revenue", "Turnover", "Net Sales", "Operating Revenue", "Revenue from Contract with Customers", "Sales"],
     "Exclude non-operating income (interest, other income, gains)."),
    ("cost_of_sales", "FIELD_002", "P&L",
     ["Cost of Sales", "Cost of Goods Sold", "COGS"],
     "If not printed directly, do not compute — leave null and flag MISSING."),
    ("gross_profit", "FIELD_003", "P&L",
     ["Gross Profit", "Gross Profit/Loss"],
     "Often printed directly; if not found, leave null (stage 4 derives Revenue - Cost of Sales as a fallback)."),
    ("operating_expenses", "FIELD_004", "P&L",
     ["Operating Expenses", "Administrative and Selling Expenses", "General Administrative Expenses",
      "Selling and Distribution Expenses", "Staff Welfare Expenses", "Professional Legal Fees"],
     "Sum multiple matching line items if more than one is printed. Do NOT include Finance Cost, Tax, or "
     "Depreciation shown separately below the operating-profit line."),
    ("depreciation", "FIELD_005", "P&L",
     ["Depreciation"],
     "If not a separate line on the face of the P&L, look in Notes to the Financial Statements under "
     "Administrative and Selling Expenses / Cost of Sales breakdown for a 'Depreciation' row."),
    ("finance_cost", "FIELD_007", "P&L",
     ["Finance Cost", "Finance Expenses", "Interest Expense"],
     "Sum all borrowing-related finance/interest components if multiple entries exist. Exclude non-financial "
     "operating expenses."),
    ("other_income", "FIELD_008", "P&L",
     ["Other Income", "Non-operating Income", "Income from Investment Property"],
     "Sum all non-operating income components if a breakdown exists; do not rely on a single summary line. "
     "Exclude revenue/operating income."),
    ("net_profit", "FIELD_009", "P&L",
     ["Net Profit", "Profit After Tax", "Profit for the Year", "Total Comprehensive Income for the Year",
      "Net Profit for the Year", "Profit Attributable to Owners of the Company"],
     "This is the bottom line of the P&L — extract it directly by label; do not compute it."),
    ("tax_expense", "FIELD_TAX", "P&L",
     ["Income Tax Expense", "Tax Expense", "Current Tax", "Provision for Taxation", "Taxation"],
     "The income tax charge for the year, as printed on the face of the P&L."),
    ("amortization", "FIELD_AMORT", "P&L",
     ["Amortization", "Amortisation of Intangible Assets"],
     "If not a separate line on the face of the P&L, look in Notes under Administrative and Selling Expenses "
     "for an 'Amortization'/'Amortisation' row, the same way Depreciation is located."),
    ("non_current_assets", "FIELD_010", "BS",
     ["Non Current Assets", "Fixed Assets"],
     "Total of all non-current asset components (PPE, Intangibles, Investment Property, long-term financial "
     "assets, deferred tax assets, other non-current assets)."),
    ("current_assets", "FIELD_011", "BS",
     ["Current Assets"],
     "Total of all current asset components (Inventories, Trade Receivables, Cash, short-term investments, "
     "prepayments, other current assets)."),
    ("inventories", "FIELD_012", "BS",
     ["Inventories", "Stock", "Stock-in-Trade"],
     "If a breakdown exists in Notes (raw materials/WIP/finished goods/trading stock), extract the total from "
     "the Notes table, not just the BS summary line."),
    ("trade_receivables", "FIELD_013", "BS",
     ["Trade Receivables", "Debtors", "Accounts Receivable"],
     "Use the value from Notes to the Financial Statements, section 'Trade and Other Receivables' — NOT the "
     "main balance sheet summary line. Use the value BEFORE any provision/allowance for doubtful debts."),
    ("cash_and_equivalents", "FIELD_014", "BS",
     ["Cash and Cash Equivalents", "Cash and Bank Balances", "Cash on Hand and at Banks"],
     ""),
    ("other_financial_assets", "FIELD_015", "BS",
     ["Other Financial Assets", "Financial Assets", "Short-term Investments", "Fixed Deposits", "FDs"],
     ""),
    ("total_assets", "FIELD_016", "BS",
     ["Total Assets"],
     "The bottom-line total of the assets section."),
    ("total_equity", "FIELD_017", "BS",
     ["Total Equity", "Shareholders' Equity", "Shareholders Equity", "Total Shareholders Equity"],
     "Extract the total value from the equity section directly. (Subordinated shareholder-loan adjustment is "
     "not applied in this phase — captured separately as shareholders_loans.)"),
    ("non_current_liabilities", "FIELD_018", "BS",
     ["Non Current Liabilities"],
     "Total of all non-current liability components."),
    ("current_liabilities", "FIELD_019", "BS",
     ["Current Liabilities"],
     "Total of all current liability components."),
    ("short_term_borrowings", "FIELD_020", "BS",
     ["Short Term Borrowings", "Short Term Loans", "Current Portion of Borrowings", "Bank Overdrafts",
      "Current Borrowings"],
     "Use ONLY the current/short-term portion from the Borrowings note. Ignore the long-term portion."),
    ("long_term_borrowings", "FIELD_021", "BS",
     ["Long Term Borrowings", "Long Term Loans", "Non-current Borrowings"],
     "Use ONLY the non-current/long-term portion from the Borrowings note. Ignore the current portion."),
    ("trade_payables", "FIELD_022", "BS",
     ["Trade Payables", "Creditors", "Trade Creditors", "Accounts Payable"],
     "Use the value from Notes to the Financial Statements, section 'Trade and Other Payables' — NOT an "
     "aggregated current-liabilities summary line."),
    ("total_equity_and_liabilities", "FIELD_023", "BS",
     ["Total Equity and Liabilities"],
     "The bottom-line total of the equity + liabilities section — should equal Total Assets."),
    ("shareholders_loans", "FIELD_024", "BS",
     ["Shareholder Loan", "Due to Shareholder", "Director's Loan", "Shareholder's Current Account"],
     "Search both the Statement of Financial Position and Notes."),
]

CANONICAL_KEYS = [key for key, *_ in FIELD_DEFS]

_FIELD_GUIDANCE_LINES = [
    f"- {key} ({field_id}, {section}): search in priority order {variants!r}."
    + (f" {note}" if note else "")
    for key, field_id, section, variants, note in FIELD_DEFS
]
FIELD_GUIDANCE = (
    "FIELD-BY-FIELD GUIDANCE (search labels in the priority order given; P&L = Statement of Profit & Loss, "
    "BS = Statement of Financial Position, Notes = Notes to the Financial Statements):\n"
    + "\n".join(_FIELD_GUIDANCE_LINES)
)


def _build_payload(blocks: list[DocumentBlock], pass_name: str) -> list[dict]:
    if pass_name == "A":
        return [{"page": b.page, "tables": [t.model_dump() for t in b.tables]} for b in blocks if b.tables]
    return [{"page": b.page, "loose_text": b.loose_text} for b in blocks if b.loose_text.strip()]


def extract_pass(
    file_entry: dict,
    locator: LocatorOutput,
    blocks: list[DocumentBlock],
    pass_name: str,
) -> ExtractionPassResult:
    payload = _build_payload(blocks, pass_name)
    fiscal_years = [fy.label for fy in locator.fiscal_years]

    user = (
        load_prompt("extractor.md")
        + f"\n\nCANONICAL_KEYS: {json.dumps(CANONICAL_KEYS)}"
        + f"\nFISCAL_YEARS: {json.dumps(fiscal_years)}"
        + f"\n\n{FIELD_GUIDANCE}"
        + f"\n\nCONTENT (pass {pass_name}):\n{json.dumps(payload)}"
    )

    result = call_llm_json(
        system=load_prompt("common_preamble.md"),
        user=user,
        schema_model=ExtractionListResult,
    )
    items = result.items if result else []
    for item in items:
        item.file_id = file_entry["file_id"]

    return ExtractionPassResult(pass_name=pass_name, file_id=file_entry["file_id"], items=items)
