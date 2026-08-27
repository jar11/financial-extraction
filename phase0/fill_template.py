"""Fills the "Financial spreads final.xlsx" Spreads sheet, writing only into
raw input cells (never formula cells) per the mapping in fields.py."""
from __future__ import annotations

from datetime import datetime

import openpyxl
from openpyxl.styles import Alignment, Font, PatternFill

from .fields import (
    ASSET_ROWS,
    COLUMN_PAIRS,
    INCOME_STATEMENT_ROWS,
    LIABILITY_EQUITY_ROWS,
    UNIT_MULTIPLIER,
)
from .merge import MergedYear, assign_year_columns
from .report import build_qc_report

_HEADER_ROWS = (3, 5, 6, 7)
_ALL_DATA_ROWS = (
    list(ASSET_ROWS.keys()) + list(LIABILITY_EQUITY_ROWS.keys()) + list(INCOME_STATEMENT_ROWS.keys())
)
# Summary sheet's own column layout (C,D,E,F) lines up 1:1, in order, with
# the Spreads sheet's asset columns (C,E,G,I) from COLUMN_PAIRS.
_SUMMARY_AUDITOR_COLS = ("C", "D", "E", "F")


def _detect_thousands_divisor(ws) -> int:
    """Reads the template's own row-8 label ("Amount in AED'000" vs "Amount
    in AED") to decide whether values need dividing by 1000 — templates
    vary on this (confirmed: one borrower's template used whole AED units,
    not thousands, despite looking structurally identical otherwise), so
    this must be read from the template, never assumed."""
    label = str(ws["B8"].value or "")
    return 1_000 if "000" in label else 1


def _to_output_units(
    value: float | None,
    source_unit_scale: str,
    divisor: int,
    annualize_factor: float = 1.0,
) -> float | None:
    # A pandas-backed UI (st.data_editor) represents an empty numeric cell as
    # NaN, not None — guard against that reaching an Excel cell as a literal
    # NaN even though app.py should already normalize it to None first.
    if value is None or (isinstance(value, float) and value != value):
        return None
    whole_aed = value * UNIT_MULTIPLIER.get(source_unit_scale, 1) * annualize_factor
    return round(whole_aed / divisor, 3)


def _annualize_factor(period_in_months: float | None) -> float:
    """Income-statement figures for a period that isn't 12 months (a stub
    first year, a short interim) get scaled to a 12-month-equivalent basis
    before being written — confirmed against a hand-built reference
    workbook, where the analyst wrote the ALREADY-annualized P&L figures
    directly into the primary data cells (not a separate ratio column) and
    flagged this via the Nature of Financials label. Balance-sheet figures
    are a point-in-time stock, not a flow, so they are never annualized."""
    if not period_in_months or period_in_months == 12:
        return 1.0
    return 12.0 / period_in_months


# (section title, rows dict, row-filter, tuple-unpack arity) — mirrors the
# section grouping used in phase0/prompt.py's _format_field_list, so the raw
# data sheet reads in the same order an analyst would scan the source PDF.
_RAW_DATA_SECTIONS = [
    ("Non-Current Assets", ASSET_ROWS, lambda row: row < 19),
    ("Current Assets", ASSET_ROWS, lambda row: row >= 19),
    ("Equity", LIABILITY_EQUITY_ROWS, lambda row: row < 19),
    ("Non-Current Liabilities", LIABILITY_EQUITY_ROWS, lambda row: 19 <= row < 27),
    ("Current Liabilities", LIABILITY_EQUITY_ROWS, lambda row: row >= 27),
]


def _add_raw_data_sheet(wb, slots: list[MergedYear | None], report) -> None:
    """Writes every canonical field's printed label and its extracted value,
    per fiscal year, exactly as read from the source document — currency-
    converted to AED and unit-normalized (per merge.py), but NOT divided into
    the template's display units and NOT annualized — so it can be checked
    directly against the audited financials' own printed figures, independent
    of the Spreads sheet's template formatting."""
    if "Raw Data" in wb.sheetnames:
        del wb["Raw Data"]
    ws = wb.create_sheet("Raw Data")

    bold = Font(bold=True)
    year_cols = [(i, y) for i, y in enumerate(slots) if y is not None]

    _write_qc_banner(ws, report)

    ws["A2"] = "Raw Data (values in whole AED, currency-converted, pre-annualization)"
    ws["A2"].font = bold

    header_row = 4
    ws.cell(row=header_row, column=1, value="Section").font = bold
    ws.cell(row=header_row, column=2, value="Label (as printed on template)").font = bold
    ws.cell(row=header_row, column=3, value="Canonical Field").font = bold
    col_for_slot: dict[int, int] = {}
    col = 4
    for slot_idx, year in year_cols:
        col_for_slot[slot_idx] = col
        header = f"FYE {year.fye_date} ({year.nature_of_financials})"
        sub = f"{year.source_file}"
        c = ws.cell(row=header_row, column=col, value=header)
        c.font = bold
        c.alignment = Alignment(wrap_text=True)
        ws.cell(row=header_row + 1, column=col, value=sub)
        col += 1
    flags_col = col
    ws.cell(row=header_row, column=flags_col, value="Flags / Notes").font = bold

    def write_field_row(row: int, field_name: str, label: str) -> None:
        ws.cell(row=row, column=2, value=label)
        ws.cell(row=row, column=3, value=field_name)
        notes = []
        for slot_idx, year in year_cols:
            v = year.values.get(field_name)
            if v is not None:
                ws.cell(row=row, column=col_for_slot[slot_idx], value=round(v, 3))
            for flag in year.flags:
                if flag.field == field_name:
                    notes.append(f"FYE {year.fye_date}: [{flag.type}] {flag.note}")
        if notes:
            ws.cell(row=row, column=flags_col, value="\n".join(notes)).alignment = Alignment(wrap_text=True)

    row = header_row + 2
    for title, rows_dict, row_filter in _RAW_DATA_SECTIONS:
        ws.cell(row=row, column=1, value=title).font = bold
        row += 1
        for template_row, (field_name, label) in sorted(rows_dict.items()):
            if not row_filter(template_row):
                continue
            write_field_row(row, field_name, label)
            row += 1

    ws.cell(row=row, column=1, value="Income Statement").font = bold
    row += 1
    for template_row, (field_name, label, _hint) in sorted(INCOME_STATEMENT_ROWS.items()):
        write_field_row(row, field_name, label)
        row += 1

    ws.column_dimensions["A"].width = 22
    ws.column_dimensions["B"].width = 34
    ws.column_dimensions["C"].width = 30
    for slot_idx, _year in year_cols:
        ws.column_dimensions[ws.cell(row=header_row, column=col_for_slot[slot_idx]).column_letter].width = 18
    ws.column_dimensions[ws.cell(row=header_row, column=flags_col).column_letter].width = 50


