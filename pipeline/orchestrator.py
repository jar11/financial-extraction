"""Sequential state machine over Stages 0-6, with parallel fan-out left as an
extension point inside stage 1 (one parser per file) and stage 3 (Pass A / B).
Every stage persists JSON to jobs/<job_id>/ so a job is resumable and each
stage is independently re-runnable (blueprint §1 data-flow contract, §9
checkpointing).
"""
from __future__ import annotations

from pathlib import Path

from schemas.models import CanonicalJob, JobMetadata

from . import stage0_ingest, stage2_locator, stage4_validate, stage5_formulas, stage6_excel
from .jobstore import write_json
from .stage1_parsers.pdf import parse_pdf
from .stage3_extract import extract_pass


def run_job(job_id: str, file_paths: list[str], jobs_root: Path = Path("jobs")) -> Path:
    job_dir = jobs_root / job_id
    job_dir.mkdir(parents=True, exist_ok=True)

    manifest = stage0_ingest.ingest(file_paths, job_dir)

    metadata: JobMetadata | None = None
    fiscal_year_labels: list[str] = []
    all_line_items = []

    for file_entry in manifest["files"]:
        if file_entry["type"] != "pdf":
            # Excel/image routes are not implemented in this skeleton (see README).
            continue

        blocks = parse_pdf(file_entry)
        write_json(job_dir / f"stage1_{file_entry['file_id']}.json", [b.model_dump(by_alias=True) for b in blocks])

        locator = stage2_locator.locate(file_entry, blocks)
        write_json(job_dir / f"stage2_{file_entry['file_id']}.json", locator.model_dump())

        if metadata is None:
            metadata = JobMetadata(
                currency=locator.currency,
                unit_scale=locator.unit_scale,
                fiscal_years=locator.fiscal_years,
                audited=locator.audited,
                auditor=locator.auditor,
                consolidation=locator.consolidation,
            )
            fiscal_year_labels = [fy.label for fy in locator.fiscal_years]

        pass_a = extract_pass(file_entry, locator, blocks, "A")
        pass_b = extract_pass(file_entry, locator, blocks, "B")
        write_json(
            job_dir / f"stage3_{file_entry['file_id']}.json",
            {"A": pass_a.model_dump(), "B": pass_b.model_dump()},
        )

        source_is_ocr = any(block.ocr for block in blocks)
        all_line_items.extend(
            stage4_validate.build_consensus(file_entry, locator, pass_a, pass_b, source_is_ocr=source_is_ocr)
        )

    merged_line_items = stage4_validate.merge_line_items_across_files(all_line_items)
    merged_line_items = stage4_validate.derive_missing_line_items(merged_line_items, fiscal_year_labels)
    stage4_validate.validate_ranges(merged_line_items, fiscal_year_labels)
    identity_checks = stage4_validate.run_identity_checks(merged_line_items, fiscal_year_labels)
    write_json(
        job_dir / "stage4.json",
        {
            "line_items": [li.model_dump() for li in merged_line_items],
            "identity_checks": [ic.model_dump() for ic in identity_checks],
        },
    )

    formula_results = stage5_formulas.apply_formulas(merged_line_items, fiscal_year_labels)
    write_json(job_dir / "stage5_formulas.json", formula_results)

    job = CanonicalJob(
        job_id=job_id,
        files=manifest["files"],
        metadata=metadata or JobMetadata(),
        line_items=merged_line_items,
        identity_checks=identity_checks,
    )

    out_path = job_dir / f"{job_id}_analysis.xlsx"
    stage6_excel.write_excel(job, formula_results, out_path)
    return out_path
