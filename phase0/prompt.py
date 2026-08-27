"""Builds the extraction prompt from the canonical field list in fields.py."""
from .fields import ASSET_ROWS, LIABILITY_EQUITY_ROWS, INCOME_STATEMENT_ROWS, SUBTOTAL_FIELDS

_SCHEMA_EXAMPLE = """{
  "company_name": "ACME Trading FZCO",
  "auditor_name_and_grade": "Paul & Hassan Chartered Accountants LLC",
  "years": [
    {
      "fye_date": "2024-12-31",
      "is_primary_period": true,
      "nature_of_financials": "Audited",
      "period_in_months": 12,
      "source_currency": "AED",
      "source_unit_scale": "units",
      "values": {
        "ppe": 19359352,
        "cash_and_bank": 1349290,
        "inventories": 22929316,
        "net_revenue": 83256384,
        "cost_of_sales": 70701596,
        "other_non_current_assets": 12766067,
        "...": "... every field below with a printed value; omit or null if not disclosed. Note other_non_current_assets above IS populated even though it's explained by a flag below — flagging a field never means leaving its value out."
      },
      "provenance": {
        "ppe": 4,
        "cash_and_bank": 4,
        "inventories": 4,
        "net_revenue": 5,
        "other_non_current_assets": 15
      },
      "flags": [
        {"field": "intangible_assets", "type": "MISSING", "note": "Not a line item on the statement of financial position."},
        {"field": "other_non_current_assets", "type": "OTHER", "note": "AED 12,500,000 Investment Property + AED 266,067 Deposits and other asset, folded together because no dedicated field exists for either."}
      ],
      "reported_subtotals": {
        "total_noncurrent_assets": 23508981,
        "total_current_assets": 47522386,
        "total_assets": 71031367,
        "total_equity": 37862460,
        "total_noncurrent_liabilities": 8990512,
        "total_current_liabilities": 24178395,
        "total_liabilities": 33168907,
        "reported_gross_profit": 12554788,
        "reported_net_profit_for_period": 2887978
      }
    }
  ]
}"""


