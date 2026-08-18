"""STAGE 6 — Excel Writer (blueprint §2, §10 rule 4).

Sheet 1: Extracted Data (years as columns, confidence color, provenance as
comments). Sheet 2: Ratios — native Excel formulas referencing Sheet 1, so
the analyst can trace and edit live, not just read a precomputed number.
Sheet 3: Flags & Audit Trail. Sheet 4: Raw provenance snippets.
"""
from __future__ import annotations

import re
from pathlib import Path

from openpyxl import Workbook
from openpyxl.comments import Comment
from openpyxl.styles import PatternFill
from openpyxl.utils import get_column_letter

from schemas.models import CanonicalJob

GREEN = PatternFill("solid", fgColor="C6EFCE")
AMBER = PatternFill("solid", fgColor="FFEB9C")
RED = PatternFill("solid", fgColor="FFC7CE")

FIRST_DATA_ROW = 3
FIRST_VALUE_COLUMN = 3  # column A = canonical key, B = label as printed

_IDENTIFIER_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def _confidence_fill(confidence: float) -> PatternFill:
    if confidence >= 0.85:
        return GREEN
    if confidence >= 0.60:
        return AMBER
    return RED


def _write_extracted_data(wb: Workbook, job: CanonicalJob, fiscal_years: list[str]) -> dict[str, int]:
    ws = wb.active
    ws.title = "Extracted Data"
    ws.append([f"Currency: {job.metadata.currency}", f"Units: {job.metadata.unit_scale}"])
    ws.append(["Canonical Key", "Label as Printed", *fiscal_years])

    key_row: dict[str, int] = {}
    for line_item in job.line_items:
        row_values = [line_item.canonical_key, line_item.label_as_printed]
        row_values.extend(
            line_item.values[fy].value if fy in line_item.values else None for fy in fiscal_years
        )
        ws.append(row_values)
        row_num = ws.max_row
        key_row[line_item.canonical_key] = row_num

        for col_offset, fy in enumerate(fiscal_years):
            lv = line_item.values.get(fy)
            if not lv:
                continue
            cell = ws.cell(row=row_num, column=FIRST_VALUE_COLUMN + col_offset)
            cell.fill = _confidence_fill(lv.confidence)
            if lv.provenance:
                snippet = lv.provenance[0].snippet or "(no snippet)"
                cell.comment = Comment(f"confidence={lv.confidence}\n{snippet}", "pipeline")
    return key_row


def _expression_to_excel_formula(expression: str, col_letter: str, key_row: dict[str, int]) -> str | None:
    missing = [ident for ident in _IDENTIFIER_RE.findall(expression) if ident not in key_row]
    if missing:
        return None

    def repl(match: re.Match) -> str:
        row = key_row[match.group(0)]
        return f"'Extracted Data'!{col_letter}{row}"

    return "=" + _IDENTIFIER_RE.sub(repl, expression)


def _write_ratios(wb: Workbook, formula_results: list[dict], fiscal_years: list[str], key_row: dict[str, int]) -> None:
    ws = wb.create_sheet("Ratios")
    ws.append(["Metric", *fiscal_years])
    for row in formula_results:
        cells = [row["name"]]
        for col_offset, fy in enumerate(fiscal_years):
            outcome = row["values"].get(fy, {})
            if outcome.get("flag"):
                cells.append(outcome["flag"])
                continue
            col_letter = get_column_letter(FIRST_VALUE_COLUMN + col_offset)
            formula = _expression_to_excel_formula(row["expression"], col_letter, key_row)
            cells.append(formula if formula else outcome.get("value"))
        ws.append(cells)


def _write_flags(wb: Workbook, job: CanonicalJob) -> None:
    ws = wb.create_sheet("Flags & Audit Trail")
    ws.append(["Canonical Key", "Fiscal Year", "Flag Type", "Note"])
    for line_item in job.line_items:
        for fy, lv in line_item.values.items():
            for flag in lv.flags:
                ws.append([line_item.canonical_key, fy, flag.type, flag.note])
    for check in job.identity_checks:
        for fy, verdict in check.results.items():
            ws.append([check.check, fy, verdict, ""])


def _write_provenance(wb: Workbook, job: CanonicalJob) -> None:
    ws = wb.create_sheet("Provenance")
    ws.append(["Canonical Key", "Fiscal Year", "File", "Page", "Table", "Row", "Snippet"])
    for line_item in job.line_items:
        for fy, lv in line_item.values.items():
            for p in lv.provenance:
                ws.append([line_item.canonical_key, fy, p.file_id, p.page, p.table, p.row, p.snippet])


def write_excel(job: CanonicalJob, formula_results: list[dict], out_path: Path) -> Path:
    fiscal_years = [fy.label for fy in job.metadata.fiscal_years]
    wb = Workbook()

    key_row = _write_extracted_data(wb, job, fiscal_years)
    _write_ratios(wb, formula_results, fiscal_years, key_row)
    _write_flags(wb, job)
    _write_provenance(wb, job)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(out_path)
    return out_path
