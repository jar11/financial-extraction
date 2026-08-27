"""Builds a QC status + findings summary from merged years — the single
source of truth for "does this workbook balance," shared by fill_template.py
(the workbook's own status banner) and app.py (the summary email body), so
the two never disagree about whether a borrower needs manual review."""
from __future__ import annotations

from dataclasses import dataclass, field

from .identity_check import check_income_statement, check_year
from .merge import MergedYear

# Prefix on an error-level finding string, so a caller can tell it apart from
# an informational one (e.g. to render it with error severity in a UI).
QC_ERROR_PREFIX = "QC ERROR:"


@dataclass
class YearFinding:
    fye_date: str
    nature_of_financials: str
    source_file: str
    balances: bool
    total_assets: float
    total_liabilities_equity: float
    diff: float
    net_revenue: float | None
    net_profit_after_exceptional: float | None
    ebitda: float | None
    subtotal_mismatches: list[str] = field(default_factory=list)
    pl_mismatches: list[str] = field(default_factory=list)
    cross_check_conflicts: int = 0
    restatements: int = 0


@dataclass
class QCReport:
    status: str  # "PASSED" or "ERROR"
    years: list[YearFinding] = field(default_factory=list)
    # QC_ERROR_PREFIX-prefixed, one per failing check — safe to surface
    # directly to a human (analyst UI, email, CLI) as-is.
    messages: list[str] = field(default_factory=list)


def build_qc_report(slots: list[MergedYear | None]) -> QCReport:
    years = [y for y in slots if y is not None]
    findings: list[YearFinding] = []
    messages: list[str] = []
    status = "PASSED"

    for year in years:
        identity = check_year(year)
        income = check_income_statement(year)

        subtotal_mismatches = [
            f"{key.replace('_', ' ')} differs from the source's own printed subtotal by {diff:,.0f}"
            for key, diff in identity.vs_reported_subtotal_diffs.items()
        ]
        pl_mismatches = [
            f"{key.replace('_', ' ')} differs from the source's own printed figure by {diff:,.0f}"
            for key, diff in income.vs_reported_diffs.items()
        ]

        findings.append(
            YearFinding(
                fye_date=year.fye_date,
                nature_of_financials=year.nature_of_financials,
                source_file=year.source_file,
                balances=identity.balances,
                total_assets=identity.total_assets,
                total_liabilities_equity=identity.total_liabilities + identity.total_equity,
                diff=identity.assets_vs_liab_equity_diff,
                net_revenue=year.values.get("net_revenue"),
                net_profit_after_exceptional=income.net_profit_after_exceptional,
                ebitda=income.ebitda,
                subtotal_mismatches=subtotal_mismatches,
                pl_mismatches=pl_mismatches,
                cross_check_conflicts=len(year.cross_check_conflicts),
                restatements=len(year.restatements),
            )
        )

        if not identity.balances:
            status = "ERROR"
            messages.append(
                f"{QC_ERROR_PREFIX} Balance Sheet does NOT balance for FYE {year.fye_date} "
                f"(Total Assets {identity.total_assets:,.0f} vs Total Liabilities+Equity "
                f"{identity.total_liabilities + identity.total_equity:,.0f}, diff "
                f"{identity.assets_vs_liab_equity_diff:,.0f}) — MANUAL REVIEW REQUIRED before "
                f"relying on this workbook."
            )

    return QCReport(status=status, years=findings, messages=messages)


def format_email_summary(company_name: str, report: QCReport) -> str:
    lines = [f"Financial Spreads summary for {company_name}", ""]

    if report.status == "PASSED":
        lines.append("STATUS: PASSED — Balance Sheet balances for every reported year.")
    else:
        lines.append("STATUS: ERROR — MANUAL REVIEW REQUIRED.")
        lines.append("The Balance Sheet does not balance for at least one reported year — see below.")
    lines.append("")

    lines.append("Findings by fiscal year:")
    for y in report.years:
        lines.append(f"\nFYE {y.fye_date} ({y.nature_of_financials}, source: {y.source_file})")
        lines.append(f"  Balance check: {'OK' if y.balances else f'DOES NOT BALANCE (diff {y.diff:,.0f})'}")
        lines.append(f"  Total Assets: {y.total_assets:,.0f}")
        lines.append(f"  Total Liabilities + Equity: {y.total_liabilities_equity:,.0f}")
        if y.net_revenue is not None:
            lines.append(f"  Net Revenue: {y.net_revenue:,.0f}")
        if y.net_profit_after_exceptional is not None:
            lines.append(f"  Net Profit: {y.net_profit_after_exceptional:,.0f}")
        if y.ebitda is not None:
            lines.append(f"  EBITDA: {y.ebitda:,.0f}")
        for m in y.subtotal_mismatches:
            lines.append(f"  ! {m}")
        for m in y.pl_mismatches:
            lines.append(f"  ! {m}")
        if y.cross_check_conflicts:
            lines.append(f"  ! {y.cross_check_conflicts} unresolved cross-check conflict(s) between source documents — see Review screen.")
        if y.restatements:
            lines.append(f"  - {y.restatements} restatement override(s) applied (a newer report superseded an older comparative figure).")

    lines.append("")
    lines.append(
        "This is an automated extraction — please review the attached workbook, "
        "especially any year flagged above, before using it for credit analysis."
    )
    return "\n".join(lines)
