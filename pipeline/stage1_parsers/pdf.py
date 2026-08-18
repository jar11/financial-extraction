"""STAGE 1 — PDF Parser Agent for native-text and scanned pages (blueprint
§2.1, §2.2). Scanned pages are rasterized and run through Tesseract OCR;
the resulting raw text is fed through the same LLM table-reconstruction
prompt as native pages, with no pre-extracted raw_tables (OCR gives plain
text, not table structure) and the block marked `ocr=True` so downstream
confidence scoring can discount it (blueprint §4).
"""
from __future__ import annotations

import json

import pdfplumber
import pytesseract

from llm.router import call_llm_json, load_prompt
from schemas.models import DocumentBlock

OCR_RESOLUTION = 300


def parse_pdf(file_entry: dict) -> list[DocumentBlock]:
    blocks: list[DocumentBlock] = []
    classifications = file_entry.get("page_classification", [])

    with pdfplumber.open(file_entry["path"]) as pdf:
        for index, page in enumerate(pdf.pages):
            page_num = index + 1
            is_scanned = index < len(classifications) and classifications[index] != "native"

            if is_scanned:
                image = page.to_image(resolution=OCR_RESOLUTION).original
                # --psm 6 (uniform block) keeps label/number row order for financial
                # tables; the default automatic segmentation splits columns into
                # separate blocks and emits all labels before all numbers.
                text = pytesseract.image_to_string(image, config="--psm 6")
                raw_tables = []
            else:
                text = page.extract_text() or ""
                raw_tables = page.extract_tables() or []

            payload = {"page": page_num, "raw_text": text, "raw_tables": raw_tables}

            block = call_llm_json(
                system=load_prompt("common_preamble.md"),
                user=load_prompt("pdf_parser.md") + "\n\nPAGE DATA:\n" + json.dumps(payload),
                schema_model=DocumentBlock,
            )
            if block is None:
                continue  # PARSER_FAILED — skip this page, don't crash the job

            block.file_id = file_entry["file_id"]
            block.page = page_num
            block.ocr = is_scanned
            blocks.append(block)

    return blocks
