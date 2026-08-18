"""Canonical data contract shared by every pipeline stage (blueprint §3)."""
from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field

FlagType = Literal[
    "MISSING",
    "UNCLEAR",
    "CONFLICT",
    "IDENTITY_MISMATCH",
    "SCALE_CONFLICT",
    "RESTATED",
    "SUPERSEDED_SOURCE",
    "NOTE_MISMATCH",
    "OCR_OVERRIDDEN",
    "PARSER_FAILED",
    "ANALYST_OVERRIDE",
    "ANALYST_MAPPED",
    "UNDEFINED",
    "DERIVED",  # value computed from a formula, not printed on the statement (§ mapping spec fallback rules)
    "NEGATIVE_VALUE",  # field expected to be >= 0 came back negative
    "RANGE_MISMATCH",  # a mapping-spec identity/range rule failed (e.g. COGS > Revenue)
]


class Flag(BaseModel):
    type: FlagType
    note: str = ""


class FiscalYear(BaseModel):
    label: str
    year_end_date: str = ""


class Provenance(BaseModel):
    file_id: str = ""
    page: Optional[int] = None
    table: Optional[str] = None
    row: Optional[int] = None
    snippet: str = ""
    pass_: list[str] = Field(default_factory=list, alias="pass")

    model_config = {"populate_by_name": True}


# ---- Stage 1: parser output ------------------------------------------------

class TableRow(BaseModel):
    label: str = ""
    values: list[str] = Field(default_factory=list)
    row_note_refs: list[str] = Field(default_factory=list)


class ParsedTable(BaseModel):
    title: str = ""
    column_headers: list[str] = Field(default_factory=list)
    rows: list[TableRow] = Field(default_factory=list)


class DocumentBlock(BaseModel):
    file_id: str = ""
    page: int = 0
    tables: list[ParsedTable] = Field(default_factory=list)
    loose_text: str = ""
    currency_mentions: list[str] = Field(default_factory=list)
    unit_scale_mentions: list[str] = Field(default_factory=list)
    ocr: bool = False


# ---- Stage 2: locator output ------------------------------------------------

class StatementRange(BaseModel):
    start_page: Optional[int] = None
    end_page: Optional[int] = None


class LocatorOutput(BaseModel):
    file_id: str = ""
    statement_map: dict[str, StatementRange] = Field(default_factory=dict)
    fiscal_years: list[FiscalYear] = Field(default_factory=list)
    currency: Optional[str] = None
    unit_scale: Optional[str] = None
    audited: Optional[bool] = None
    auditor: Optional[str] = None
    consolidation: Optional[str] = None
    flags: list[Flag] = Field(default_factory=list)


# ---- Stage 3: raw extraction (per pass, pre-consensus) ---------------------

class RawExtractionItem(BaseModel):
    canonical_key: Optional[str] = None
    label_as_printed: str = ""
    value: Optional[float] = None
    fiscal_year: str
    file_id: str = ""
    table_title: Optional[str] = None
    row_index: Optional[int] = None
    snippet: str = ""
    flags: list[Flag] = Field(default_factory=list)
    unmapped: bool = False


class ExtractionListResult(BaseModel):
    items: list[RawExtractionItem] = Field(default_factory=list)


class ExtractionPassResult(BaseModel):
    pass_name: Literal["A", "B"]
    file_id: str
    items: list[RawExtractionItem] = Field(default_factory=list)


# ---- Stage 4: consensus / canonical job -------------------------------------

class LineItemValue(BaseModel):
    value: Optional[float] = None
    confidence: float = 0.0
    flags: list[Flag] = Field(default_factory=list)
    provenance: list[Provenance] = Field(default_factory=list)


class LineItem(BaseModel):
    canonical_key: str
    label_as_printed: str = ""
    values: dict[str, LineItemValue] = Field(default_factory=dict)


class UnmappedItem(BaseModel):
    label_as_printed: str
    values: dict[str, Optional[float]] = Field(default_factory=dict)
    provenance: list[Provenance] = Field(default_factory=list)


class IdentityCheckResult(BaseModel):
    check: str
    results: dict[str, str]  # fiscal_year label -> "PASS" | "FAIL(diff=...)" | "SKIPPED"


class JobMetadata(BaseModel):
    currency: Optional[str] = None
    unit_scale: Optional[str] = None
    fiscal_years: list[FiscalYear] = Field(default_factory=list)
    audited: Optional[bool] = None
    auditor: Optional[str] = None
    consolidation: Optional[str] = None


class CanonicalJob(BaseModel):
    job_id: str
    files: list[dict] = Field(default_factory=list)
    metadata: JobMetadata = Field(default_factory=JobMetadata)
    line_items: list[LineItem] = Field(default_factory=list)
    unmapped_items: list[UnmappedItem] = Field(default_factory=list)
    identity_checks: list[IdentityCheckResult] = Field(default_factory=list)
