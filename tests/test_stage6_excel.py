from pathlib import Path

from openpyxl import load_workbook

from pipeline.stage5_formulas import DEFAULT_FORMULA_PACK, apply_formulas
from pipeline.stage6_excel import write_excel
from schemas.models import CanonicalJob, FiscalYear, JobMetadata, LineItem, LineItemValue


def _job() -> CanonicalJob:
    line_items = [
        LineItem(
            canonical_key="current_assets",
            label_as_printed="Current assets",
            values={"FY2024": LineItemValue(value=148250, confidence=0.95)},
        ),
        LineItem(
            canonical_key="current_liabilities",
            label_as_printed="Current liabilities",
            values={"FY2024": LineItemValue(value=96400, confidence=0.95)},
        ),
    ]
    metadata = JobMetadata(currency="AED", unit_scale="thousands", fiscal_years=[FiscalYear(label="FY2024")])
    return CanonicalJob(job_id="j_test", metadata=metadata, line_items=line_items)


def test_write_excel_produces_expected_sheets(tmp_path: Path):
    job = _job()
    formula_results = apply_formulas(job.line_items, ["FY2024"], formulas=DEFAULT_FORMULA_PACK)

    out_path = write_excel(job, formula_results, tmp_path / "out.xlsx")

    wb = load_workbook(out_path)
    assert wb.sheetnames == ["Extracted Data", "Ratios", "Flags & Audit Trail", "Provenance"]

    ws = wb["Extracted Data"]
    assert ws.cell(row=3, column=1).value == "current_assets"
    assert ws.cell(row=3, column=3).value == 148250


def test_ratios_sheet_writes_live_formula_referencing_extracted_data(tmp_path: Path):
    job = _job()
    formula_results = apply_formulas(job.line_items, ["FY2024"], formulas=DEFAULT_FORMULA_PACK)

    out_path = write_excel(job, formula_results, tmp_path / "out.xlsx")

    wb = load_workbook(out_path)
    ws = wb["Ratios"]
    header = [cell.value for cell in ws[1]]
    current_ratio_row = next(row for row in ws.iter_rows(min_row=2) if row[0].value == "Current Ratio")
    formula_cell = current_ratio_row[header.index("FY2024")]

    assert formula_cell.value == "='Extracted Data'!C3 / 'Extracted Data'!C4"