def _write_qc_banner(ws, report) -> None:
    """Writes a hard-to-miss QC status banner into row 1 of the given sheet
    (empty on the template across its full width) — a broken balance sheet
    must never look like a clean output just because the analyst didn't
    scroll down to check the balance indicator."""
    ws.merge_cells("A1:H1")
    cell = ws["A1"]
    cell.font = Font(bold=True, color="FFFFFF", size=12)
    cell.alignment = Alignment(horizontal="left", vertical="center")
    if report.status == "PASSED":
        cell.value = "QC STATUS: PASSED — Balance Sheet balances for every reported year."
        cell.fill = PatternFill(start_color="2E7D32", end_color="2E7D32", fill_type="solid")
    else:
        cell.value = (
            "QC STATUS: ERROR — MANUAL REVIEW REQUIRED. " + " ".join(report.messages)
        )
        cell.fill = PatternFill(start_color="C62828", end_color="C62828", fill_type="solid")
    ws.row_dimensions[1].height = 30


def fill_workbook(
    template_path: str,
    merged_years: list[MergedYear],
    company_name: str,
    auditor_name_and_grade: str | None,
    output_path: str,
) -> list[str]:
    """Returns any column-assignment warnings (e.g. an audited year or an
    extra interim period that didn't fit in the template's 4 slots) plus any
    QC_ERROR_PREFIX-prefixed message from report.build_qc_report (a year
    whose Balance Sheet doesn't balance) — the same failures are also written
    as a status banner into the workbook itself (Spreads!A1 and Raw Data!A1)
    so a broken balance sheet can't silently look like a clean output.

    auditor_name_and_grade is a FALLBACK, used only for a year that doesn't
    carry its own auditor (e.g. the analyst typed one in manually before an
    extraction ran) — each MergedYear's own auditor_name_and_grade (which
    can differ year to year if the borrower changed audit firms) takes
    priority and is written per-column, not just once globally."""
    wb = openpyxl.load_workbook(template_path)
    ws = wb["Spreads"]
    summary_ws = wb["Summary"] if "Summary" in wb.sheetnames else None

    ws["C2"] = company_name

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
        if summary_ws is not None:
            summary_ws[f"{_SUMMARY_AUDITOR_COLS[idx]}4"] = None

        if year is None:
            continue

        # The manual fallback is only a stand-in for a missed extraction on
        # an AUDITED year — an In-House year genuinely has no auditor, and
        # must not silently inherit a different year's audit firm name.
        year_auditor = year.auditor_name_and_grade
        if not year_auditor and year.nature_of_financials == "Audited":
            year_auditor = auditor_name_and_grade
        ws[f"{asset_col}3"] = year_auditor or ""
        ws[f"{asset_col}5"] = datetime.strptime(year.fye_date, "%Y-%m-%d")

        factor = _annualize_factor(year.period_in_months)
        nature_label = year.nature_of_financials
        if factor != 1.0:
            nature_label = f"{nature_label}\n(P&L annualised x12/{int(year.period_in_months)})"
        ws[f"{asset_col}6"] = nature_label
        ws[f"{asset_col}7"] = year.period_in_months
        if summary_ws is not None:
            summary_ws[f"{_SUMMARY_AUDITOR_COLS[idx]}4"] = year_auditor or ""

        for row, (field_name, _label) in ASSET_ROWS.items():
            v = _to_output_units(year.values.get(field_name), year.source_unit_scale, divisor)
            if v is not None:
                ws[f"{asset_col}{row}"] = v

        for row, (field_name, _label) in LIABILITY_EQUITY_ROWS.items():
            v = _to_output_units(year.values.get(field_name), year.source_unit_scale, divisor)
            if v is not None:
                ws[f"{liab_col}{row}"] = v

        for row, (field_name, _label, _hint) in INCOME_STATEMENT_ROWS.items():
            v = _to_output_units(year.values.get(field_name), year.source_unit_scale, divisor, factor)
            if v is not None:
                ws[f"{asset_col}{row}"] = v

    report = build_qc_report(slots)
    _write_qc_banner(ws, report)
    _add_raw_data_sheet(wb, slots, report)

    wb.save(output_path)
    return warnings + report.messages
