"""Per-document extraction: PDF -> validated DocumentExtraction, with raw
artifacts written to disk for debugging (mirrors the blueprint's
jobs/<job_id>/stage_N.json checkpointing pattern, kept simple for Phase 0)."""
from __future__ import annotations

import json
import os
import re

from pydantic import ValidationError

from .currency import convert_year_to_aed
from .identity_check import compute_identity, compute_income_statement
from .llm_client import DEFAULT_MODEL, call_model_on_text, extract_json_blob
from .pdf_text import extract_pdf_text
from .prompt import build_prompt
from .schema import DocumentExtraction, find_unknown_value_fields

_PROMPT = build_prompt()
_RECONCILE_TOLERANCE = 1.0


def _retry_and_parse(document_text: str, model: str, repair_note: str, fallback: dict) -> dict:
    """One repair-retry call, parsed defensively: if the retry's own output
    is ALSO malformed JSON, this returns `fallback` (the last known-good
    parse) instead of letting json.JSONDecodeError escape uncaught — several
    call sites used to do a bare json.loads() on a retry's retry with no
    try/except at all, which crashed the whole extraction on a single bad
    repair response instead of just keeping what already parsed fine."""
    raw_retry = call_model_on_text(document_text, _PROMPT, model=model, repair_note=repair_note)
    try:
        return json.loads(extract_json_blob(raw_retry))
    except (ValueError, json.JSONDecodeError) as e:
        raw_retry2 = call_model_on_text(document_text, _PROMPT, model=model, repair_note=str(e))
        try:
            return json.loads(extract_json_blob(raw_retry2))
        except (ValueError, json.JSONDecodeError) as e2:
            print(f"  !! repair retry produced malformed JSON twice ({e2}); keeping prior output")
            return fallback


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


_TOTALING_RE = re.compile(r"totaling\s+\(?(-?[\d,]+(?:\.\d+)?)\)?", re.IGNORECASE)
_SUM_OF_RE = re.compile(r"sum of (.+?)(?:\.\s|\.$|$)", re.IGNORECASE)
_PAREN_NUM_RE = re.compile(r"\((-?[\d,]+(?:\.\d+)?)\)")
_NOTE_MISMATCH_TOLERANCE = 1.0


def _extract_noted_total(note: str) -> float | None:
    """Pulls the number out of a flag note's own stated arithmetic so it can
    be compared against what actually landed in "values" — this is how the
    two get out of sync: the note's arithmetic is right, the transcribed
    value is a different, wrong number (often a nearby subtotal it grabbed
    instead of doing its own addition). Tries two note phrasings observed in
    practice: "... totaling N" and "... sum of A (n1) and B (n2) ..."."""
    note = note or ""
    totaling = _TOTALING_RE.findall(note)
    if totaling:
        try:
            return float(totaling[-1].replace(",", ""))
        except ValueError:
            pass
    sum_of = _SUM_OF_RE.search(note)
    if sum_of:
        nums = _PAREN_NUM_RE.findall(sum_of.group(1))
        if nums:
            try:
                return sum(float(n.replace(",", "")) for n in nums)
            except ValueError:
                pass
    return None


