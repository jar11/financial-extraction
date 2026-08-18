"""
Canonical field list for Phase 0 extraction, one-to-one with the raw input
cells of the "Financial spreads final.xlsx" template's `Spreads` sheet.

Single source of truth: row numbers here must match the template exactly.
Both the extraction prompt (prompt.py) and the template filler
(fill_template.py) import from this module so the two never drift apart.

Value columns on the Spreads sheet:
  Assets side:            C, E, G, I   (one column per FYE year)
  Liabilities/Equity side: L, N, P, R  (mirrors the same 4 years)
  Income statement:       C, E, G, I   (same columns as assets)

Sign convention for income-statement fields: every field is stored as the
POSITIVE magnitude of that line item as printed/derived from the source
(never the negative-in-parentheses form). The Spreads template's own
formulas decide whether to add or subtract each field — see the "formula"
column below, which is why this matters:
  - fields subtracted in the template (cost_of_sales, depreciation_in_cogs,
    ga_and_selling_expenses, management_remuneration, interest_expenses,
    interest_on_related_party_loans, tax_expenses, depreciation,
    interest_on_shareholders_loan): report the expense as a positive number.
  - other_operating_income_expense (subtracted): positive = net expense,
    negative = net income.
  - other_non_operating_income, revaluations_and_fair_value_changes (added):
    positive = gain/income, negative = loss.
"""

# row -> (field_name, label as printed on template)
ASSET_ROWS = {
    10: ("ppe", "Property, Plant & Equipment"),
    11: ("due_from_related_parties_noncurrent", "Due from Related parties (non-current)"),
    12: ("right_of_use_assets", "Right of use assets"),
    13: ("intangible_assets", "Intangible Assets"),
    14: ("capital_work_in_progress", "Capital work in progress"),
    15: ("other_non_current_assets", "Other non-current assets"),
    19: ("cash_and_bank", "Cash in hand & Bank balance"),
    20: ("advances_paid_to_suppliers", "Advances Paid to suppliers"),
    21: ("trade_debtors", "Trade Debtors"),
    22: ("due_from_related_parties_current", "Due from related parties (current)"),
    23: ("inventories", "Inventories"),
    24: ("bank_margin_deposits", "Bank Margin Deposits"),
    25: ("prepayments", "Pre-payments"),
    26: ("other_current_assets", "Other current assets"),
}

# row -> (field_name, label). These are written into the L/N/P/R columns.
LIABILITY_EQUITY_ROWS = {
    10: ("share_capital", "Share Capital"),
    11: ("statutory_reserve", "Statutory Reserve"),
    12: ("partners_current_account", "Partner's Current Account"),
    13: ("retained_earnings", "Retained Earnings (Loss)"),
    14: ("current_translation_reserve", "Current Translation Reserve"),
    15: ("revaluation_reserve", "Revaluation Reserve"),
    19: ("provision_for_gratuity", "Provision for Gratuity"),
    20: ("lease_liabilities_noncurrent", "Lease Liabilities (non-current)"),
    21: ("deferred_tax_liabilities", "Deferred Tax liabilities"),
    22: ("due_to_related_parties_noncurrent", "Due to Related parties (non-current)"),
    23: ("long_term_debt", "Long Term Portion of Long Term Debt"),
    27: ("short_term_bank_borrowings", "Short Term Bank Borrowings"),
    28: ("short_term_portion_of_long_term_debt", "Short Term Portion of Long Term Debt"),
    29: ("trade_payables", "Trade Payables"),
    30: ("advances_received", "Advances Received"),
    31: ("due_to_related_parties_current", "Due to Related Parties (current)"),
    32: ("lease_liabilities_current", "Lease Liabilities (current)"),
}

