from schemas.models import LineItem, LineItemValue
from pipeline.stage5_formulas import DEFAULT_FORMULA_PACK, apply_formulas


def _line_item(key: str, fy_values: dict[str, tuple[float, float]]) -> LineItem:
    li = LineItem(canonical_key=key, label_as_printed=key)
    for fy, (value, confidence) in fy_values.items():
        li.values[fy] = LineItemValue(value=value, confidence=confidence)
    return li


def test_current_ratio_computes_when_inputs_present():
    line_items = [
        _line_item("current_assets", {"FY2024": (148250, 0.95)}),
        _line_item("current_liabilities", {"FY2024": (96400, 0.95)}),
    ]
    results = apply_formulas(line_items, ["FY2024"], formulas=DEFAULT_FORMULA_PACK)

    current_ratio = next(r for r in results if r["key"] == "current_ratio")
    assert round(current_ratio["values"]["FY2024"]["value"], 2) == 1.54


def test_missing_input_propagates_missing_flag_not_zero():
    line_items = [
        _line_item("current_assets", {"FY2024": (148250, 0.95)}),
        # current_liabilities absent entirely
    ]
    results = apply_formulas(line_items, ["FY2024"], formulas=DEFAULT_FORMULA_PACK)

    current_ratio = next(r for r in results if r["key"] == "current_ratio")
    outcome = current_ratio["values"]["FY2024"]
    assert outcome["value"] is None
    assert outcome["flag"] == "MISSING"


def test_low_confidence_input_is_treated_as_missing():
    line_items = [
        _line_item("current_assets", {"FY2024": (148250, 0.40)}),
        _line_item("current_liabilities", {"FY2024": (96400, 0.95)}),
    ]
    results = apply_formulas(line_items, ["FY2024"], formulas=DEFAULT_FORMULA_PACK)

    current_ratio = next(r for r in results if r["key"] == "current_ratio")
    assert current_ratio["values"]["FY2024"]["flag"] == "MISSING"


def test_division_by_zero_is_undefined():
    line_items = [
        _line_item("current_assets", {"FY2024": (148250, 0.95)}),
        _line_item("current_liabilities", {"FY2024": (0, 0.95)}),
    ]
    results = apply_formulas(line_items, ["FY2024"], formulas=DEFAULT_FORMULA_PACK)

    current_ratio = next(r for r in results if r["key"] == "current_ratio")
    assert current_ratio["values"]["FY2024"]["flag"] == "UNDEFINED"


def test_ebitda_uses_add_back_method_and_chains_into_dependent_ratios():
    line_items = [
        _line_item("net_profit", {"FY2024": (100, 0.95)}),
        _line_item("depreciation", {"FY2024": (20, 0.95)}),
        _line_item("finance_cost", {"FY2024": (10, 0.95)}),
        _line_item("tax_expense", {"FY2024": (30, 0.95)}),
        _line_item("amortization", {"FY2024": (5, 0.95)}),
        _line_item("revenue", {"FY2024": (1000, 0.95)}),
    ]
    results = apply_formulas(line_items, ["FY2024"], formulas=DEFAULT_FORMULA_PACK)

    ebitda = next(r for r in results if r["key"] == "ebitda")
    assert ebitda["values"]["FY2024"]["value"] == 165  # 100+20+10+30+5

    # EBITDA Margin % chains off the just-computed EBITDA, not a canonical line item
    ebitda_margin = next(r for r in results if r["key"] == "ebitda_margin_pct")
    assert round(ebitda_margin["values"]["FY2024"]["value"], 1) == 16.5  # 165/1000*100


def test_cash_conversion_cycle_chains_off_the_three_days_formulas():
    line_items = [
        _line_item("inventories", {"FY2024": (100, 0.95)}),
        _line_item("cost_of_sales", {"FY2024": (365, 0.95)}),  # -> inventory_days = 100
        _line_item("trade_receivables", {"FY2024": (200, 0.95)}),
        _line_item("revenue", {"FY2024": (365, 0.95)}),  # -> receivable_days = 200
        _line_item("trade_payables", {"FY2024": (50, 0.95)}),  # -> payable_days = 50
    ]
    results = apply_formulas(line_items, ["FY2024"], formulas=DEFAULT_FORMULA_PACK)

    ccc = next(r for r in results if r["key"] == "cash_conversion_cycle")
    assert round(ccc["values"]["FY2024"]["value"]) == 250  # 100 + 200 - 50


def test_revenue_growth_uses_prior_fiscal_year():
    line_items = [_line_item("revenue", {"FY2024": (110, 0.95), "FY2023": (100, 0.95)})]

    results = apply_formulas(line_items, ["FY2024", "FY2023"], formulas=[])

    growth = next(r for r in results if r["key"] == "revenue_growth_pct")
    assert round(growth["values"]["FY2024"]["value"], 1) == 10.0  # (110/100 - 1) * 100
    assert growth["values"]["FY2023"]["flag"] == "MISSING"  # oldest year has no prior year to compare to
