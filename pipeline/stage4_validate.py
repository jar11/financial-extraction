"""STAGE 4 — Validator / Reconciler (blueprint §2.6, §4, §5).

Confidence is computed deterministically in code, never by asking an LLM
"how confident are you" (blueprint §4: LLM self-reported confidence is
poorly calibrated). This module also runs accounting-identity checks and
merges line items across files, applying a simplified version of the §5
contradiction protocol (unit-scale / restatement / draft-vs-audited
detection are left as extension points — see README).
"""
from __future__ import annotations

from schemas.models import (
    ExtractionPassResult,
    Flag,
    IdentityCheckResult,
    LineItem,
    LineItemValue,
    LocatorOutput,
    Provenance,
)

BASE_SOURCE_NATIVE_TEXT = 0.95
BASE_SOURCE_OCR = 0.75
IDENTITY_TOLERANCE = 1
CONFIDENCE_CAP = 0.99


def _norm(value):
    return round(value, 2) if value is not None else None


def build_consensus(
    file_entry: dict,
    locator: LocatorOutput,
    pass_a: ExtractionPassResult,
    pass_b: ExtractionPassResult,
    source_is_ocr: bool = False,
) -> list[LineItem]:
    """Merge Pass A + Pass B into consensus records with confidence scores (§4)."""
    base_source_confidence = BASE_SOURCE_OCR if source_is_ocr else BASE_SOURCE_NATIVE_TEXT
    groups: dict[tuple[str, str], dict[str, object]] = {}
    for pass_result in (pass_a, pass_b):
        for item in pass_result.items:
            if not item.canonical_key or item.unmapped:
                continue
            key = (item.canonical_key, item.fiscal_year)
            groups.setdefault(key, {})[pass_result.pass_name] = item

    line_items_by_key: dict[str, LineItem] = {}
    for (canonical_key, fiscal_year), passes in groups.items():
        a_item = passes.get("A")
        b_item = passes.get("B")
        anchor = a_item or b_item
        value = a_item.value if a_item else (b_item.value if b_item else None)

        flags: list[Flag] = []
        if a_item and b_item:
            agreement = 1.0 if _norm(a_item.value) == _norm(b_item.value) else 0.4
            if agreement < 1.0:
                flags.append(
                    Flag(type="UNCLEAR", note=f"Pass A={a_item.value} vs Pass B={b_item.value}")
                )
        elif a_item or b_item:
            agreement = 0.8
        else:
            agreement = 0.0

        confidence = min(base_source_confidence * agreement, CONFIDENCE_CAP)

        provenance = []
        if a_item:
            provenance.append(
                Provenance(
                    file_id=file_entry["file_id"],
                    table=a_item.table_title,
                    row=a_item.row_index,
                    snippet=a_item.snippet,
                    pass_=["A"],
                )
            )
        if b_item:
            provenance.append(
                Provenance(file_id=file_entry["file_id"], snippet=b_item.snippet, pass_=["B"])
            )

        if value is None:
            flags.append(Flag(type="MISSING", note="Not found by either extraction pass"))

        line_item = line_items_by_key.setdefault(
            canonical_key,
            LineItem(canonical_key=canonical_key, label_as_printed=anchor.label_as_printed),
        )
        line_item.values[fiscal_year] = LineItemValue(
            value=value,
            confidence=round(confidence, 2),
            flags=flags,
            provenance=provenance,
        )

    return list(line_items_by_key.values())


def merge_line_items_across_files(line_items: list[LineItem]) -> list[LineItem]:
    """Union line items from multiple files; flag CONFLICT on disagreement (simplified §5)."""
    merged: dict[str, LineItem] = {}
    for line_item in line_items:
        target = merged.setdefault(
            line_item.canonical_key,
            LineItem(canonical_key=line_item.canonical_key, label_as_printed=line_item.label_as_printed),
        )
        for fiscal_year, value in line_item.values.items():
            if fiscal_year not in target.values:
                target.values[fiscal_year] = value
                continue

            existing = target.values[fiscal_year]
            if _norm(existing.value) == _norm(value.value):
                existing.provenance.extend(value.provenance)
                existing.confidence = round(min(max(existing.confidence, value.confidence) * 1.05, CONFIDENCE_CAP), 2)
            else:
                conflict_note = f"Cross-document conflict: {existing.value} vs {value.value}"
                existing.flags.append(Flag(type="CONFLICT", note=conflict_note))
                if value.confidence > existing.confidence:
                    value.flags.append(Flag(type="CONFLICT", note=f"Superseded value: {existing.value}"))
                    target.values[fiscal_year] = value
                else:
                    existing.provenance.extend(value.provenance)
    return list(merged.values())


def _get(by_key: dict[str, LineItem], key: str, fy: str):
    li = by_key.get(key)
    if not li or fy not in li.values:
        return None
    return li.values[fy].value


def _boost_or_penalize(by_key: dict[str, LineItem], keys: tuple[str, ...], fy: str, verdict: str) -> None:
    for key in keys:
        li = by_key.get(key)
        if not li or fy not in li.values:
            continue
        lv = li.values[fy]
        if verdict == "PASS":
            lv.confidence = round(min(lv.confidence * 1.05, CONFIDENCE_CAP), 2)
        elif verdict.startswith("FAIL"):
            lv.confidence = round(lv.confidence * 0.75, 2)
            lv.flags.append(Flag(type="IDENTITY_MISMATCH", note=f"Identity check failed: {verdict}"))