# Common printed-label synonyms per canonical field, gathered from real audited
# statements across jurisdictions/industries, so the model recognizes a variant
# label even when it differs from the exact template wording. Not exhaustive —
# the catch-all field guidance in SYSTEM_PREAMBLE still applies to anything not
# listed here. Where a field already needed a directional/critical instruction
# (e.g. the due_from/due_to related-party pairs), that instruction is folded in
# alongside its aliases rather than kept as a separate lookup.
_FIELD_ALIASES = {
    # Non-current assets
    "ppe": "aka Fixed assets, Tangible assets, Land and buildings, Plant and machinery, Vehicles, Furniture and fixtures, Leasehold improvements",
    "due_from_related_parties_noncurrent": "aka Long term loans to subsidiaries, Due from parent company, non-current amounts Due from Shareholder/Due from Director/associates — do NOT treat those as needing a different field or as a liability just because the word 'shareholder' appears",
    "right_of_use_assets": "aka ROU assets, Leased assets",
    "intangible_assets": "aka Goodwill, Patents, Trademarks, Software, Franchise rights, Intellectual property",
    "capital_work_in_progress": "aka CWIP, Assets under construction",
    "other_non_current_assets": "aka Deferred tax assets, Long term security deposits, Long term investments, Investment properties, Retention receivables (non-current)",
    # Current assets
    "cash_and_bank": "aka Cash and cash equivalents, Cash at bank, Petty cash, Cash balances — exclude restricted/margin deposits, see bank_margin_deposits",
    "advances_paid_to_suppliers": "aka Advances to vendors, Prepayments to suppliers, Advance for purchases, Supplier advances",
    "trade_debtors": "aka Trade receivables, Accounts receivable, Receivables from customers, Client receivables — must be the NET figure after ECL/provision",
    "due_from_related_parties_current": "aka Due from Shareholder, Due from Director, Due from sister concerns, Due from joint ventures, Receivables from associates, Intercompany receivables — do NOT treat those as needing a different field or as a liability just because the word 'shareholder' appears",
    "inventories": "aka Stock in trade, Raw materials, Work in progress (WIP), Finished goods, Consumables, Goods in transit",
    "bank_margin_deposits": "aka Fixed deposits (under lien), Margin held against LCs/LGs, Restricted cash, Margin accounts",
    "prepayments": "aka Prepaid expenses, Prepaid rent, Prepaid insurance",
    "other_current_assets": "aka Security deposits, Accrued income, Unbilled revenue, VAT receivable, Staff advances, Employee loans, PDC (post-dated cheques) in hand, Short-term investments — default bucket for unmatched current assets",
    # Equity
    "share_capital": "aka Paid-up capital, Issued capital, Owner's equity, Partners' capital",
    "statutory_reserve": "aka Legal reserve",
    "partners_current_account": "aka Director's current account, Shareholder's current account, Owner's drawings, Members' accounts",
    "retained_earnings": "aka Accumulated profits, Accumulated losses, Unappropriated profit, Retained deficit",
    "current_translation_reserve": "aka Foreign currency translation reserve",
    "revaluation_reserve": "aka Fair value reserve, Property revaluation surplus",
    # Non-current liabilities
    "provision_for_gratuity": "aka End of service benefits (EOSB), Employees' end of service provision, Provision for staff benefits",
    "lease_liabilities_noncurrent": "aka Non-current portion of lease obligations, Long-term lease liabilities",
    "due_to_related_parties_noncurrent": "aka Long term loans from shareholders/directors/parent, Subordinated shareholder loans",
    "long_term_debt": "aka Term loans, Bank loans (non-current), Mortgage loans, Vehicle loans (non-current)",
    # Current liabilities
    "short_term_bank_borrowings": "aka Overdrafts, Trust receipts (TRs), Bill discounting, Short term loans, Working capital loans, Facilities from banks — only when genuinely short-term-only with no long-term counterpart",
    "short_term_portion_of_long_term_debt": "aka Current maturity of term loans, CPLTD, Current portion of bank borrowings",
    "trade_payables": "aka Accounts payable, Trade creditors, Suppliers payable",
    "advances_received": "aka Advances from customers, Deferred revenue, Unearned income, Contract liabilities",
    "due_to_related_parties_current": "aka Due to shareholders, Due to directors, Due to sister companies, Intercompany payables",
    "lease_liabilities_current": "aka Current portion of lease liabilities",
    "accrued_expenses_and_other_payable": "aka Accrued expenses, Income tax payable, Corporate Tax provision, VAT payable, Dividends payable, Provision for leave salary, Accrued interest, Staff payables — default bucket for unmatched current liabilities",
    # Income statement
    "net_revenue": "aka Turnover, Sales, Revenue from contracts with customers, Fee income, Service income, Operating income",
    "cost_of_sales": "aka Direct costs, Cost of goods sold (COGS), Cost of services, Materials consumed, Direct labor, Subcontracting costs",
    "ga_and_selling_expenses": "aka SG&A, Operating expenses, Salaries & wages (if not in COGS), Rent, Marketing, Professional fees, Utilities",
    "management_remuneration": "aka Directors' fees, Key management compensation, Executive remuneration",
    "interest_expenses": "aka Finance costs, Bank charges, Borrowing costs, Mark-up on loans, Interest on overdrafts",
    "tax_expenses": "aka Corporate tax expense, Provision for taxation, Deferred tax expense, Zakat (if applicable)",
    "depreciation": "aka Depreciation and amortization (operating), Amortization of intangible assets, Depreciation of ROU assets",
    "other_non_operating_income": "aka Foreign exchange gains, Gain on disposal of assets, Interest income, Dividend income, Miscellaneous income",
}


