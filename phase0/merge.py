"""Merge per-document extractions into one record per distinct FYE year,
preferring each year's "primary" source document, then reconciling against
any other document that also reports the same FYE as a comparative column:
per field, prefer whichever source's OWN report date is more recent when
they disagree (the blueprint's §5 "comparative-restatement" rule — a company
restating a prior-year comparative in its newest audit, or a scan artifact
in an older document, should lose to the newer report), leaving anything
that still can't be resolved as a cross-check conflict for the analyst."""
from __future__ import annotations

from dataclasses import dataclass, field

from .fields import ALL_VALUE_FIELDS, UNIT_MULTIPLIER
from .schema import DocumentExtraction, YearExtraction

_TOLERANCE_AED = 1.0  # after normalizing to whole AED units


@dataclass
class CrossCheckConflict:
    field: str
    chosen_source: str
    chosen_value: float
    other_source: str
    other_value: float
    diff: float


@dataclass
class Restatement:
    field: str
    old_source: str
    old_value: float
    new_source: str
    new_value: float


@dataclass
class MergedYear:
    fye_date: str
    source_file: str
    nature_of_financials: str
    period_in_months: float
    source_currency: str
    source_unit_scale: str
    values: dict[str, float | None]
    provenance: dict[str, int]
    flags: list
    reported_subtotals: dict[str, float | None] = field(default_factory=dict)
    cross_check_conflicts: list[CrossCheckConflict] = field(default_factory=list)
    restatements: list[Restatement] = field(default_factory=list)
    # Per-year, not per-document: different fiscal years can come from
    # different source PDFs audited by different firms (e.g. an auditor
    # change), so this is the auditor of whichever document this specific
    # year's data was chosen from — not necessarily the same across years.
    auditor_name_and_grade: str | None = None


def _normalized_value(year: YearExtraction, field_name: str) -> float | None:
    v = year.values.get(field_name)
    if v is None:
        return None
    return v * UNIT_MULTIPLIER.get(year.source_unit_scale, 1)


def _doc_report_date(doc: DocumentExtraction) -> str | None:
    """The FYE this document is itself primarily reporting on — used to rank
    documents by recency, independent of which historical year we're merging."""
    for y in doc.years:
        if y.is_primary_period:
            return y.fye_date
    return None


