"""Pydantic models validating the LLM's extraction JSON against fields.py."""
from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, Field, field_validator

from .fields import ALL_VALUE_FIELDS, SUBTOTAL_FIELDS


class Flag(BaseModel):
    field: Optional[str] = None
    type: str  # MISSING | UNCLEAR | CONVERTED | NETTED | OTHER
    note: str = ""


class YearExtraction(BaseModel):
    fye_date: str  # YYYY-MM-DD
    is_primary_period: bool
    nature_of_financials: str  # "Audited" | "In-House"
    period_in_months: float
    source_currency: str
    source_unit_scale: str  # "units" | "thousands" | "millions"
    values: dict[str, Optional[float]] = Field(default_factory=dict)
    provenance: dict[str, Optional[int]] = Field(default_factory=dict)
    flags: list[Flag] = Field(default_factory=list)
    # Auxiliary, not written to the template — see fields.SUBTOTAL_FIELDS.
    reported_subtotals: dict[str, Optional[float]] = Field(default_factory=dict)

    @field_validator("values")
    @classmethod
    def drop_unknown_fields(cls, v: dict[str, Optional[float]]) -> dict[str, Optional[float]]:
        # extract.py runs a field-name repair retry before validation reaches
        # here; this is only the last-resort safety net if that retry still
        # left non-canonical keys — the pipeline must not crash on one bad
        # field name, but losing data silently here means the repair retry
        # failed and is worth investigating.
        unknown = set(v) - ALL_VALUE_FIELDS
        if unknown:
            print(f"  !! UNRESOLVED after repair retry — dropping non-canonical field name(s): {sorted(unknown)}")
            for k in unknown:
                v.pop(k)
        return v

    @field_validator("reported_subtotals")
    @classmethod
    def drop_unknown_subtotals(cls, v: dict[str, Optional[float]]) -> dict[str, Optional[float]]:
        return {k: val for k, val in v.items() if k in SUBTOTAL_FIELDS}

    @field_validator("nature_of_financials")
    @classmethod
    def check_nature(cls, v: str) -> str:
        if v not in ("Audited", "In-House"):
            raise ValueError('nature_of_financials must be "Audited" or "In-House"')
        return v


class DocumentExtraction(BaseModel):
    company_name: str
    auditor_name_and_grade: Optional[str] = None
    years: list[YearExtraction]


def find_unknown_value_fields(raw_json: dict) -> set[str]:
    """Scan a not-yet-validated raw extraction dict for non-canonical keys
    under any year's "values" — used by extract.py to trigger a field-name
    repair retry before they'd otherwise be silently dropped."""
    unknown: set[str] = set()
    for year in raw_json.get("years", []):
        unknown |= set(year.get("values", {})) - ALL_VALUE_FIELDS
    return unknown
