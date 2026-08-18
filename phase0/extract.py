"""Per-document extraction: PDF -> validated DocumentExtraction, with raw
artifacts written to disk for debugging (mirrors the blueprint's
jobs/<job_id>/stage_N.json checkpointing pattern, kept simple for Phase 0)."""
from __future__ import annotations

import json
import os

from pydantic import ValidationError

from .identity_check import compute_identity, compute_income_statement
from .llm_client import DEFAULT_MODEL, call_model_on_text, extract_json_blob
from .pdf_text import extract_pdf_text
from .prompt import build_prompt
from .schema import DocumentExtraction, find_unknown_value_fields

_PROMPT = build_prompt()
_RECONCILE_TOLERANCE = 1.0


def _reconciliation_repair_note(parsed: dict) -> str | None:
    """Checks every year in a not-yet-validated extraction against the
    source's own reported subtotals (Assets=Liab+Equity, Gross Profit, Net
    Profit) and builds a repair note describing exactly what doesn't add up
    — feeding the specific gap back gets a much more reliable correction
    than a generic retry, matching what actually fixed similar bugs in
    earlier manual rounds (e.g. Finance Costs folded into the wrong field,
    depreciation double-counted between a note split and the face figure)."""
    problems = []
    for year in parsed.get("years", []):
        values = year.get("values", {})
        subtotals = year.get("reported_subtotals", {})
        fye = year.get("fye_date", "?")

        bs = compute_identity(values, subtotals, fye)
        if not bs.balances and subtotals.get("total_assets") is not None:
            problems.append(
                f"- FYE {fye}: Total Assets computed as {bs.total_assets:,.0f} but Total "
                f"Liabilities+Equity computed as {bs.total_liabilities + bs.total_equity:,.0f} "
                f"(off by {bs.assets_vs_liab_equity_diff:,.0f})."
            )
        for key, diff in bs.vs_reported_subtotal_diffs.items():
            problems.append(
                f"- FYE {fye}: your extracted values sum to a {key} of "
                f"{diff:,.0f} more than the source document's own printed {key} subtotal — "
                f"you are missing a line item, double-counted one, or misclassified one as "
                f"current vs non-current (or vice versa)."
            )

        is_result = compute_income_statement(values, subtotals, fye)
        for key, diff in is_result.vs_reported_diffs.items():
            label = "Gross Profit" if key == "reported_gross_profit" else "Net Profit for the period"
            problems.append(
                f"- FYE {fye}: your extracted P&L fields compute a {label} that is "
                f"{diff:,.0f} different from the source's own printed {label} figure. Common "
                f"causes: Finance Costs/Interest Expense folded into "
                f"other_operating_income_expense instead of kept in interest_expenses; "
                f"depreciation double-counted (extracted separately into 'depreciation' or "
                f"'depreciation_in_cogs' AND left inside cost_of_sales/ga_and_selling_expenses's "
                f"face total instead of being excluded from it); or a netted figure (like "
                f"other_operating_income_expense) computed with the wrong sign or wrong "
                f"components — re-derive it as the sum of its stated components with the "
                f"correct sign and double check the arithmetic matches what you put in the "
                f"'values' field, not just what you wrote in the flag note."
            )

    if not problems:
        return None
    return (
        "Your extraction does not reconcile against the source document's own printed "
        "subtotals. Review and correct these specific issues, then return the COMPLETE "
        "corrected JSON object with every field (not just the ones that changed):\n"
        + "\n".join(problems)
    )


