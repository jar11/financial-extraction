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
    ga_and_selling_expenses, impairment_loss_on_trade_receivable,
    management_remuneration, interest_expenses,
    interest_on_related_party_loans, tax_expenses, depreciation,
    interest_on_shareholders_loan): report the expense as a positive number.
  - other_operating_income_expense (subtracted): positive = net expense,
    negative = net income.
  - other_non_operating_income, revaluations_and_fair_value_changes (added):
    positive = gain/income, negative = loss.

Sign convention for balance-sheet fields is the opposite of income-statement
fields in one respect: most BS fields are naturally one-directional
(assets/liabilities are positive magnitudes as printed), but a handful can
be genuinely NEGATIVE because they represent a NET position, and must keep
their printed/natural sign rather than being forced positive — see
NATURAL_SIGN_FIELDS below. Forcing these positive breaks the template's
SUM() formulas, which rely on the natural sign to net correctly.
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
    33: ("loans_from_related_party", "Loans from a related party"),
    34: ("accrued_expenses_and_other_payable", "Accrued expenses and other payable"),
}

# Balance-sheet fields that must preserve their printed/natural sign — they
# can legitimately be negative — rather than being forced to a positive
# magnitude. Confirmed against a real case: a borrower's "Due from related
# parties" was printed as a negative (net) figure because the balance had
# flipped to a net amount owed TO related parties, netted into the same
# line rather than shown separately; forcing it positive (or moving it to
# the liability side) broke the SUM() identity. Likewise "Retained Earnings
# (Loss)" must stay negative for an accumulated deficit — do NOT flip it
# positive; Total Net Worth is a plain SUM() and needs the loss to
# subtract, not add.
NATURAL_SIGN_FIELDS = {
    "retained_earnings",
    "due_from_related_parties_current",
    "due_from_related_parties_noncurrent",
    "due_to_related_parties_current",
    "due_to_related_parties_noncurrent",
}