# row -> (field_name, label, formula_hint). formula_hint documents exactly
# how the template combines this field, for sign-convention purposes only.
INCOME_STATEMENT_ROWS = {
    40: ("net_revenue", "Net Revenue", None),
    41: ("third_party_revenue", "3rd Party Revenue", None),
    42: ("related_party_revenue", "Related Party Revenue", None),
    43: ("cost_of_sales", "Cost of Sales", "Gross Profit = Net Revenue - Cost of Sales - Depreciation(COGS). The template subtracts depreciation_in_cogs SEPARATELY from this field, so if the face 'Cost of revenue'/'Cost of sales' total already has a depreciation component baked into its own sum (check the Cost of Sales note — it commonly lists Opening inventories + Purchases + Freight + Depreciation + Direct labour - Closing inventories as its components), you MUST EXCLUDE that depreciation component from cost_of_sales here (cost_of_sales = face total MINUS the embedded depreciation) so it is not counted twice. Report the excluded amount in depreciation_in_cogs instead. If there is no separate depreciation component disclosed within the cost-of-sales note at all, report the face total as-is and leave depreciation_in_cogs null."),
    44: ("depreciation_in_cogs", "Depreciation (Part of COGS)", "Gross Profit = Net Revenue - Cost of Sales - Depreciation(COGS). This is the portion of total depreciation allocated to Cost of Sales, found within the Cost of Sales note (e.g. its own 'Depreciation' line item, or a PP&E depreciation-allocation note's 'Cost of revenue' column) — MANDATORY NOTE SEARCH: check for it even when the P&L face just shows one 'Cost of sales' number. When you extract a value here, cost_of_sales (above) must have that same amount EXCLUDED from it — see that field's instruction. Never populate both fields such that cost_of_sales still contains this amount too."),
    46: ("other_operating_income_expense", "Other Operating Income/Exp.", "Operating Profit = Gross Profit - Other Op Inc/Exp - G&A (positive=net expense, negative=net income). MUST NOT include Finance Costs/Interest Expense — that belongs ONLY in interest_expenses (below), which has its own dedicated field precisely so EBITDA's add-back works. Finance INCOME, by contrast, belongs HERE (netted together with the other items), never in interest_expenses. If the source shows one combined 'Other income/(expenses)' bracket containing e.g. 'Other gain/(loss)', 'Finance income', and 'Finance costs' together, split it: Finance costs -> interest_expenses; ALL other items in that bracket (Other gain/loss, Finance income, forex, remission of liability) -> other_operating_income_expense, netted TOGETHER into one number — do not drop Finance income from this sum just because it sounds like it should pair with Finance costs; it does not. Apply the sign convention to EACH item individually before summing (a gain/income item contributes negatively, a loss/expense item contributes positively) rather than copying one item's printed sign as if it already represented the whole net position. Do not report the bracket's own combined subtotal here — recompute it yourself as (loss items, positive) minus (gain/income items) to verify your arithmetic."),
    47: ("ga_and_selling_expenses", "General Admin & Selling Exp.", "Operating Profit = Gross Profit - Other Op Inc/Exp - G&A. The template subtracts 'depreciation' (row 54) SEPARATELY from this field, so if the face 'General, administrative and selling expenses' total already has a depreciation component baked into its own sum (check the G&A note — it commonly lists Salaries + Freight + Utilities + ... + Depreciation on PP&E + Depreciation on right-of-use asset + ... as its components), you MUST EXCLUDE that depreciation component from ga_and_selling_expenses here (ga_and_selling_expenses = face total MINUS the embedded depreciation) so it is not counted twice. Report the excluded amount in 'depreciation' instead — see that field's instruction. If no depreciation component is disclosed within the G&A note at all, report the face total as-is."),
    49: ("management_remuneration", "Management Remuneration", "= Operating Profit - Mgmt Remun - Interest Expenses"),
    50: ("interest_expenses", "Interest Expenses", "= Operating Profit - Mgmt Remun - Interest Expenses. Maps to 'Finance costs' / 'Interest expense' / 'Bank interest' wherever it is disclosed — on the face of the P&L, or inside a combined 'Other income/(expenses)' note. ALWAYS extract it here even when the source only shows it netted inside a larger bracket; never leave this null while that same amount sits inside other_operating_income_expense instead — see that field's note."),
    52: ("interest_on_related_party_loans", "Interest on Related Party Loans", "= prior - RP interest - Tax - Depreciation"),
    53: ("tax_expenses", "Tax Expenses", "= prior - RP interest - Tax - Depreciation"),
    54: ("depreciation", "Depreciation", "= prior - RP interest - Tax - Depreciation. MANDATORY NOTE SEARCH: depreciation is very often NOT its own line on the face of the P&L — it is bundled invisibly inside 'General, administrative and selling expenses' (row 47) instead. You MUST check the General & Administrative expenses note (or a PP&E depreciation-allocation note) for the depreciation charge for the year even when the P&L face doesn't show it separately, and put that figure here — do not leave this null just because the P&L face has no explicit 'Depreciation' line. When you extract a value here, ga_and_selling_expenses (row 47) must have that same amount EXCLUDED from it — see that field's instruction; never populate both fields such that ga_and_selling_expenses still contains this amount too. EBITDA adds this back AND depreciation_in_cogs separately, so this field must hold ONLY the non-COGS (General/Admin/Selling-embedded) portion of depreciation, never the total — e.g. from a PP&E depreciation-allocation note with columns like 'Cost of revenue' (that portion is depreciation_in_cogs) and 'General, administrative and selling expenses' (that portion is this field, depreciation). Adding the note's two columns should reproduce the total depreciation charge for the year; if you can only find ONE combined total depreciation figure with no allocation note, report that whole figure here as depreciation, leave depreciation_in_cogs null, and add an UNCLEAR flag noting the split wasn't disclosed — do not guess a split."),
    56: ("other_non_operating_income", "Other non-operating income", "Net Profit(after) = prior + Other non-op income - Interest(SH loan) + Revaluations (positive=gain)"),
    57: ("interest_on_shareholders_loan", "Interest on shareholder's loan", "subtracted (positive=expense)"),
    58: ("revaluations_and_fair_value_changes", "Revaluations and Changes in Fair value", "added (positive=gain, negative=loss)"),
}

ALL_BALANCE_SHEET_FIELDS = {name for name, _ in ASSET_ROWS.values()} | {
    name for name, _ in LIABILITY_EQUITY_ROWS.values()
}
ALL_INCOME_STATEMENT_FIELDS = {name for name, _, _ in INCOME_STATEMENT_ROWS.values()}
ALL_VALUE_FIELDS = ALL_BALANCE_SHEET_FIELDS | ALL_INCOME_STATEMENT_FIELDS

# Template value-column pairs, one per FYE year slot, oldest to newest.
# (assets/income-statement column, liabilities/equity column)
COLUMN_PAIRS = [("C", "L"), ("E", "N"), ("G", "P"), ("I", "R")]

# Multiplier to convert a value in the document's stated unit scale to whole AED units.
UNIT_MULTIPLIER = {"units": 1, "thousands": 1_000, "millions": 1_000_000}

# Auxiliary subtotals the model reports for identity cross-checking only —
# these are NEVER written to the template (Total rows there are formulas),
# but they let run.py automatically catch a values-sum that doesn't
# reconcile against the source's own printed subtotal (e.g. an OCR digit
# error or a silently-dropped line item), without a human re-reading the PDF.
SUBTOTAL_FIELDS = [
    "total_noncurrent_assets",
    "total_current_assets",
    "total_assets",
    "total_equity",
    "total_noncurrent_liabilities",
    "total_current_liabilities",
    "total_liabilities",
    "reported_gross_profit",
    "reported_net_profit_for_period",
]
