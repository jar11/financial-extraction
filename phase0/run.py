"""Phase 0 CLI: folder of borrower PDFs + Spreads template -> filled .xlsx.

Usage:
    python -m phase0.run \\
        --input-dir "/path/to/borrower/pdfs" \\
        --template "/path/to/Financial spreads final.xlsx" \\
        --output-dir "/path/to/output"
"""
from __future__ import annotations

import argparse
import glob
import json
import os

from dotenv import load_dotenv

from .extract import extract_document
from .fill_template import fill_workbook
from .identity_check import check_income_statement, check_year
from .llm_client import DEFAULT_MODEL
from .merge import merge_documents


def main() -> None:
    load_dotenv()
    ap = argparse.ArgumentParser(description="Phase 0 extraction + template fill")
    ap.add_argument("--input-dir", required=True, help="Folder of borrower PDFs")
    ap.add_argument("--template", required=True, help="Path to Financial spreads final.xlsx")
    ap.add_argument("--output-dir", required=True)
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--borrower-name", default=None, help="Used for output filenames")
    args = ap.parse_args()

    os.makedirs(args.output_dir, exist_ok=True)
    raw_dir = os.path.join(args.output_dir, "raw")

    pdf_paths = sorted(glob.glob(os.path.join(args.input_dir, "*.pdf")))
    if not pdf_paths:
        raise SystemExit(f"No PDFs found in {args.input_dir}")

    print(f"Found {len(pdf_paths)} PDF(s):")
    for p in pdf_paths:
        print(f"  - {os.path.basename(p)}")

    doc_results = []
    for pdf_path in pdf_paths:
        print(f"\nExtracting {os.path.basename(pdf_path)} with {args.model} ...")
        doc = extract_document(pdf_path, model=args.model, raw_output_dir=raw_dir)
        print(
            f"  -> company={doc.company_name!r} auditor={doc.auditor_name_and_grade!r} "
            f"years={[y.fye_date for y in doc.years]}"
        )
        doc_results.append((os.path.basename(pdf_path), doc))

    merged_years, warnings = merge_documents(doc_results)

    print("\nMerged FYE years (template columns C,E,G,I in order):")
    identity_results = {}
    is_results = {}
    for y in merged_years:
        n_conflicts = len(y.cross_check_conflicts)
        print(
            f"  - {y.fye_date} | {y.nature_of_financials} | {y.period_in_months}mo | "
            f"source={y.source_file} | {n_conflicts} cross-check conflict(s) | "
            f"{len(y.restatements)} restatement override(s)"
        )
        for r in y.restatements:
            print(
                f"      restated: {r.field} {r.old_value:,.0f} ({r.old_source}) -> "
                f"{r.new_value:,.0f} ({r.new_source}, more recent report)"
            )
        result = check_year(y)
        identity_results[y.fye_date] = result
        status = "BALANCES" if result.balances else "DOES NOT BALANCE"
        print(
            f"      Total Assets {result.total_assets:,.0f} vs Total Liab+Equity "
            f"{result.total_liabilities + result.total_equity:,.0f} "
            f"(diff {result.assets_vs_liab_equity_diff:,.0f}) -> {status}"
        )
        if result.vs_reported_subtotal_diffs:
            for key, diff in result.vs_reported_subtotal_diffs.items():
                print(f"      ! {key}: extracted sum differs from source's own printed subtotal by {diff:,.0f}")

        is_result = check_income_statement(y)
        is_results[y.fye_date] = is_result
        print(
            f"      Gross Profit {is_result.gross_profit:,.0f} | Net Profit (after exceptional) "
            f"{is_result.net_profit_after_exceptional:,.0f} | EBITDA {is_result.ebitda:,.0f}"
        )
        if is_result.vs_reported_diffs:
            for key, diff in is_result.vs_reported_diffs.items():
                print(f"      ! {key}: computed P&L differs from source's own printed figure by {diff:,.0f}")
    if warnings:
        print("\nWarnings:")
        for w in warnings:
            print(f"  ! {w}")

    company_name = doc_results[0][1].company_name
    auditor = next(
        (d.auditor_name_and_grade for _, d in doc_results if d.auditor_name_and_grade),
        None,
    )

    borrower_name = args.borrower_name or company_name.replace(" ", "_")
    merged_json_path = os.path.join(args.output_dir, f"{borrower_name}_merged.json")
    with open(merged_json_path, "w") as f:
        json.dump(
            {
                "company_name": company_name,
                "auditor_name_and_grade": auditor,
                "warnings": warnings,
                "years": [
                    {
                        "fye_date": y.fye_date,
                        "source_file": y.source_file,
                        "nature_of_financials": y.nature_of_financials,
                        "period_in_months": y.period_in_months,
                        "source_currency": y.source_currency,
                        "source_unit_scale": y.source_unit_scale,
                        "values": y.values,
                        "provenance": y.provenance,
                        "flags": [f.model_dump() for f in y.flags],
                        "reported_subtotals": y.reported_subtotals,
                        "cross_check_conflicts": [
                            c.__dict__ for c in y.cross_check_conflicts
                        ],
                        "restatements": [r.__dict__ for r in y.restatements],
                        "identity_check": {
                            "total_assets": identity_results[y.fye_date].total_assets,
                            "total_liabilities": identity_results[y.fye_date].total_liabilities,
                            "total_equity": identity_results[y.fye_date].total_equity,
                            "assets_vs_liab_equity_diff": identity_results[y.fye_date].assets_vs_liab_equity_diff,
                            "balances": identity_results[y.fye_date].balances,
                            "vs_reported_subtotal_diffs": identity_results[y.fye_date].vs_reported_subtotal_diffs,
                        },
                        "income_statement_check": {
                            "gross_profit": is_results[y.fye_date].gross_profit,
                            "operating_profit": is_results[y.fye_date].operating_profit,
                            "net_profit_before_exceptional": is_results[y.fye_date].net_profit_before_exceptional,
                            "net_profit_after_exceptional": is_results[y.fye_date].net_profit_after_exceptional,
                            "ebitda": is_results[y.fye_date].ebitda,
                            "reconciles": is_results[y.fye_date].reconciles,
                            "vs_reported_diffs": is_results[y.fye_date].vs_reported_diffs,
                        },
                    }
                    for y in merged_years
                ],
            },
            f,
            indent=2,
        )
    print(f"\nWrote merged JSON: {merged_json_path}")

    output_xlsx = os.path.join(args.output_dir, f"{borrower_name}_analysis.xlsx")
    fill_warnings = fill_workbook(args.template, merged_years, company_name, auditor, output_xlsx)
    for w in fill_warnings:
        print(f"  ! {w}")
    print(f"Wrote filled workbook: {output_xlsx}")


if __name__ == "__main__":
    main()