def run_identity_checks(line_items: list[LineItem], fiscal_years: list[str]) -> list[IdentityCheckResult]:
    """Two cross-checks against Total Assets, tolerance 1 unit for rounding (§2.6, mapping
    spec FIELD_016/023 Master Validation). There is no standalone total_liabilities line
    item in this schema — it's Non-Current + Current Liabilities, computed on the fly."""
    by_key = {li.canonical_key: li for li in line_items}

    assets_eq_liab_plus_equity: dict[str, str] = {}
    total_equity_and_liabilities_matches_assets: dict[str, str] = {}

    for fy in fiscal_years:
        assets = _get(by_key, "total_assets", fy)
        ncl = _get(by_key, "non_current_liabilities", fy)
        cl = _get(by_key, "current_liabilities", fy)
        equity = _get(by_key, "total_equity", fy)

        if assets is None or ncl is None or cl is None or equity is None:
            verdict = "SKIPPED"
        else:
            diff = abs(assets - (ncl + cl + equity))
            verdict = "PASS" if diff <= IDENTITY_TOLERANCE else f"FAIL(diff={diff})"
        assets_eq_liab_plus_equity[fy] = verdict
        _boost_or_penalize(by_key, ("total_assets", "non_current_liabilities", "current_liabilities", "total_equity"), fy, verdict)

        total_eq_liab = _get(by_key, "total_equity_and_liabilities", fy)
        if assets is None or total_eq_liab is None:
            verdict2 = "SKIPPED"
        else:
            diff2 = abs(assets - total_eq_liab)
            verdict2 = "PASS" if diff2 <= IDENTITY_TOLERANCE else f"FAIL(diff={diff2})"
        total_equity_and_liabilities_matches_assets[fy] = verdict2
        _boost_or_penalize(by_key, ("total_assets", "total_equity_and_liabilities"), fy, verdict2)

    return [
        IdentityCheckResult(check="assets_eq_liab_plus_equity", results=assets_eq_liab_plus_equity),
        IdentityCheckResult(
            check="total_equity_and_liabilities_matches_assets",
            results=total_equity_and_liabilities_matches_assets,
        ),
    ]


# Fields the mapping spec's Master Validation column requires to be >= 0. total_equity and
# net_profit are deliberately excluded (accumulated losses / a net loss are legitimate).
# gross_profit is checked separately below (Master Validation: "flag if COGS > Revenue").
NON_NEGATIVE_KEYS = [
    "revenue", "cost_of_sales", "operating_expenses", "depreciation", "finance_cost", "other_income",
    "tax_expense", "amortization", "non_current_assets", "current_assets", "inventories",
    "trade_receivables", "cash_and_equivalents", "other_financial_assets", "total_assets",
    "non_current_liabilities", "current_liabilities", "short_term_borrowings", "long_term_borrowings",
    "trade_payables", "total_equity_and_liabilities", "shareholders_loans",
]


def validate_ranges(line_items: list[LineItem], fiscal_years: list[str]) -> None:
    """Deterministic range/sign checks from the mapping spec's Master Validation column.
    Mutates line_items in place, same pattern as run_identity_checks."""
    by_key = {li.canonical_key: li for li in line_items}

    for key in NON_NEGATIVE_KEYS:
        li = by_key.get(key)
        if not li:
            continue
        for fy in fiscal_years:
            lv = li.values.get(fy)
            if lv is None or lv.value is None:
                continue
            if lv.value < 0:
                lv.flags.append(Flag(type="NEGATIVE_VALUE", note=f"{key} must be >= 0, got {lv.value}"))

    gross_profit_li = by_key.get("gross_profit")
    if gross_profit_li:
        for fy in fiscal_years:
            lv = gross_profit_li.values.get(fy)
            if lv is not None and lv.value is not None and lv.value < 0:
                lv.flags.append(
                    Flag(type="RANGE_MISMATCH", note="Cost of Sales exceeds Revenue (negative Gross Profit)")
                )

    if by_key.get("total_equity"):
        for fy in fiscal_years:
            lv = by_key["total_equity"].values.get(fy)
            if lv is not None and lv.value is not None and lv.value < 0:
                lv.flags.append(Flag(type="RANGE_MISMATCH", note="Negative equity (accumulated losses) — high risk"))


def derive_missing_line_items(line_items: list[LineItem], fiscal_years: list[str]) -> list[LineItem]:
    """Deterministic fallback for the one Phase-1 field the mapping spec marks as
    hybrid Direct/Derived: gross_profit = revenue - cost_of_sales when not printed
    (FIELD_003 Master Logic). Never guesses when an input is itself missing."""
    by_key = {li.canonical_key: li for li in line_items}
    gross_profit_li = by_key.get("gross_profit")
    if gross_profit_li is None:
        gross_profit_li = LineItem(canonical_key="gross_profit", label_as_printed="Gross Profit (derived)")
        line_items.append(gross_profit_li)
        by_key["gross_profit"] = gross_profit_li

    revenue_li = by_key.get("revenue")
    cost_of_sales_li = by_key.get("cost_of_sales")

    for fy in fiscal_years:
        existing = gross_profit_li.values.get(fy)
        if existing is not None and existing.value is not None:
            continue  # already printed/extracted — never override with a derived value

        revenue_lv = revenue_li.values.get(fy) if revenue_li else None
        cost_lv = cost_of_sales_li.values.get(fy) if cost_of_sales_li else None
        if not revenue_lv or revenue_lv.value is None or not cost_lv or cost_lv.value is None:
            continue

        gross_profit_li.values[fy] = LineItemValue(
            value=revenue_lv.value - cost_lv.value,
            confidence=round(min(revenue_lv.confidence, cost_lv.confidence), 2),
            flags=[Flag(type="DERIVED", note="Computed as Revenue - Cost of Sales; not printed on the statement")],
            provenance=[*revenue_lv.provenance, *cost_lv.provenance],
        )

    return line_items