def _flag_value_contradiction_note(parsed: dict) -> str | None:
    """Detects two specific, mechanically-checkable contradictions between a
    field's "OTHER" flag note and its "values" entry — both are cases where
    the model's own reasoning (visible in the note) disagrees with what it
    actually wrote into "values":
      1. The note describes a computed value but "values" is null.
      2. The note states "...totaling N" but "values" holds a different
         number — the note's arithmetic is right, the transcription is
         wrong (the single most common error observed in testing).
    Unlike _reconciliation_repair_note's broad multi-issue feedback (found
    empirically to cause whack-a-mole regressions elsewhere in the same
    document), this only ever asks the model to copy in numbers it already
    stated in its own flag notes — there's nothing left for it to reshuffle,
    so it's safe to run unconditionally rather than as an opt-in."""
    problems = []
    for year in parsed.get("years", []):
        fye = year.get("fye_date", "?")
        values = year.get("values", {})
        for flag in year.get("flags", []):
            if flag.get("type") != "OTHER":
                continue
            fname = flag.get("field")
            if not fname:
                continue
            note = flag.get("note", "(no note)")
            current = values.get(fname)
            if current is None:
                problems.append(
                    f"- FYE {fye}, field \"{fname}\": your flag note says {note!r} — that "
                    f"note describes a computed value, but values.{fname} is null. Put that "
                    f"computed number into values.{fname}."
                )
                continue
            noted_total = _extract_noted_total(note)
            if noted_total is not None and abs(noted_total - current) > _NOTE_MISMATCH_TOLERANCE:
                problems.append(
                    f"- FYE {fye}, field \"{fname}\": your flag note says {note!r}, which "
                    f"states a total of {noted_total:,.0f}, but values.{fname} is "
                    f"{current:,.0f} — a different number. Your note's arithmetic is what you "
                    f"intended; the value field is a transcription error. Set values.{fname} "
                    f"to {noted_total:,.0f} to match your own note."
                )
    if not problems:
        return None
    return (
        "Some of your \"OTHER\" flags disagree with the corresponding \"values\" entry — "
        "either the field is null when the note describes a computed value, or the note "
        "states one total while \"values\" holds a different number (a transcription error; "
        "a null value with a flag admitting the item exists, or a value that contradicts your "
        "own stated arithmetic, is treated as a pipeline failure). Fix ONLY these specific "
        "fields by making \"values\" match what your own flag note already states; do not "
        "change any other field. Return the COMPLETE corrected JSON object with every field:\n"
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
    parsed: dict | None = None
    last_error: Exception | None = None
    last_raw = raw
    # A transient, occasionally-blank or non-JSON response from the model
    # (no repair note involved yet) is distinct from a genuinely malformed
    # one — retrying the SAME prompt fresh, not just asking it to "fix" an
    # error, has a real chance of getting a normal response on the next
    # attempt. Looped for the same reason as the contradiction-repair below:
    # a single retry isn't always enough.
    for attempt in range(3):
        try:
            parsed = json.loads(extract_json_blob(last_raw))
            break
        except (ValueError, json.JSONDecodeError) as e:
            last_error = e
            print(f"  ! JSON parse failed (attempt {attempt + 1}/3): {e}")
            last_raw = call_model_on_text(document_text, _PROMPT, model=model, repair_note=str(e))
    if parsed is None:
        print(f"  !! all JSON-parse attempts failed; last raw output was:\n{last_raw[:2000]}")
        raise ValueError(f"No JSON object found in model output after 3 attempts: {last_error}")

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
        parsed = _retry_and_parse(document_text, model, repair_note, fallback=parsed)
        still_unknown = find_unknown_value_fields(parsed)
        if still_unknown:
            print(f"  !! field-name repair retry did not fully resolve: {sorted(still_unknown)}")

    # Looped rather than a single attempt: fixing one contradiction can
    # surface (or leave behind) another — e.g. the retry that fills in a
    # missing value elsewhere doesn't re-verify the field it just touched
    # matches its own note's stated total. Capped at a few passes since each
    # is a full model call.
    for attempt in range(3):
        contradiction_note = _flag_value_contradiction_note(parsed)
        if not contradiction_note:
            break
        print(f"  ! flag note(s) contradict their own value (pass {attempt + 1}); requesting a targeted fix")
        parsed = _retry_and_parse(document_text, model, contradiction_note, fallback=parsed)
    else:
        if _flag_value_contradiction_note(parsed):
            print("  !! contradiction repair did not fully resolve after 3 passes; keeping the last output anyway")

    repair_note = _reconciliation_repair_note(parsed)
    if repair_note:
        print("  ! extraction doesn't reconcile against source subtotals (will be visible in the review screen):")
        for line in repair_note.splitlines()[1:]:
            print(f"   {line}")
        if attempt_reconciliation_repair:
            retried = _retry_and_parse(document_text, model, repair_note, fallback=parsed)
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

    raw_json = None
    if use_cache and raw_output_dir and os.path.exists(cache_path):
        try:
            with open(cache_path) as f:
                raw_json = json.load(f)
            print(f"  (using cached extraction: {cache_path})")
        except (ValueError, json.JSONDecodeError) as e:
            # A cache file can end up truncated/corrupt if a prior run was
            # interrupted mid-write (e.g. a Streamlit script rerun cancelling
            # an in-flight extraction) — treat it as a cache miss and
            # re-extract rather than crashing on every future run.
            print(f"  ! cached extraction at {cache_path} is corrupt ({e}); re-extracting")

    if raw_json is None:
        document_text = extract_pdf_text(pdf_path)
        raw_json = _call_and_parse_with_retry(
            document_text, model, attempt_reconciliation_repair=attempt_reconciliation_repair
        )

        if raw_output_dir:
            os.makedirs(raw_output_dir, exist_ok=True)
            # Write to a temp file and rename into place (atomic on the same
            # filesystem) so an interrupted write can never leave a
            # truncated, unparseable file at cache_path for a later run to
            # trip over.
            tmp_path = cache_path + ".tmp"
            with open(tmp_path, "w") as f:
                json.dump(raw_json, f, indent=2)
            os.replace(tmp_path, cache_path)
            with open(os.path.join(raw_output_dir, f"{base}.extracted_text.txt"), "w") as f:
                f.write(document_text)

    try:
        doc = DocumentExtraction.model_validate(raw_json)
    except ValidationError as e:
        raise RuntimeError(
            f"Extraction for {pdf_path} failed schema validation:\n{e}\n\n"
            f"Raw model output:\n{json.dumps(raw_json, indent=2)}"
        ) from e

    for year in doc.years:
        before = year.source_currency
        convert_year_to_aed(year)
        if year.source_currency != before:
            print(f"  ! FYE {year.fye_date}: converted {before} -> AED (see flags for the rate used)")

    return doc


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