# row -> (field_name, label, formula_hint). formula_hint documents exactly
# how the template combines this field, for sign-convention purposes only.
INCOME_STATEMENT_ROWS = {
    41: ("net_revenue", "Net Revenue", None),
    42: ("third_party_revenue", "3rd Party Revenue", None),
    43: ("related_party_revenue", "Related Party Revenue", None),
    44: ("cost_of_sales", "Cost of Sales", "Gross Profit = Net Revenue - Cost of Sales - Depreciation(COGS). The template subtracts depreciation_in_cogs SEPARATELY from this field, so if the face 'Cost of revenue'/'Cost of sales' total already has a depreciation component baked into its own sum (check the Cost of Sales note — it commonly lists Opening inventories + Purchases + Freight + Depreciation + Direct labour - Closing inventories, or Material cost + Salaries + Commission + Depreciation of right-of-use assets + Depreciation on PP&E, as its components), you MUST EXCLUDE every depreciation/amortization component from cost_of_sales here (cost_of_sales = face total MINUS the embedded depreciation) so it is not counted twice. Worked example: face Cost of sales 115,284,898 with Note components Material cost 43,351,860 + Salaries 28,734,458 + Commission 26,709,981 + Dep. ROU 8,255,689 + Dep. PPE 8,232,910 = 115,284,898 -> cost_of_sales = 115,284,898 - 8,255,689 - 8,232,910 = 98,796,299; the excluded 16,488,599 goes to depreciation_in_cogs. If there is no separate depreciation component disclosed within the cost-of-sales note at all, report the face total as-is and leave depreciation_in_cogs null."),
    45: ("depreciation_in_cogs", "Depreciation (Part of COGS)", "Gross Profit = Net Revenue - Cost of Sales - Depreciation(COGS). This is the portion of total depreciation allocated to Cost of Sales, found within the Cost of Sales note — MANDATORY NOTE SEARCH: check for it even when the P&L face just shows one 'Cost of sales' number. When you extract a value here, cost_of_sales (above) must have that same amount EXCLUDED from it — see that field's instruction and worked example. Never populate both fields such that cost_of_sales still contains this amount too."),
    47: ("other_operating_income_expense", "Other Operating Income/Exp.", "Operating Profit = Gross Profit - Other Op Inc/Exp - Impairment loss - G&A (positive=net expense, negative=net income). This field is ONLY for routine, recurring operating other-income/expense — typically a single line like 'Other income' or 'Other gain/(loss) - net' (forex, remission of liability, minor gains/losses on disposal). It EXCLUDES three things that each have their own dedicated field: (1) Finance costs/interest expense -> interest_expenses; (2) Finance income, gain on bargain purchase, and other one-off NON-operating gains -> other_non_operating_income; (3) impairment loss on receivables -> impairment_loss_on_trade_receivable. Worked example: if the source shows one 'Other income' line of 750,659 with nothing else bundled in, other_operating_income_expense = -750,659 (negative because it is income). Do not net multiple unrelated items into this field just because they appear near each other on the page — check each item against its own dedicated field first."),
    48: ("impairment_loss_on_trade_receivable", "Impairment loss on trade receivable", "Operating Profit = Gross Profit - Other Op Inc/Exp - Impairment loss - G&A. Maps to 'Impairment loss on trade receivable(s)', 'Provision for expected credit losses', or similar ECL/impairment charges shown as their own P&L line. Positive = expense (the loss/provision amount). Leave null if not disclosed as a separate P&L line — do not estimate it from a balance-sheet allowance-for-doubtful-debts movement note unless that note explicitly states the current period's P&L charge."),
    49: ("ga_and_selling_expenses", "General Admin & Selling Exp.", "Operating Profit = Gross Profit - Other Op Inc/Exp - Impairment loss - G&A. This field is also the catch-all for ANY other operating expense category that has no dedicated field of its own (e.g. separately-disclosed Selling/Distribution/Marketing expenses, Direct Selling Charges) — sum them all in here alongside G&A when the template has no separate row for them. The template subtracts 'depreciation' (row 56) and 'depreciation_in_cogs' SEPARATELY from this field, so if the face G&A (or any of the summed expense categories) total already has depreciation AND/OR amortization components baked into its own sum (check the note — it commonly lists Salaries + Marketing + Amortisation on intangible assets + Depreciation on PP&E + Depreciation on right-of-use assets + ... as its components), you MUST EXCLUDE every one of those D&A components (not just ones literally labelled 'depreciation' — amortisation of intangibles counts too) from ga_and_selling_expenses here. Worked example: face G&A 41,086,479 with Note components including Amortisation on intangible assets 4,649,580 + Depreciation on PP&E 362,169 + Depreciation of ROU assets 30,681 (= 5,042,430 total D&A) among other non-D&A items -> ga_and_selling_expenses = 41,086,479 - 5,042,430 = 36,044,049; the excluded 5,042,430 goes to 'depreciation' (row 56), see that field's instruction. If no D&A component is disclosed within the note at all, report the face total as-is."),
    51: ("management_remuneration", "Management Remuneration", "= Operating Profit - Mgmt Remun - Interest Expenses. Only use a line explicitly labelled as management/director remuneration or fees on the face of the P&L. Do not infer this from a related-party key-management-compensation note unless the P&L face itself has a matching line — leave null otherwise, do not guess."),
    52: ("interest_expenses", "Interest Expenses", "= Operating Profit - Mgmt Remun - Interest Expenses. Maps to 'Finance costs' / 'Interest expense' / 'Bank interest' wherever it is disclosed — on the face of the P&L, or inside a combined 'Other income/(expenses)' note. If the finance-costs note breaks out an interest charge specifically on a RELATED-PARTY loan/balance (e.g. 'Finance charge of due to a related party'), EXCLUDE that component from interest_expenses and put it in interest_on_related_party_loans instead — do not double-count it here too. Worked example: Finance expenses note totals 4,336,517 = Interest on bank borrowings 2,328,772 + Interest on lease liabilities 1,640,495 + Finance charge of due to a related party 367,250 -> interest_expenses = 4,336,517 - 367,250 = 3,969,267; the excluded 367,250 goes to interest_on_related_party_loans. If there is no related-party component, the full finance-costs total goes here. ALWAYS extract it here even when the source only shows it netted inside a larger 'Other income/(expenses)' bracket; never leave this null while that same amount sits inside other_operating_income_expense instead."),
    54: ("interest_on_related_party_loans", "Interest on Related Party Loans", "= prior - RP interest - Tax - Depreciation. See interest_expenses' worked example — this is specifically the related-party-loan portion of finance costs when the note breaks it out separately."),
    55: ("tax_expenses", "Tax Expenses", "= prior - RP interest - Tax - Depreciation"),
    56: ("depreciation", "Depreciation", "= prior - RP interest - Tax - Depreciation. MANDATORY NOTE SEARCH: depreciation (and amortisation of intangibles) is very often NOT its own line on the face of the P&L — it is bundled invisibly inside 'General, administrative and selling expenses' (row 49) instead. You MUST check the G&A note (or a PP&E/intangibles depreciation-allocation note) for the depreciation AND amortisation charged for the year even when the P&L face doesn't show it separately, and put the TOTAL (depreciation + amortisation combined — there is no separate amortisation field) here — do not leave this null just because the P&L face has no explicit 'Depreciation' line. When you extract a value here, ga_and_selling_expenses (row 49) must have that same amount EXCLUDED from it — see that field's instruction and worked example; never populate both fields such that ga_and_selling_expenses still contains this amount too. EBITDA adds this back AND depreciation_in_cogs separately, so this field must hold ONLY the non-COGS (General/Admin/Selling-embedded) portion, never the total — adding depreciation_in_cogs + this field should reproduce the total D&A charge for the year. If you can only find ONE combined total depreciation figure with no allocation note, report that whole figure here as depreciation, leave depreciation_in_cogs null, and add an UNCLEAR flag noting the split wasn't disclosed — do not guess a split."),
    58: ("other_non_operating_income", "Other non-operating income", "Net Profit(after) = prior + Other non-op income - Interest(SH loan) + Revaluations (positive=gain). This is the home for ONE-OFF, non-operating gains that are NOT part of routine other_operating_income_expense: Finance income (interest earned on deposits), Gain on bargain purchase, gain on disposal of a subsidiary/business, and similar non-recurring items. Sum them together if the source shows more than one. Worked example: Finance income 89,428 + Gain on bargain purchase 25,967,444 = other_non_operating_income of 26,056,872 (positive, since both are gains and this field is ADDED, not subtracted, in the template)."),
    59: ("interest_on_shareholders_loan", "Interest on shareholder's loan", "subtracted (positive=expense)"),
    60: ("revaluations_and_fair_value_changes", "Revaluations and Changes in Fair value", "added (positive=gain, negative=loss)"),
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

# Fixed currency conversion rates to AED (AED per 1 unit of the foreign
# currency). Only currencies with a reliable, effectively-fixed rate are
# listed — AED has been pegged to USD at 3.6725 since 1997. Anything else
# is left unconverted and flagged for manual input rather than guessing a
# fluctuating market rate.
FIXED_AED_CONVERSION_RATES = {
    "AED": 1.0,
    "USD": 3.6725,
}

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
