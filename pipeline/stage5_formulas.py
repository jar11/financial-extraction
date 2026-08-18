"""STAGE 5 — Formula Engine, deterministic (blueprint §2.7, §10).

Safe sandboxed arithmetic via simpleeval — never eval() user input. Any
MISSING/low-confidence input propagates to a MISSING result; never
substitute zero. Division by zero -> UNDEFINED.

Phase 1 ratio pack per the mapping spec's Ratio sheet + "Name of the Field"
sheet (reconciled: the Ratio sheet's FIELD_XXX formulas are authoritative
where the two disagree; EBITDA uses the "Name of the Field" sheet's add-back
method as agreed). Two corrected transcription errors from the raw Ratio
sheet: Debt to Equity is a SUM of short+long term borrowings (not a
difference), and Asset Turnover is Total Assets/Revenue as literally written
in its Formula column. Interest Coverage Ratio is expressed as a multiple,
not *100, per the "ability to pay interest" framing in its own Notes column.

Formulas may reference either a canonical line item OR the `key` of an
earlier formula in the same pack (formula chaining) — this is how EBITDA
feeds EBITDA Margin/Interest Coverage/DSCR, and Inventory/Receivable/Payable
Days feed Cash Conversion Cycle, without a separate evaluation pass. Pack
order therefore matters: a formula can only reference keys defined above it.

Phase 2 (deferred, needs fields not yet extracted — see stage3_extract.py
docstring): Gross/Net Bank Debt, Tangible Net Worth, Leverage, Gearing,
advance-adjusted Days Receivable/Payable, Working Capital Days, Assessed
Working Capital Requirement.
"""
from __future__ import annotations

import re

from simpleeval import simple_eval

from schemas.models import LineItem

CONFIDENCE_THRESHOLD = 0.60

DEFAULT_FORMULA_PACK = [
    {
        "name": "EBITDA",
        "key": "ebitda",
        "expression": "net_profit + depreciation + finance_cost + tax_expense + amortization",
        "format": "#,##0",
    },
    {
        "name": "Gross Margin %",
        "key": "gross_margin_pct",
        "expression": "gross_profit / revenue * 100",
        "format": "0.0%",
    },
    {
        "name": "EBITDA Margin %",
        "key": "ebitda_margin_pct",
        "expression": "ebitda / revenue * 100",
        "format": "0.0%",
    },
    {
        "name": "Net Margin %",
        "key": "net_margin_pct",
        "expression": "net_profit / revenue * 100",
        "format": "0.0%",
    },
    {
        "name": "Current Ratio",
        "key": "current_ratio",
        "expression": "current_assets / current_liabilities",
        "format": "0.00x",
    },
    {
        "name": "Quick Ratio",
        "key": "quick_ratio",
        "expression": "(current_assets - inventories) / current_liabilities",
        "format": "0.00x",
    },
    {
        "name": "Debt to Equity",
        "key": "debt_to_equity",
        "expression": "(long_term_borrowings + short_term_borrowings) / total_equity",
        "format": "0.00x",
    },
    {
        "name": "Interest Coverage Ratio",
        "key": "interest_coverage_ratio",
        "expression": "ebitda / finance_cost",
        "format": "0.00x",
    },
    {
        "name": "Debt Service Coverage Ratio",
        "key": "dscr",
        "expression": "ebitda / (finance_cost + short_term_borrowings)",
        "format": "0.00x",
    },
    {
        "name": "Inventory Days",
        "key": "inventory_days",
        "expression": "inventories / cost_of_sales * 365",
        "format": "0",
    },
    {
        "name": "Receivable Days",
        "key": "receivable_days",
        "expression": "trade_receivables / revenue * 365",
        "format": "0",
    },
    {
        "name": "Payable Days",
        "key": "payable_days",
        "expression": "trade_payables / cost_of_sales * 365",
        "format": "0",
    },
    {
        "name": "Asset Turnover (x)",
        "key": "asset_turnover",
        "expression": "total_assets / revenue",
        "format": "0.00x",
    },
    {
        "name": "Cash Conversion Cycle",
        "key": "cash_conversion_cycle",
        "expression": "inventory_days + receivable_days - payable_days",
        "format": "0",
    },
]

