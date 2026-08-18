"""Deterministic currency conversion to AED — runs in Python, not the LLM,
consistent with the "extraction only, computation in code" principle used
throughout this pipeline (an LLM asked to multiply by an FX rate is exactly
the kind of arithmetic that should never be trusted to a language model).

Only currencies with a reliable, effectively-fixed rate are converted (see
fields.FIXED_AED_CONVERSION_RATES — currently just the AED/USD peg, fixed
at 3.6725 since 1997). Anything else is left in its original currency and
flagged so a human supplies the rate, rather than guessing a fluctuating
market rate."""
from __future__ import annotations

from .fields import ALL_VALUE_FIELDS, FIXED_AED_CONVERSION_RATES
from .schema import Flag, YearExtraction


def convert_year_to_aed(year: YearExtraction) -> None:
    """Mutates year in place: if source_currency is a non-AED currency with
    a known fixed rate, multiplies every numeric value (and reported
    subtotal) by that rate, updates source_currency to "AED", and appends a
    flag documenting the original currency, the rate used, and that a
    conversion happened — so it's visible in the review screen and the
    console output, never a silent change. If the currency is unknown, adds
    a flag instead and leaves the values untouched."""
    currency = (year.source_currency or "").strip().upper()
    if currency in ("", "AED"):
        return

    rate = FIXED_AED_CONVERSION_RATES.get(currency)
    if rate is None:
        year.flags.append(
            Flag(
                field=None,
                type="UNCLEAR",
                note=(
                    f"Source currency is {currency}, not AED, and no fixed conversion "
                    f"rate is configured for it. Values were left in {currency} — "
                    f"convert manually before relying on this year's figures."
                ),
            )
        )
        return

    for field in ALL_VALUE_FIELDS:
        v = year.values.get(field)
        if v is not None:
            year.values[field] = v * rate
    for key, v in list(year.reported_subtotals.items()):
        if v is not None:
            year.reported_subtotals[key] = v * rate

    year.flags.append(
        Flag(
            field=None,
            type="CONVERTED",
            note=(
                f"All figures converted from {currency} to AED at a fixed rate of "
                f"{rate} (1 {currency} = {rate} AED). Original currency was {currency}."
            ),
        )
    )
    year.source_currency = "AED"