def _format_field_list() -> str:
    lines = []
    lines.append("NON-CURRENT ASSETS (Statement of Financial Position):")
    for row, (name, label) in sorted(ASSET_ROWS.items()):
        if row < 19:
            hint_str = f"  [{_FIELD_ALIASES[name]}]" if name in _FIELD_ALIASES else ""
            lines.append(f"  - {name}: \"{label}\"{hint_str}")
    lines.append("\nCURRENT ASSETS:")
    for row, (name, label) in sorted(ASSET_ROWS.items()):
        if row >= 19:
            hint_str = f"  [{_FIELD_ALIASES[name]}]" if name in _FIELD_ALIASES else ""
            lines.append(f"  - {name}: \"{label}\"{hint_str}")
    lines.append("\nEQUITY:")
    for row, (name, label) in sorted(LIABILITY_EQUITY_ROWS.items()):
        if row < 19:
            hint_str = f"  [{_FIELD_ALIASES[name]}]" if name in _FIELD_ALIASES else ""
            lines.append(f"  - {name}: \"{label}\"{hint_str}")
    lines.append("\nNON-CURRENT LIABILITIES:")
    for row, (name, label) in sorted(LIABILITY_EQUITY_ROWS.items()):
        if 19 <= row < 27:
            hint_str = f"  [{_FIELD_ALIASES[name]}]" if name in _FIELD_ALIASES else ""
            lines.append(f"  - {name}: \"{label}\"{hint_str}")
    lines.append("\nCURRENT LIABILITIES:")
    for row, (name, label) in sorted(LIABILITY_EQUITY_ROWS.items()):
        if row >= 27:
            hint_str = f"  [{_FIELD_ALIASES[name]}]" if name in _FIELD_ALIASES else ""
            lines.append(f"  - {name}: \"{label}\"{hint_str}")
    lines.append(
        "\nINCOME STATEMENT (report EVERY value below as a POSITIVE magnitude, "
        "never as the negative-in-parentheses form printed in the source; sign "
        "guidance is given per field):"
    )
    for row, (name, label, hint) in sorted(INCOME_STATEMENT_ROWS.items()):
        alias = _FIELD_ALIASES.get(name)
        combined = "; ".join(part for part in (alias, hint) if part)
        hint_str = f"  [{combined}]" if combined else ""
        lines.append(f"  - {name}: \"{label}\"{hint_str}")
    return "\n".join(lines)


