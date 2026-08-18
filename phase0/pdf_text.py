"""Local, free PDF text extraction with page markers, so the model gets
page-number provenance without OpenRouter's paid file-input plugin.

Falls back to local Tesseract OCR (via pypdfium2 rasterization) for pages
with no embedded text layer — the Bulandi audit reports turned out to be
scanned hardcopies (spiral-bound, stamped, signed) despite looking clean,
while the in-house management PDF is native text."""
from __future__ import annotations

import pdfplumber
import pypdfium2 as pdfium
import pytesseract
from PIL import Image

OCR_DPI = 400


def _ocr_page(pdf_path: str, page_index: int) -> str:
    pdf = pdfium.PdfDocument(pdf_path)
    try:
        page = pdf[page_index]
        bitmap = page.render(scale=OCR_DPI / 72)
        image: Image.Image = bitmap.to_pil()
        # --psm 6 (uniform block) keeps label/number row order for financial
        # tables; the default automatic segmentation splits columns into
        # separate blocks and emits all labels before all numbers.
        return pytesseract.image_to_string(image, config="--psm 6")
    finally:
        pdf.close()


def extract_pdf_text(pdf_path: str) -> str:
    parts = []
    with pdfplumber.open(pdf_path) as pdf:
        for i, page in enumerate(pdf.pages, start=1):
            text = (page.extract_text() or "").strip()
            if not text:
                text = _ocr_page(pdf_path, i - 1).strip()
            parts.append(f"--- PAGE {i} ---\n{text}")
    return "\n\n".join(parts)
