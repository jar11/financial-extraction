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
from .merge import MergedYear

AED_THOUSAND = 1_000  # template's stated unit ("Amount in AED'000")


def _to_thousands(value: float | None, source_unit_scale: str) -> float | None:
    # A pandas-backed UI (st.data_editor) represents an empty numeric cell as
    # NaN, not None — guard against that reaching an Excel cell as a literal
    # NaN even though app.py should already normalize it to None first.
    if value is None or (isinstance(value, float) and value != value):
        return None
    whole_aed = value * UNIT_MULTIPLIER.get(source_unit_scale, 1)
    return round(whole_aed / AED_THOUSAND, 3)


def fill_workbook(
    template_path: str,
    merged_years: list[MergedYear],
    company_name: str,
    auditor_name_and_grade: str | None,
    output_path: str,
) -> None:
    wb = openpyxl.load_workbook(template_path)
    ws = wb["Spreads"]

    ws["C2"] = company_name
    ws["C3"] = auditor_name_and_grade or ""

    if len(merged_years) > len(COLUMN_PAIRS):
        raise ValueError(
            f"{len(merged_years)} years but only {len(COLUMN_PAIRS)} template columns available"
        )

    for idx, year in enumerate(merged_years):
        asset_col, liab_col = COLUMN_PAIRS[idx]
        ws[f"{asset_col}5"] = datetime.strptime(year.fye_date, "%Y-%m-%d")
        ws[f"{asset_col}6"] = year.nature_of_financials
        ws[f"{asset_col}7"] = year.period_in_months

        for row, (field_name, _label) in ASSET_ROWS.items():
            v = _to_thousands(year.values.get(field_name), year.source_unit_scale)
            if v is not None:
                ws[f"{asset_col}{row}"] = v

        for row, (field_name, _label) in LIABILITY_EQUITY_ROWS.items():
            v = _to_thousands(year.values.get(field_name), year.source_unit_scale)
            if v is not None:
                ws[f"{liab_col}{row}"] = v

        for row, (field_name, _label, _hint) in INCOME_STATEMENT_ROWS.items():
            v = _to_thousands(year.values.get(field_name), year.source_unit_scale)
            if v is not None:
                ws[f"{asset_col}{row}"] = v

    wb.save(output_path)