def _call_and_parse_with_retry(
    document_text: str, model: str, attempt_reconciliation_repair: bool = False
) -> dict:
    """JSON-parse repair retry (one shot), then a second, separate repair
    retry if the parsed JSON used non-canonical field names — field-name
    drift silently dropped whole liability lines in round 1, so it's worth
    a dedicated retry rather than falling straight through to dropping.

    attempt_reconciliation_repair (off by default): also retries once when
    the extraction doesn't reconcile against the source's own printed
    subtotals. Empirically this made things worse, not better — feeding back
    several simultaneous BS/P&L discrepancies in one repair note causes the
    model to reshuffle values while chasing the flagged issues, "fixing"
    some while silently breaking previously-correct fields elsewhere in the
    same document (whack-a-mole). Left here, off by default, for anyone
    wanting to experiment with a more surgical version (e.g. one repair
    call per discrepancy instead of one combined note)."""
    raw = call_model_on_text(document_text, _PROMPT, model=model)
    try:
        parsed = json.loads(extract_json_blob(raw))
    except (ValueError, json.JSONDecodeError) as e:
        raw_retry = call_model_on_text(document_text, _PROMPT, model=model, repair_note=str(e))
        parsed = json.loads(extract_json_blob(raw_retry))

    unknown = find_unknown_value_fields(parsed)
    if unknown:
        print(f"  ! non-canonical field name(s) detected, requesting a remap: {sorted(unknown)}")
        repair_note = (
            f"You used these field name(s) in \"values\" which are NOT in my canonical "
            f"field list: {sorted(unknown)}. Re-map each of these to the correct canonical "
            f"field name (see the list in the prompt above) — for example, bank borrowings "
            f"must use \"short_term_bank_borrowings\" / \"long_term_debt\" / "
            f"\"short_term_portion_of_long_term_debt\", never a name you invented. If a value "
            f"genuinely doesn't fit any canonical field, fold it into the nearest catch-all "
            f"field per the catch-all guidance, or otherwise note it in \"flags\" (type "
            f"\"OTHER\") — do not leave it under a non-canonical key. Return the COMPLETE "
            f"corrected JSON object with every field, not just the ones that changed."
        )
        raw_retry = call_model_on_text(
            document_text, _PROMPT, model=model, repair_note=repair_note
        )
        try:
            parsed = json.loads(extract_json_blob(raw_retry))
        except (ValueError, json.JSONDecodeError) as e:
            raw_retry2 = call_model_on_text(
                document_text, _PROMPT, model=model, repair_note=str(e)
            )
            parsed = json.loads(extract_json_blob(raw_retry2))
        still_unknown = find_unknown_value_fields(parsed)
        if still_unknown:
            print(f"  !! field-name repair retry did not fully resolve: {sorted(still_unknown)}")

    repair_note = _reconciliation_repair_note(parsed)
    if repair_note:
        print("  ! extraction doesn't reconcile against source subtotals (will be visible in the review screen):")
        for line in repair_note.splitlines()[1:]:
            print(f"   {line}")
        if attempt_reconciliation_repair:
            raw_retry = call_model_on_text(document_text, _PROMPT, model=model, repair_note=repair_note)
            try:
                retried = json.loads(extract_json_blob(raw_retry))
            except (ValueError, json.JSONDecodeError) as e:
                raw_retry2 = call_model_on_text(document_text, _PROMPT, model=model, repair_note=str(e))
                retried = json.loads(extract_json_blob(raw_retry2))
            still_broken = _reconciliation_repair_note(retried)
            if still_broken:
                print("  !! reconciliation repair retry did not fully resolve; keeping the retry's output anyway")
            parsed = retried

    return parsed


def extract_document(
    pdf_path: str,
    model: str = DEFAULT_MODEL,
    raw_output_dir: str | None = None,
    use_cache: bool = True,
    attempt_reconciliation_repair: bool = False,
) -> DocumentExtraction:
    base = os.path.splitext(os.path.basename(pdf_path))[0]
    cache_path = os.path.join(raw_output_dir or "", f"{base}.raw.json")

    if use_cache and raw_output_dir and os.path.exists(cache_path):
        print(f"  (using cached extraction: {cache_path})")
        with open(cache_path) as f:
            raw_json = json.load(f)
    else:
        document_text = extract_pdf_text(pdf_path)
        raw_json = _call_and_parse_with_retry(
            document_text, model, attempt_reconciliation_repair=attempt_reconciliation_repair
        )

        if raw_output_dir:
            os.makedirs(raw_output_dir, exist_ok=True)
            with open(cache_path, "w") as f:
                json.dump(raw_json, f, indent=2)
            with open(os.path.join(raw_output_dir, f"{base}.extracted_text.txt"), "w") as f:
                f.write(document_text)

    try:
        return DocumentExtraction.model_validate(raw_json)
    except ValidationError as e:
        raise RuntimeError(
            f"Extraction for {pdf_path} failed schema validation:\n{e}\n\n"
            f"Raw model output:\n{json.dumps(raw_json, indent=2)}"
        ) from e


if __name__ == "__main__":
    import argparse
    from dotenv import load_dotenv

    load_dotenv()
    ap = argparse.ArgumentParser(description="Extract one PDF for debugging")
    ap.add_argument("pdf_path")
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--out-dir", default=None)
    args = ap.parse_args()

    result = extract_document(args.pdf_path, model=args.model, raw_output_dir=args.out_dir)
    print(result.model_dump_json(indent=2))
