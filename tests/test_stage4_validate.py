from schemas.models import ExtractionPassResult, LineItem, LineItemValue, LocatorOutput, RawExtractionItem
from pipeline.stage4_validate import build_consensus, derive_missing_line_items, run_identity_checks, validate_ranges

FILE_ENTRY = {"file_id": "f1"}
LOCATOR = LocatorOutput(file_id="f1")


def _item(**kwargs) -> RawExtractionItem:
    defaults = dict(canonical_key="total_assets", label_as_printed="Total assets", fiscal_year="FY2024")
    defaults.update(kwargs)
    return RawExtractionItem(**defaults)


def test_agreement_between_passes_yields_high_confidence():
    pass_a = ExtractionPassResult(pass_name="A", file_id="f1", items=[_item(value=240100)])
    pass_b = ExtractionPassResult(pass_name="B", file_id="f1", items=[_item(value=240100)])

    line_items = build_consensus(FILE_ENTRY, LOCATOR, pass_a, pass_b)

    assert len(line_items) == 1
    lv = line_items[0].values["FY2024"]
    assert lv.value == 240100
    assert lv.confidence == round(0.95 * 1.0, 2)
    assert lv.flags == []


def test_disagreement_between_passes_flags_unclear():
    pass_a = ExtractionPassResult(pass_name="A", file_id="f1", items=[_item(value=240100)])
    pass_b = ExtractionPassResult(pass_name="B", file_id="f1", items=[_item(value=241000)])

    line_items = build_consensus(FILE_ENTRY, LOCATOR, pass_a, pass_b)

    lv = line_items[0].values["FY2024"]
    assert lv.confidence == round(0.95 * 0.4, 2)
    assert any(f.type == "UNCLEAR" for f in lv.flags)


def test_identity_check_pass_boosts_confidence():
    pass_a = ExtractionPassResult(
        pass_name="A",
        file_id="f1",
        items=[
            _item(canonical_key="total_assets", value=240100),
            _item(canonical_key="non_current_liabilities", value=80000),
            _item(canonical_key="current_liabilities", value=72800),
            _item(canonical_key="total_equity", value=87300),
        ],
    )
    pass_b = ExtractionPassResult(pass_name="B", file_id="f1", items=list(pass_a.items))

    line_items = build_consensus(FILE_ENTRY, LOCATOR, pass_a, pass_b)
    checks = run_identity_checks(line_items, ["FY2024"])

    assert checks[0].check == "assets_eq_liab_plus_equity"
    assert checks[0].results["FY2024"] == "PASS"
    by_key = {li.canonical_key: li for li in line_items}
    assert by_key["total_assets"].values["FY2024"].confidence == 0.99  # capped after 1.05x boost


def test_identity_check_fail_flags_identity_mismatch():
    pass_a = ExtractionPassResult(
        pass_name="A",
        file_id="f1",
        items=[
            _item(canonical_key="total_assets", value=240100),
            _item(canonical_key="non_current_liabilities", value=80000),
            _item(canonical_key="current_liabilities", value=72800),
            _item(canonical_key="total_equity", value=50000),  # doesn't balance
        ],
    )
    pass_b = ExtractionPassResult(pass_name="B", file_id="f1", items=list(pass_a.items))

    line_items = build_consensus(FILE_ENTRY, LOCATOR, pass_a, pass_b)
    checks = run_identity_checks(line_items, ["FY2024"])

    assert checks[0].results["FY2024"].startswith("FAIL")
    by_key = {li.canonical_key: li for li in line_items}
    assert any(f.type == "IDENTITY_MISMATCH" for f in by_key["total_assets"].values["FY2024"].flags)


def test_total_equity_and_liabilities_check_is_independent_of_first_check():
    pass_a = ExtractionPassResult(
        pass_name="A",
        file_id="f1",
        items=[
            _item(canonical_key="total_assets", value=240100),
            _item(canonical_key="total_equity_and_liabilities", value=240100),
        ],
    )
    pass_b = ExtractionPassResult(pass_name="B", file_id="f1", items=list(pass_a.items))

    line_items = build_consensus(FILE_ENTRY, LOCATOR, pass_a, pass_b)
    checks = run_identity_checks(line_items, ["FY2024"])

    assets_eq_check = next(c for c in checks if c.check == "assets_eq_liab_plus_equity")
    total_eq_liab_check = next(c for c in checks if c.check == "total_equity_and_liabilities_matches_assets")
    assert assets_eq_check.results["FY2024"] == "SKIPPED"  # non_current/current_liabilities not provided
    assert total_eq_liab_check.results["FY2024"] == "PASS"


def _line_item(key: str, value: float, confidence: float = 0.95) -> LineItem:
    return LineItem(
        canonical_key=key,
        label_as_printed=key,
        values={"FY2024": LineItemValue(value=value, confidence=confidence)},
    )


def test_derive_missing_line_items_computes_gross_profit_when_absent():
    line_items = [_line_item("revenue", 100000), _line_item("cost_of_sales", 60000)]

    result = derive_missing_line_items(line_items, ["FY2024"])

    gross_profit = next(li for li in result if li.canonical_key == "gross_profit")
    lv = gross_profit.values["FY2024"]
    assert lv.value == 40000
    assert any(f.type == "DERIVED" for f in lv.flags)


def test_derive_missing_line_items_never_overrides_a_printed_value():
    line_items = [
        _line_item("revenue", 100000),
        _line_item("cost_of_sales", 60000),
        _line_item("gross_profit", 39000),  # printed value, deliberately != revenue - cost_of_sales
    ]

    result = derive_missing_line_items(line_items, ["FY2024"])

    gross_profit = next(li for li in result if li.canonical_key == "gross_profit")
    assert gross_profit.values["FY2024"].value == 39000
    assert gross_profit.values["FY2024"].flags == []


def test_validate_ranges_flags_negative_value_on_non_negative_field():
    line_items = [_line_item("current_assets", -500)]

    validate_ranges(line_items, ["FY2024"])

    assert any(f.type == "NEGATIVE_VALUE" for f in line_items[0].values["FY2024"].flags)


def test_validate_ranges_flags_range_mismatch_when_cogs_exceeds_revenue():
    line_items = [_line_item("gross_profit", -1000)]

    validate_ranges(line_items, ["FY2024"])

    assert any(f.type == "RANGE_MISMATCH" for f in line_items[0].values["FY2024"].flags)


def test_validate_ranges_allows_negative_total_equity_but_flags_it():
    line_items = [_line_item("total_equity", -2000)]

    validate_ranges(line_items, ["FY2024"])

    flags = line_items[0].values["FY2024"].flags
    assert not any(f.type == "NEGATIVE_VALUE" for f in flags)  # total_equity is excluded from the blanket check
    assert any(f.type == "RANGE_MISMATCH" for f in flags)  # but still flagged as high-risk
