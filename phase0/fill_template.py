"""Fills the "Financial spreads final.xlsx" Spreads sheet, writing only into
raw input cells (never formula cells) per the mapping in fields.py."""
from __future__ import annotations

from datetime import datetime

import openpyxl

from .fields import (
    ASSET_ROWS,
    COLUMN_PAIRS,
    INCOME_STATEMENT_ROWS,
    LIABILITY_EQUITY_ROWS,
    UNIT_MULTIPLIER,
)
from .merge import MergedYear, assign_year_columns

_HEADER_ROWS = (5, 6, 7)
_ALL_DATA_ROWS = (
    list(ASSET_ROWS.keys()) + list(LIABILITY_EQUITY_ROWS.keys()) + list(INCOME_STATEMENT_ROWS.keys())
)


def _detect_thousands_divisor(ws) -> int:
    """Reads the template's own row-8 label ("Amount in AED'000" vs "Amount
    in AED") to decide whether values need dividing by 1000 — templates
    vary on this (confirmed: one borrower's template used whole AED units,
    not thousands, despite looking structurally identical otherwise), so
    this must be read from the template, never assumed."""
    label = str(ws["B8"].value or "")
    return 1_000 if "000" in label else 1


def _to_output_units(value: float | None, source_unit_scale: str, divisor: int) -> float | None:
    # A pandas-backed UI (st.data_editor) represents an empty numeric cell as
    # NaN, not None — guard against that reaching an Excel cell as a literal
    # NaN even though app.py should already normalize it to None first.
    if value is None or (isinstance(value, float) and value != value):
        return None
    whole_aed = value * UNIT_MULTIPLIER.get(source_unit_scale, 1)
    return round(whole_aed / divisor, 3)


def fill_workbook(
    template_path: str,
    merged_years: list[MergedYear],
    company_name: str,
    auditor_name_and_grade: str | None,
    output_path: str,
) -> list[str]:
    """Returns any column-assignment warnings (e.g. an audited year or an
    extra interim period that didn't fit in the template's 4 slots)."""
    wb = openpyxl.load_workbook(template_path)
    ws = wb["Spreads"]

    ws["C2"] = company_name
    ws["C3"] = auditor_name_and_grade or ""

    divisor = _detect_thousands_divisor(ws)

    slots, warnings = assign_year_columns(merged_years)

    for idx, (asset_col, liab_col) in enumerate(COLUMN_PAIRS):
        year = slots[idx]

        # Always blank the slot first — a template can ship with example
        # placeholder data in unused columns, and leaving a slot untouched
        # when this borrower has fewer years than 4 would silently show
        # that stale placeholder as if it were real (this exact bug produced
        # a duplicate-looking FYE column in an earlier run).
        for row in _HEADER_ROWS:
            ws[f"{asset_col}{row}"] = None
        for row in _ALL_DATA_ROWS:
            if row in ASSET_ROWS or row in INCOME_STATEMENT_ROWS:
                ws[f"{asset_col}{row}"] = None
            if row in LIABILITY_EQUITY_ROWS:
                ws[f"{liab_col}{row}"] = None

        if year is None:
            continue

        ws[f"{asset_col}5"] = datetime.strptime(year.fye_date, "%Y-%m-%d")
        ws[f"{asset_col}6"] = year.nature_of_financials
        ws[f"{asset_col}7"] = year.period_in_months

        for row, (field_name, _label) in ASSET_ROWS.items():
            v = _to_output_units(year.values.get(field_name), year.source_unit_scale, divisor)
            if v is not None:
                ws[f"{asset_col}{row}"] = v

        for row, (field_name, _label) in LIABILITY_EQUITY_ROWS.items():
            v = _to_output_units(year.values.get(field_name), year.source_unit_scale, divisor)
            if v is not None:
                ws[f"{liab_col}{row}"] = v

        for row, (field_name, _label, _hint) in INCOME_STATEMENT_ROWS.items():
            v = _to_output_units(year.values.get(field_name), year.source_unit_scale, divisor)
            if v is not None:
                ws[f"{asset_col}{row}"] = v

    wb.save(output_path)
    return warnings