def merge_documents(
    doc_results: list[tuple[str, DocumentExtraction]]
) -> tuple[list[MergedYear], list[str]]:
    """doc_results: [(source_filename, DocumentExtraction), ...]
    Returns (merged years sorted ascending by fye_date, warning notes)."""
    warnings: list[str] = []
    doc_report_date = {source_file: _doc_report_date(doc) for source_file, doc in doc_results}
    doc_auditor = {source_file: doc.auditor_name_and_grade for source_file, doc in doc_results}

    # (source_file, YearExtraction) flattened
    entries: list[tuple[str, YearExtraction]] = []
    for source_file, doc in doc_results:
        for y in doc.years:
            entries.append((source_file, y))

    by_fye: dict[str, list[tuple[str, YearExtraction]]] = {}
    for source_file, y in entries:
        by_fye.setdefault(y.fye_date, []).append((source_file, y))

    merged: list[MergedYear] = []
    for fye_date, group in by_fye.items():
        primaries = [g for g in group if g[1].is_primary_period]
        if len(primaries) >= 1:
            if len(primaries) > 1:
                warnings.append(
                    f"FYE {fye_date}: multiple documents claim primary period "
                    f"({[g[0] for g in primaries]}); using the first."
                )
            chosen_source, chosen_year = primaries[0]
        else:
            # No document treats this as its primary year (comparative-only
            # across all sources) — pick whichever has the most disclosed fields.
            chosen_source, chosen_year = max(
                group, key=lambda g: sum(v is not None for v in g[1].values.values())
            )
            warnings.append(
                f"FYE {fye_date}: no source treats this as primary; using "
                f"{chosen_source} (most complete comparative column)."
            )

        # Normalize to whole AED units at merge time so a later per-field
        # override from a source with a different unit_scale can't silently
        # mix scales in one year's values dict.
        values: dict[str, float | None] = {
            f: _normalized_value(chosen_year, f) for f in ALL_VALUE_FIELDS
        }
        provenance = dict(chosen_year.provenance)
        field_source = {f: chosen_source for f in ALL_VALUE_FIELDS if values[f] is not None}
        field_report_date = {f: doc_report_date.get(chosen_source) for f in field_source}

        conflicts: list[CrossCheckConflict] = []
        restatements: list[Restatement] = []
        for other_source, other_year in group:
            if other_source == chosen_source and other_year is chosen_year:
                continue
            other_report_date = doc_report_date.get(other_source)
            for f in ALL_VALUE_FIELDS:
                other_v = _normalized_value(other_year, f)
                if other_v is None:
                    continue
                current_v = values.get(f)
                if current_v is None:
                    # Chosen document didn't disclose it at all — take it.
                    values[f] = other_v
                    field_source[f] = other_source
                    field_report_date[f] = other_report_date
                    if other_year.provenance.get(f) is not None:
                        provenance[f] = other_year.provenance[f]
                    continue
                if abs(current_v - other_v) <= _TOLERANCE_AED:
                    continue  # agree, nothing to do

                current_report_date = field_report_date.get(f)
                prefer_other = (
                    other_report_date is not None
                    and (current_report_date is None or other_report_date > current_report_date)
                )
                if prefer_other:
                    restatements.append(
                        Restatement(
                            field=f,
                            old_source=field_source[f],
                            old_value=current_v,
                            new_source=other_source,
                            new_value=other_v,
                        )
                    )
                    values[f] = other_v
                    field_source[f] = other_source
                    field_report_date[f] = other_report_date
                    if other_year.provenance.get(f) is not None:
                        provenance[f] = other_year.provenance[f]
                else:
                    conflicts.append(
                        CrossCheckConflict(
                            field=f,
                            chosen_source=field_source[f],
                            chosen_value=current_v,
                            other_source=other_source,
                            other_value=other_v,
                            diff=current_v - other_v,
                        )
                    )

        merged.append(
            MergedYear(
                fye_date=fye_date,
                source_file=chosen_source,
                nature_of_financials=chosen_year.nature_of_financials,
                period_in_months=chosen_year.period_in_months,
                source_currency=chosen_year.source_currency,
                source_unit_scale="units",  # values are already normalized above
                values=values,
                provenance=provenance,
                flags=list(chosen_year.flags),
                reported_subtotals={
                    k: v * UNIT_MULTIPLIER.get(chosen_year.source_unit_scale, 1)
                    for k, v in chosen_year.reported_subtotals.items()
                    if v is not None
                },
                cross_check_conflicts=conflicts,
                restatements=restatements,
                auditor_name_and_grade=doc_auditor.get(chosen_source),
            )
        )

    merged.sort(key=lambda m: m.fye_date)

    return merged, warnings


def assign_year_columns(merged: list[MergedYear]) -> tuple[list[MergedYear | None], list[str]]:
    """Maps merged years onto the template's 4 column slots: up to 3 trailing
    AUDITED years, right-aligned into slots 0-2 (so 2 audited years land in
    slots 1-2, leaving slot 0 blank — NOT slots 0-1) — slot 3 is always
    reserved for the single most recent non-audited (In-House/interim)
    period. Confirmed against a real analyst-built reference workbook: a
    borrower with 2 audited years + 1 in-house interim used columns E,G,I
    and left C blank, rather than packing chronologically into C,E,G."""
    warnings: list[str] = []
    audited = sorted((y for y in merged if y.nature_of_financials == "Audited"), key=lambda y: y.fye_date)
    interim = sorted((y for y in merged if y.nature_of_financials != "Audited"), key=lambda y: y.fye_date)

    if len(audited) > 3:
        warnings.append(
            f"{len(audited)} audited years found but only 3 audited column slots "
            f"(C/E/G) exist; dropping the {len(audited) - 3} oldest."
        )
        audited = audited[-3:]
    if len(interim) > 1:
        warnings.append(
            f"{len(interim)} non-audited (In-House) periods found but only 1 interim "
            f"column slot (I) exists; keeping the most recent "
            f"({interim[-1].fye_date}), dropping {[y.fye_date for y in interim[:-1]]}."
        )
        interim = interim[-1:]

    slots: list[MergedYear | None] = [None, None, None, None]
    start = 3 - len(audited)
    for i, y in enumerate(audited):
        slots[start + i] = y
    if interim:
        slots[3] = interim[0]

    return slots, warnings
