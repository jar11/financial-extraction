"""Deterministic identity checks on a merged year: sums the extracted raw
fields the same way the template's own SUM formulas would, and compares
against both the accounting identity (Assets = Liab + Equity) and the
source document's own printed subtotals (via reported_subtotals) — this
automates the cross-checking that Phase 0 round 1 did by hand."""
from __future__ import annotations

from dataclasses import dataclass, field

from .fields import ASSET_ROWS, LIABILITY_EQUITY_ROWS
from .merge import MergedYear

_TOLERANCE = 1.0

_NONCURRENT_ASSET_FIELDS = [n for r, (n, _) in ASSET_ROWS.items() if r < 19]
_CURRENT_ASSET_FIELDS = [n for r, (n, _) in ASSET_ROWS.items() if r >= 19]
_EQUITY_FIELDS = [n for r, (n, _) in LIABILITY_EQUITY_ROWS.items() if r < 19]
_NONCURRENT_LIAB_FIELDS = [n for r, (n, _) in LIABILITY_EQUITY_ROWS.items() if 19 <= r < 27]
_CURRENT_LIAB_FIELDS = [n for r, (n, _) in LIABILITY_EQUITY_ROWS.items() if r >= 27]


def _sum_fields(values: dict[str, float | None], fields: list[str]) -> float:
    # values may come straight from a pandas-backed UI (st.data_editor), where
    # an empty numeric cell is float('nan'), not None — guard both.
    return sum(
        v for f in fields
        if (v := values.get(f)) is not None and not (isinstance(v, float) and v != v)
    )


@dataclass
class IdentityCheckResult:
    fye_date: str
    total_noncurrent_assets: float
    total_current_assets: float
    total_assets: float
    total_equity: float
    total_noncurrent_liabilities: float
    total_current_liabilities: float
    total_liabilities: float
    assets_vs_liab_equity_diff: float
    vs_reported_subtotal_diffs: dict[str, float] = field(default_factory=dict)

    @property
    def balances(self) -> bool:
        return abs(self.assets_vs_liab_equity_diff) <= _TOLERANCE

    @property
    def matches_reported_subtotals(self) -> bool:
        return all(abs(d) <= _TOLERANCE for d in self.vs_reported_subtotal_diffs.values())


def compute_identity(
    values: dict[str, float | None],
    reported_subtotals: dict[str, float | None] | None = None,
    fye_date: str = "",
) -> IdentityCheckResult:
    """Pure function over a plain values dict — reused by run.py (on the raw
    extracted values) and by app.py (on the analyst's live-edited values in
    the Review & Approve screen, so the balance indicator updates as they
    correct fields)."""
    reported_subtotals = reported_subtotals or {}
    nca = _sum_fields(values, _NONCURRENT_ASSET_FIELDS)
    ca = _sum_fields(values, _CURRENT_ASSET_FIELDS)
    ta = nca + ca
    eq = _sum_fields(values, _EQUITY_FIELDS)
    ncl = _sum_fields(values, _NONCURRENT_LIAB_FIELDS)
    cl = _sum_fields(values, _CURRENT_LIAB_FIELDS)
    tl = ncl + cl
    tle = tl + eq

    computed = {
        "total_noncurrent_assets": nca,
        "total_current_assets": ca,
        "total_assets": ta,
        "total_equity": eq,
        "total_noncurrent_liabilities": ncl,
        "total_current_liabilities": cl,
        "total_liabilities": tl,
    }
    subtotal_diffs = {}
    for key, computed_value in computed.items():
        reported = reported_subtotals.get(key)
        if reported is not None:
            diff = computed_value - reported
            if abs(diff) > _TOLERANCE:
                subtotal_diffs[key] = diff

    return IdentityCheckResult(
        fye_date=fye_date,
        total_noncurrent_assets=nca,
        total_current_assets=ca,
        total_assets=ta,
        total_equity=eq,
        total_noncurrent_liabilities=ncl,
        total_current_liabilities=cl,
        total_liabilities=tl,
        assets_vs_liab_equity_diff=ta - tle,
        vs_reported_subtotal_diffs=subtotal_diffs,
    )


def check_year(year: MergedYear) -> IdentityCheckResult:
    return compute_identity(year.values, year.reported_subtotals, year.fye_date)


@dataclass
class IncomeStatementResult:
    fye_date: str
    gross_profit: float
    operating_profit: float
    net_profit_before_rp_interest: float
    net_profit_before_exceptional: float
    net_profit_after_exceptional: float
    ebitda: float
    vs_reported_diffs: dict[str, float] = field(default_factory=dict)

    @property
    def reconciles(self) -> bool:
        return all(abs(d) <= _TOLERANCE for d in self.vs_reported_diffs.values())


def compute_income_statement(
    values: dict[str, float | None],
    reported_subtotals: dict[str, float | None] | None = None,
    fye_date: str = "",
) -> IncomeStatementResult:
    """Replicates the Spreads template's exact P&L formula chain (rows
    41-62) from the raw extracted fields — catches errors like Finance
    Costs being folded into other_operating_income_expense instead of
    interest_expenses, or depreciation embedded in G&A never being broken
    out, neither of which the Balance Sheet identity check can see."""
    g = lambda f: values.get(f) or 0.0  # noqa: E731 — null-safe like _sum_fields

    gross_profit = g("net_revenue") - g("cost_of_sales") - g("depreciation_in_cogs")
    operating_profit = (
        gross_profit
        - g("other_operating_income_expense")
        - g("impairment_loss_on_trade_receivable")
        - g("ga_and_selling_expenses")
    )
    net_profit_before_rp = operating_profit - g("management_remuneration") - g("interest_expenses")
    net_profit_before_exceptional = (
        net_profit_before_rp
        - g("interest_on_related_party_loans")
        - g("tax_expenses")
        - g("depreciation")
    )
    net_profit_after_exceptional = (
        net_profit_before_exceptional
        + g("other_non_operating_income")
        - g("interest_on_shareholders_loan")
        + g("revaluations_and_fair_value_changes")
    )
    ebitda = (
        net_profit_before_exceptional
        + g("depreciation")
        + g("tax_expenses")
        + g("interest_on_related_party_loans")
        + g("interest_expenses")
        + g("depreciation_in_cogs")
    )

    reported_subtotals = reported_subtotals or {}
    diffs = {}
    reported_gp = reported_subtotals.get("reported_gross_profit")
    if reported_gp is not None and abs(gross_profit - reported_gp) > _TOLERANCE:
        diffs["reported_gross_profit"] = gross_profit - reported_gp
    reported_np = reported_subtotals.get("reported_net_profit_for_period")
    if reported_np is not None and abs(net_profit_after_exceptional - reported_np) > _TOLERANCE:
        diffs["reported_net_profit_for_period"] = net_profit_after_exceptional - reported_np

    return IncomeStatementResult(
        fye_date=fye_date,
        gross_profit=gross_profit,
        operating_profit=operating_profit,
        net_profit_before_rp_interest=net_profit_before_rp,
        net_profit_before_exceptional=net_profit_before_exceptional,
        net_profit_after_exceptional=net_profit_after_exceptional,
        ebitda=ebitda,
        vs_reported_diffs=diffs,
    )


def check_income_statement(year: MergedYear) -> IncomeStatementResult:
    return compute_income_statement(year.values, year.reported_subtotals, year.fye_date)