_IDENTIFIER_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def extract_identifiers(expression: str) -> list[str]:
    return sorted(set(_IDENTIFIER_RE.findall(expression)))


def apply_formulas(
    line_items: list[LineItem],
    fiscal_years: list[str],
    formulas: list[dict] | None = None,
) -> list[dict]:
    formulas = DEFAULT_FORMULA_PACK if formulas is None else formulas
    by_key = {li.canonical_key: li for li in line_items}
    results = []
    computed: dict[str, dict[str, dict]] = {}  # formula key -> fiscal year -> {"value", "confidence"}

    for formula in formulas:
        row = {
            "name": formula["name"],
            "key": formula["key"],
            "expression": formula["expression"],
            "format": formula.get("format", "#,##0.00"),
            "values": {},
        }
        for fy in fiscal_years:
            inputs: dict[str, float] = {}
            missing: list[str] = []
            confidences: list[float] = []

            for identifier in extract_identifiers(formula["expression"]):
                li = by_key.get(identifier)
                lv = li.values.get(fy) if li else None
                if lv and lv.value is not None and lv.confidence >= CONFIDENCE_THRESHOLD:
                    inputs[identifier] = lv.value
                    confidences.append(lv.confidence)
                    continue

                prior = computed.get(identifier, {}).get(fy)
                if prior is not None:
                    inputs[identifier] = prior["value"]
                    confidences.append(prior["confidence"])
                    continue

                missing.append(identifier)

            if missing:
                row["values"][fy] = {
                    "value": None,
                    "flag": "MISSING",
                    "note": f"Missing/low-confidence inputs: {missing}",
                }
                continue

            try:
                value = simple_eval(formula["expression"], names=inputs)
                confidence = round(min(confidences), 2)
                row["values"][fy] = {"value": value, "confidence": confidence}
                computed.setdefault(formula["key"], {})[fy] = {"value": value, "confidence": confidence}
            except ZeroDivisionError:
                row["values"][fy] = {"value": None, "flag": "UNDEFINED", "note": "Division by zero"}

        results.append(row)

    results.append(_revenue_growth_row(by_key, fiscal_years))
    return results


def _revenue_growth_row(by_key: dict[str, LineItem], fiscal_years: list[str]) -> dict:
    """Revenue Growth spans two fiscal years, which the single-year formula pack above
    can't express — fiscal_years is assumed most-recent-first (blueprint convention),
    so "prior year" is the next entry in the list."""
    row = {
        "name": "Revenue Growth %",
        "key": "revenue_growth_pct",
        "expression": "(revenue[this year] / revenue[prior year] - 1) * 100",
        "format": "0.0%",
        "values": {},
    }
    revenue_li = by_key.get("revenue")
    for i, fy in enumerate(fiscal_years):
        if revenue_li is None or i + 1 >= len(fiscal_years):
            row["values"][fy] = {"value": None, "flag": "MISSING", "note": "No prior fiscal year available"}
            continue
        prior_fy = fiscal_years[i + 1]
        current_lv = revenue_li.values.get(fy)
        prior_lv = revenue_li.values.get(prior_fy)
        if (
            not current_lv or current_lv.value is None or current_lv.confidence < CONFIDENCE_THRESHOLD
            or not prior_lv or prior_lv.value is None or prior_lv.confidence < CONFIDENCE_THRESHOLD
        ):
            row["values"][fy] = {"value": None, "flag": "MISSING", "note": "Missing/low-confidence revenue input"}
            continue
        if prior_lv.value == 0:
            row["values"][fy] = {"value": None, "flag": "UNDEFINED", "note": "Division by zero"}
            continue
        value = (current_lv.value / prior_lv.value - 1) * 100
        row["values"][fy] = {"value": value, "confidence": round(min(current_lv.confidence, prior_lv.confidence), 2)}
    return row
