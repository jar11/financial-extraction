"""STAGE 0 — deterministic ingestion, no LLM (blueprint §1).

Skeleton scope: detects file type by magic bytes and classifies PDF pages as
native-text vs scanned. Excel/image/OCR routes are stubbed for a later pass
(see README "Extending the skeleton").
"""
from __future__ import annotations

import hashlib
from pathlib import Path

import pdfplumber

from .jobstore import write_json

NATIVE_TEXT_MIN_CHARS = 20


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(8192), b""):
            digest.update(chunk)
    return digest.hexdigest()


def detect_file_type(path: Path) -> str:
    with open(path, "rb") as f:
        head = f.read(8)
    if head.startswith(b"%PDF"):
        return "pdf"
    if head.startswith(b"PK\x03\x04") and path.suffix.lower() in (".xlsx", ".xls"):
        return "excel"
    if head.startswith(b"\x89PNG") or head[:2] == b"\xff\xd8":
        return "image"
    raise ValueError(f"Unsupported or unrecognized file type: {path}")


def classify_pdf_pages(path: Path) -> list[str]:
    classifications = []
    with pdfplumber.open(path) as pdf:
        for page in pdf.pages:
            text = page.extract_text() or ""
            classifications.append("native" if len(text.strip()) >= NATIVE_TEXT_MIN_CHARS else "scanned")
    return classifications


def ingest(file_paths: list[str], job_dir: Path) -> dict:
    files = []
    seen_hashes: set[str] = set()
    for raw_path in file_paths:
        path = Path(raw_path)
        file_hash = sha256_of(path)
        if file_hash in seen_hashes:
            continue  # dedupe by content hash
        seen_hashes.add(file_hash)

        file_type = detect_file_type(path)
        entry = {
            "file_id": f"f{len(files) + 1}",
            "name": path.name,
            "path": str(path),
            "sha256": file_hash,
            "type": file_type,
        }
        if file_type == "pdf":
            entry["page_classification"] = classify_pdf_pages(path)
        files.append(entry)

    manifest = {"job_id": job_dir.name, "files": files}
    write_json(job_dir / "stage_0.json", manifest)
    return manifest