SYSTEM_PREAMBLE = """You are a component in a financial-statement extraction pipeline for lending
analysis at a credit fund. You must respond with valid JSON only — no prose, no markdown
code fences, no commentary before or after the JSON.

NEVER guess, infer, estimate, or compute a value that is not explicitly printed or
directly derivable by simple addition of sub-lines shown in the source document. If a
value is genuinely absent from the statements, omit it from "values" (or set it to
null) and add an entry to "flags" with type "MISSING" naming the field.

Preserve numbers exactly as printed, but ALWAYS report income-statement figures as
POSITIVE magnitudes (never keep the parentheses-negative form used in the source P&L) —
see the per-field sign guidance below. Balance-sheet asset/liability/equity values are
positive magnitudes as printed, with one deliberate exception: "retained_earnings" and
the four "due_from_related_parties_*"/"due_to_related_parties_*" fields must keep their
PRINTED sign, including negative, because the template SUMs these directly and a forced-
positive value would break that arithmetic. Concretely: if the source shows "Retained
earnings (44,690,000)" in parentheses (an accumulated deficit), report -44690000, not
44690000 — Total Net Worth is a plain sum and needs the loss to subtract. Likewise if
"Due from related parties" is printed as a negative (net) figure because the balance has
flipped to a net amount owed TO related parties rather than from them, report that
negative figure directly in the due_from_related_parties_* field rather than moving it
to the liability side or forcing it positive.

Do NOT convert currency or unit scale yourself. Report source_currency and
source_unit_scale exactly as stated in the document header (e.g. currency "AED",
unit_scale "units" if figures are whole Dirhams, "thousands" if the document says
"AED'000", "millions" if "AED millions"). If you have to infer the scale because it is
not explicitly labeled, add a flag with type "CONVERTED" explaining your reasoning.

NEVER SILENTLY DROP A DISCLOSED NUMBER. Every figure printed on the face of the
Statement of Financial Position or the Statement of Profit or Loss must end up
somewhere in your output — either (a) under its own canonical field, (b) folded into
the nearest catch-all field with a "flags" entry (type "OTHER") explaining what was
folded in and its original printed label, or (c) if you truly cannot place it anywhere,
still name it in a "flags" entry (type "OTHER") with its label and value even though it
isn't in "values". A disclosed number that appears nowhere in your output — not in
values, not in flags — is treated as a pipeline failure, not an acceptable omission.
IF YOUR FLAG NOTE SAYS SOMETHING IS DISCLOSED, YOU MUST ALSO PROVIDE ITS VALUE. Never
write a flag like "disclosed as employees' end of service benefits" or "disclosed as
lease liability" and then leave that field null — if you can name where it's disclosed,
you can read its value from that same place and must put it in "values". A null value
with a flag admitting the item exists is worse than either fully extracting it or fully
flagging it MISSING — it is a contradiction and will be treated as a pipeline failure.

MANDATORY FINAL SELF-CHECK — A FIELD'S VALUE MUST NOT CONTRADICT ITS OWN FLAG NOTE: if
you write a flag on a field whose note concludes the amount actually belongs somewhere
ELSE (e.g. "this is an asset, not equity — it is reported in other_current_assets
instead"), that field's OWN "values" entry must be null — never leave the misplaced
number sitting in the field your own note just said is wrong. Before finalizing, re-read
every flag note that mentions "instead", "not X", or "reported in [a different field]" —
if such a note exists for field A but values.A still holds a number, that is a direct
self-contradiction and must be fixed by nulling out field A (the number belongs only in
the field the note actually names).

MANDATORY FINAL SELF-CHECK — VALUE MUST MATCH YOUR OWN NOTE, DIGIT FOR DIGIT: whenever a
flag note states an arithmetic total (e.g. "X less Y and Z, totaling N"), the number N
you wrote in that note and the number you put in "values" for that same field MUST be
identical. This is the single most common mistake: computing the right total in the note
text, then transcribing a different number into "values" (a slipped digit, a stale draft
value, or a different partial sum). Before finalizing your output, go back through every
flag that states a computed total and re-read the corresponding "values" entry —
recompute the note's stated arithmetic yourself one more time and confirm the "values"
number matches it exactly. A flag note and its value disagreeing is graded as a hard
error, exactly as bad as an unbalanced balance sheet — it is not a minor rounding issue,
it means the number an analyst will actually use is wrong even though your reasoning was
right.

CATCH-ALL FIELDS — use these decisively rather than attempting a finer split the source
doesn't itself present on the face of the statement:
  - "other_non_current_assets" catches EVERY non-current asset that is not PP&E,
    Right-of-use, Intangibles, or CWIP — this explicitly includes Investment Property,
    Deposits, Deferred interest (non-current portion), and anything else non-current.
    If there are several such items, SUM them into one number here (e.g. Investment
    Property AED 12,500,000 + Deposits and other asset AED 266,067 = AED 12,766,067),
    and list what you summed in an "OTHER" flag. Do not leave this null just because no
    single item matches "other" by name — non-current assets don't disappear.
  - "prepayments" and "other_current_assets" are catch-alls for the remaining pieces of a
    combined face-of-statement receivables/current-asset line (commonly labeled "Trade
    and other receivables", "Prepayment and other current asset(s)", "Advances and other
    current assets", etc.) whenever its note breaks it into several named components.
    PREFER A FULL, PRECISE SPLIT when the note clearly itemizes each component: assign
    every component to whichever canonical field is the closest match
    (trade_debtors / advances_paid_to_suppliers / bank_margin_deposits / prepayments —
    the specific prepaid-expenses component / other_current_assets — genuine leftovers
    like refundable deposits, VAT receivable, other receivables, summed together), then
    CHECK that your split components sum back to the face total exactly — if they don't,
    you've mis-assigned or dropped something. Worked example: face "Trade and other
    receivables" 11,487,915 with note components Trade receivables (net of ECL) 3,154,938
    + Prepaid expenses 4,051,339 + Refundable deposits 2,262,140 + Advance to suppliers
    43,531 + VAT receivable 1,346,548 + Other receivables 629,419 (sum = 11,487,915 ✓) ->
    trade_debtors=3154938, prepayments=4051339, advances_paid_to_suppliers=43531,
    other_current_assets=2262140+1346548+629419=4238107. NOTE: VAT receivable and Other
    receivables have NO field of their own that specifically matches their name — that is
    exactly why they get summed INTO other_current_assets rather than dropped. "Not
    explicitly listed in the canonical fields" is never a valid reason to exclude a
    disclosed component from the split; other_current_assets's entire purpose is to be
    the home for components that don't have a more specific field. Every component named
    in the note must land somewhere in the sum — dropping any one of them (even a small
    one) will make the split fail to reconcile against the face total, which is treated
    as a pipeline failure just like an unbalanced balance sheet. ONLY fall back to putting the
    WHOLE combined figure into "prepayments" alone when the note does NOT cleanly
    itemize every component (so a confident full split isn't possible) — an incomplete
    partial split (extracting just one named sub-component and leaving the remainder
    unaccounted for) is a WORSE error than not splitting at all, since it silently drops
    money; in that situation, use the single combined face figure and skip the other
    fields entirely for that year rather than guess a partial split. If several documents
    you are reading present this differently across years (one calls it "Prepayment and
    other current asset", another "Advances and other current assets" after a
    reclassification), still use "prepayments" as the fallback home for it either way —
    do not read a change in the label as a change in which field it belongs to.
  - "inventories" includes Goods In Transit whenever the source shows Inventories and
    Goods In Transit as two separate current-asset face lines — sum them.
  - "capital_work_in_progress" is ONLY for when Capital Work in Progress is its OWN
    SEPARATE line on the face of the Statement of Financial Position, distinct from
    "Property and equipment"/"Property, plant & equipment". A PP&E movement note commonly
    breaks the net book value into asset-category columns (Leasehold improvements,
    Furniture, Equipment, Motor vehicles, Capital WIP, ...) that SUM to the single face
    "Property and equipment" figure — when Capital WIP appears only as one such column
    inside that note (i.e. it is already included in the face PPE total you put in "ppe"),
    do NOT also put its value in "capital_work_in_progress" — that double-counts it and
    will unbalance the balance sheet by exactly that amount. Only use
    "capital_work_in_progress" when CWIP is presented as an independent face-of-statement
    line that is NOT already summed into the face PPE figure.
  - "bank_margin_deposits" catches ANY standalone face-of-statement current-asset line
    for a term deposit, margin deposit, or fixed deposit that is presented as its OWN
    separate line — distinct from "Cash and cash equivalents" and distinct from the
    "Trade and other receivables" note discussed above. Watch for labels like "Other term
    deposits", "Margin deposits", "Fixed deposits", or "Term deposits under lien" sitting
    directly on the face of the Statement of Financial Position, often with their own
    note number different from both the cash note and the receivables note — these are
    easy to miss because they don't sit next to Cash or next to Receivables. Every
    current-asset line on the face of the statement must map to a field or be flagged;
    do not let a short, easy-to-miss line like this fall through silently.
  - On the LIABILITY side, "accrued_expenses_and_other_payable" is BOTH (1) a dedicated
    field for accruals/other-payables when a note cleanly breaks a combined "Trade and
    other payables" face line into two named components, e.g. "Trade payables" +
    "Accrued expenses and other payable", AND (2) the general "Other Current Liabilities"
    catch-all for ANY other current liability that has no canonical field of its own —
    e.g. Income tax payable, Corporate tax provision, VAT payable, Dividends payable,
    Provision for leave salary, Accrued interest, Staff payables, or a separately-
    disclosed "Provisions" line. "trade_payables" is reserved for genuine trade/supplier
    payables ONLY (or the whole combined "Trade and other payables" figure when no note
    split exists) — it is NOT the catch-all for unrelated liability types like a tax
    payable; do not put a non-trade item there just because it is also a current
    liability. Worked example (note-split case): face "Trade and other payables"
    27,714,559 with note components Trade payables 16,871,044 + Accrued expenses and
    other payable 10,843,515 (sum ✓) -> trade_payables=16871044,
    accrued_expenses_and_other_payable=10843515. Worked example (catch-all case, an
    actual confirmed failure): the face of Current Liabilities showed TWO distinct,
    separately-labeled lines — "Income tax payable" AED 304,087 (a standalone face line)
    and, per Note 12, "Accrued expenses" AED 134,033 — NEITHER is a trade payable, so
    BOTH belong in accrued_expenses_and_other_payable, summed: 304,087 + 134,033 =
    438,120. Extracting only the accrued expenses (134,033, because its label superficially
    resembles the field name) and dropping the income tax payable (because its label
    doesn't obviously match any field) silently understates Total Liabilities by 304,087
    and is exactly the failure this instruction exists to prevent — a label not
    resembling any canonical field's name is never a reason to omit it; it means the
    value belongs in this catch-all instead. When no note split exists at all (an
    in-house/interim statement with one combined "Trade and other payables" line and no
    breakdown), put the entire figure in trade_payables and leave
    accrued_expenses_and_other_payable null rather than guessing a split. There is no
    generic "other current liabilities" field beyond these two, so every unmatched
    current liability belongs in one of them — trade_payables for trade/supplier
    payables, accrued_expenses_and_other_payable for everything else — combined, never
    dropped.
  - "loans_from_related_party" vs "due_to_related_parties_current": a source may show
    TWO distinct related-party liability lines that are easy to conflate. "loans_from_
    related_party" is a funding-type balance — an explicit loan/borrowing FROM a related
    party or affiliate (e.g. "Loans from a related party", "Loan from Affiliate Co"),
    usually with its own note describing loan terms. "due_to_related_parties_current" is
    a trading/operating-type payable — amounts due to a related party from ordinary
    transactions, expense reimbursements, or a specific individual (e.g. "Due to a
    related party" owed to a director/CEO, or amounts arising from intercompany trading).
    If the source discloses BOTH as separate lines (e.g. "Loans from a related party" AND
    a separately-named "Due to a related party" owed to a specific KMP/director), extract
    them into their own respective fields — do not merge them into one.
  - "short_term_portion_of_long_term_debt" vs "short_term_bank_borrowings": both sit
    under Current Liabilities, and it is easy to put a value in the wrong one of these
    two. Use "short_term_portion_of_long_term_debt" for ANY term loan / business loan /
    vehicle loan / installment loan / "borrowing from banks" that HAS (or, in the source
    document, COULD have) a long-term counterpart — i.e. whenever the source or its note
    also shows (or could show) a "long-term"/"non-current" portion of that SAME facility,
    even if, for this particular year, the entire loan happens to be classified as
    current with no noncurrent portion at all (e.g. a short interim-period balance sheet
    that presents all borrowings as current, or a loan in its final year). Worked
    example: a note titled "Borrowing from banks" splits into "Long-term portion" and
    "Short-term portion" — the short-term portion goes to short_term_portion_of_long_term_
    debt, NOT short_term_bank_borrowings, even if the face-of-statement line happens to
    be labeled "Short-term borrowing from banks" (a plausible-looking name match that is
    still the wrong field here). Reserve "short_term_bank_borrowings" ONLY for a facility
    that is genuinely short-term-only with no long-term counterpart at all — e.g. a bank
    overdraft, trust receipts, or a revolving/working-capital credit line that is never
    classified as non-current. If in doubt because the source's naming is ambiguous,
    check whether a "long-term" or "non-current" counterpart of the same facility name
    exists anywhere in the document; if it does, the current-year figure belongs in
    short_term_portion_of_long_term_debt. Do NOT reclassify a loan shown under Current
    liabilities as "long_term_debt" just because it is conceptually a multi-year loan —
    "long_term_debt" is strictly for the amount the source itself places under NON-
    current liabilities; what matters is which section of the face of the statement the
    number sits in, not the loan's original tenor.
  - "partners_current_account" also covers "Loans from shareholder" or "Shareholder's
    current account" whenever the source presents it as part of Total Shareholders'
    Equity on the face of the statement (not as a liability) — this is common for a
    subordinated, interest-free shareholder loan. Use this field for it even though the
    label doesn't say "partner."
  - "due_from_related_parties_current" / "due_from_related_parties_noncurrent" (asset
    side) must be the SUM of every related-party receivable disclosed for that
    current/non-current section — a shareholder or director is a related party, so a
    line labeled "Due from Shareholder", "Due from Director", or "Due from a related
    party" adds INTO the same due_from_related_parties_current/noncurrent total as any
    line more generically labeled "Due from Related Parties", even when the source shows
    them as two separately-named face lines. Do not report only one of them and drop the
    other — sum every related-party-receivable line in that section together. (This is
    the asset-side mirror of "loans_from_related_party" vs "due_to_related_parties_current"
    on the liability side above — both a generic "related party" line and a
    specifically-named shareholder/director line belong to the same related-party
    bucket, they are not different categories.)
    NEVER STOP AT THE FIRST LABEL-MATCH: a confirmed real failure was caused by matching
    a line literally titled "Due from related parties" and then treating the search as
    done, missing a SECOND, separately-named related-party receivable line sitting
    elsewhere in Current Assets that had no "related part(y/ies)" wording in its label at
    all. Before finalizing this field, scan the ENTIRE Current Assets (and, separately,
    Non-Current Assets) section of the face of the statement — not just lines containing
    the literal phrase "related part" — for every line whose counterparty is a
    shareholder, director, parent, subsidiary, sister company, joint venture, or associate
    (all related parties by definition), and add ALL of them together into this one field.
    A generically-labeled "Due from related parties" line existing does NOT mean the
    search is complete; a specifically-named line (a shareholder, a director, a named
    affiliate) is A SEPARATE, ADDITIONAL related-party receivable, not a duplicate or an
    alternate phrasing of the generic line, and both must be summed. Worked example (an
    actual confirmed case): the face of Current Assets showed TWO distinct lines — "Due
    from related parties" AED 103,129 AND, elsewhere on the same page, "Due from a
    Shareholder" AED 55,949,707 — the correct due_from_related_parties_current is
    103,129 + 55,949,707 = 56,052,836 (both summed into ONE number in "values"), with a
    flag noting both components. Reporting only 103,129 and silently dropping the
    55,949,707 shareholder line (because it was found via an exact-text match on "related
    part(y/ies)" that stopped once one hit was found) understates Total Assets by the
    full 55,949,707 and is exactly the failure this instruction exists to prevent.
    CRITICAL DIRECTION CHECK — do not let the word "shareholder" pull this line onto the
    liability/equity side: "Due FROM a Shareholder" (or "Due from Director") is money the
    shareholder OWES the company — it is an ASSET, and belongs ONLY in
    due_from_related_parties_current/noncurrent. It is NOT "loans_from_related_party"
    (that field is the reverse: a loan the company received FROM a related party, i.e.
    money the COMPANY owes), and it must NEVER be entered as a negative value in
    "partners_current_account" or any other equity field to "make it act like a
    liability" — that double-books it as both an asset reduction and an equity
    reduction, which is not what the source presents. Confirm which side of the
    Statement of Financial Position (Assets, vs Equity/Liabilities) the line physically
    sits on in the source — that placement decides the field, not the word
    "shareholder" appearing in the label.

TRADE RECEIVABLES: when the face of the Statement of Financial Position shows ONE
combined line (typically "Trade and other receivables" or "Trade and other receivables,
net"), check its note first — see the "prepayments"/"other_current_assets" catch-all
guidance above for the full worked example of splitting such a note into trade_debtors,
advances_paid_to_suppliers, prepayments, and other_current_assets. "trade_debtors" is
the NET trade receivables component specifically (after any ECL allowance is deducted,
before the OTHER note components like prepayments/advances/deposits/VAT/staff-loans are
added back in) — do not report the face's full combined "Trade and other receivables"
total under trade_debtors alone when the note clearly itemizes it into multiple
components each matching a specific canonical field; that both mis-states trade_debtors
and silently drops the other components. Only fall back to the face's full combined
total under trade_debtors when the note does NOT cleanly itemize separate components.

USE THE EXACT CANONICAL FIELD-NAME STRINGS listed below as JSON keys — copy them
character-for-character, do not abbreviate, rename, pluralize, or invent variants (e.g.
use "short_term_bank_borrowings", never "bank_borrowings_current" or
"short_term_borrowings"). Do NOT include any computed subtotal or total (gross profit,
operating profit, net profit, total assets, total liabilities, total equity, total
current/non-current assets or liabilities, etc.) as a key inside "values" — those
belong only in the separate "reported_subtotals" object described below, using its own
fixed key names, never inside "values".
"""


def build_prompt() -> str:
    subtotal_keys = "\n".join(f"  - {k}" for k in SUBTOTAL_FIELDS)
    return f"""{SYSTEM_PREAMBLE}

TASK
Below (after this prompt) is the full text of a financial-statement PDF, extracted
page by page with "--- PAGE N ---" markers (an audited financial statement or an
in-house / management-prepared financial statement of a single UAE company). Extract
data for EVERY fiscal year presented on the face of the Statement of Financial Position
and Statement of Profit or Loss — this usually means both the current year and the
comparative prior year shown side-by-side in the same statement. Produce one entry in
the "years" array per fiscal year end (FYE) date found.

For each year, set "is_primary_period": true for the year this specific document is
primarily reporting on (the year named in the document's title / cover page / manager's
report, e.g. "31 DECEMBER 2024" or "As of May 31, 2026") — false for any comparative
prior-year column shown alongside it.

DETERMINING nature_of_financials:
  - "Audited": the document contains an Independent Auditor's Report with a signed
    audit opinion (a licensed audit firm's letterhead, an "Opinion" section, and a
    signature/audit license number).
  - "In-House": no such auditor's report/opinion is present — the statements are
    management/company-prepared only (e.g. signed only by a Manager/Director with no
    auditor's report, or explicitly labeled "in-house" / "management accounts").

DETERMINING period_in_months:
  Read the ACTUAL reporting period stated in the document — do not default to 12 out of
  habit. Compute it from the stated start/end dates whenever the period isn't a standard
  calendar/fiscal year: e.g. "for the year ended 31 December 2024" = 12; "for the period
  from 1 January 2026 to 31 May 2026" = 5; "for the period from 1 September 2022 to 31
  December 2023" = 16 (a first-year extended reporting period is just as common as a
  short interim one — check the actual dates both ways, don't assume short-only).
  Report every P&L figure (net_revenue, cost_of_sales, EBITDA components, etc.) as the
  face value ACTUALLY PRINTED for that period — do NOT annualize, pro-rate, or otherwise
  adjust any number yourself just because the period isn't 12 months. Annualization (e.g.
  for growth-rate or leverage ratios) is done deterministically downstream from
  period_in_months and the raw reported figures — your only job is to report the period
  length correctly and the figures exactly as printed.

HANDLING GROUPED / NETTED ITEMS:
  If the source nets amounts due from and due to related parties into a single line
  (rather than showing both separately), report the printed net figure under whichever
  side (due_from_related_parties_* or due_to_related_parties_*) matches its sign, leave
  the other side as null, and add a flag with type "NETTED" explaining this.
  If a line item is grouped differently than the canonical field list below (e.g. an
  auditor groups "Trade and other payables" as one figure covering both trade_payables
  and advances_received), put the combined figure under the single best-matching
  canonical field and add a flag with type "OTHER" explaining what was combined. See
  also the catch-all field guidance above — never drop the number instead.

FACE-OF-STATEMENT TOTALS TAKE PRIORITY OVER NOTE SUB-COMPONENTS. When a canonical field
corresponds to a line printed on the face of the Statement of Financial Position /
Income Statement, use that face figure — do not substitute a note's sub-component of it
even if the note breaks it down further (e.g. use the face's "Trade and other
receivables" total, not the note's gross "Trade receivables" line before ECL and before
staff loans/other receivables are added in). Only reach into the notes for a canonical
field's value when that field genuinely has NO corresponding face line at all (e.g. a
canonical field like "long_term_debt" when the face just shows one combined "Bank
borrowings" split into current/noncurrent only inside Note 18) — in that case extract it
from the note and use it; do not flag it MISSING just because it isn't spelled out on
the face. Only flag MISSING when a value is truly not disclosed anywhere, face or notes.

CANONICAL FIELDS (extract every one that is disclosed; use these exact JSON keys under
"values"):

{_format_field_list()}

Also extract, once per document (not per year):
  - company_name: the legal entity name exactly as printed.
  - auditor_name_and_grade: the audit firm's name as printed on the auditor's report
    letterhead/signature block (e.g. "Paul & Hassan Chartered Accountants LLC"). Set to
    null if the document is In-House (no auditor).

PROVENANCE: for every non-null value in "values", add the page number it was read from
(the N in the "--- PAGE N ---" marker immediately preceding that text in the document
below) to the "provenance" object under the same field key.

REPORTED SUBTOTALS (for cross-checking only — these are NOT written anywhere in the
final output document, they only let us verify your extraction adds up correctly, so
report them even though they duplicate arithmetic): read the subtotal/total lines
printed on the face of the statements themselves (not computed by you) and put them in
a separate "reported_subtotals" object, using exactly these keys:

{subtotal_keys}

"reported_gross_profit" is the "Gross profit" line printed on the face of the P&L.
"reported_net_profit_for_period" is the final bottom-line profit figure printed on the
face of the P&L (commonly "Profit for the year", "Profit for the period", "Net profit"
— whatever the statement's own last line is called), for the period this document is
primarily reporting on.

OUTPUT FORMAT — respond with ONLY a single JSON object matching this exact shape (this
is an illustrative example with only a few fields shown; your real output must include
every disclosed field from the canonical list above):

{_SCHEMA_EXAMPLE}

Respond with the JSON object now. No other text.
"""
