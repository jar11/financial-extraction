"""Thin OpenRouter chat-completions client.

Two call paths:
  - call_model_on_text / call_model_and_parse_json_from_text (used by
    extract.py by default): sends pre-extracted document text as a plain
    text message. Text is produced locally by pdf_text.py, which falls back
    to Tesseract OCR per-page for scanned PDFs (e.g. two of the three
    Bulandi audit reports turned out to be scanned hardcopies, not
    native-text, despite looking clean). Works with any model, avoids
    OpenRouter's paid file-input plugin entirely.
  - call_model_on_pdf / call_model_and_parse_json (native PDF file input via
    OpenRouter's "file-parser" plugin): requires an OpenRouter balance of at
    least $0.50, so it's not the default — kept here in case a future model
    choice wants native PDF/vision reading instead of pre-OCR'd text.
"""
from __future__ import annotations

import base64
import json
import os
import re

import requests

OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
DEFAULT_MODEL = "google/gemini-2.5-flash"


def _pdf_to_data_uri(pdf_path: str) -> str:
    with open(pdf_path, "rb") as f:
        b64 = base64.b64encode(f.read()).decode("ascii")
    return f"data:application/pdf;base64,{b64}"


def extract_json_blob(text: str) -> str:
    """Strip markdown fences / stray prose and return the outermost {...}."""
    text = text.strip()
    text = re.sub(r"^```(?:json)?\s*", "", text)
    text = re.sub(r"\s*```$", "", text)
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1 or end < start:
        raise ValueError("No JSON object found in model output")
    return text[start : end + 1]


def call_model_on_pdf(
    pdf_path: str,
    prompt_text: str,
    model: str = DEFAULT_MODEL,
    api_key: str | None = None,
    repair_note: str | None = None,
    timeout: int = 300,
) -> str:
    """Send prompt_text + the PDF to the model, return the raw text response.

    If repair_note is given, it's appended to the prompt (used for the
    one-shot JSON-repair retry after a parse failure).
    """
    api_key = api_key or os.environ["OPENROUTER_API_KEY"]
    text = prompt_text
    if repair_note:
        text = f"{prompt_text}\n\nISSUE WITH YOUR PREVIOUS RESPONSE: {repair_note}\nReturn ONLY the corrected, complete JSON object, nothing else."

    body = {
        "model": model,
        "temperature": 0,
        "max_tokens": 8000,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": text},
                    {
                        "type": "file",
                        "file": {
                            "filename": os.path.basename(pdf_path),
                            "file_data": _pdf_to_data_uri(pdf_path),
                        },
                    },
                ],
            }
        ],
        "plugins": [{"id": "file-parser", "pdf": {"engine": "pdf-text"}}],
    }
    resp = requests.post(
        OPENROUTER_URL,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        data=json.dumps(body),
        timeout=timeout,
    )
    resp.raise_for_status()
    data = resp.json()
    if "choices" not in data:
        raise RuntimeError(f"OpenRouter error response: {data}")
    return data["choices"][0]["message"]["content"]


def call_model_and_parse_json(
    pdf_path: str,
    prompt_text: str,
    model: str = DEFAULT_MODEL,
    api_key: str | None = None,
) -> dict:
    """Call the model with native PDF file input, parse JSON, retry once with
    a repair note on failure. Requires an OpenRouter balance >= $0.50 (their
    file-input plugin minimum) — see call_model_and_parse_json_from_text for
    the free, text-only alternative used by default."""
    raw = call_model_on_pdf(pdf_path, prompt_text, model=model, api_key=api_key)
    try:
        return json.loads(extract_json_blob(raw))
    except (ValueError, json.JSONDecodeError) as e:
        raw_retry = call_model_on_pdf(
            pdf_path, prompt_text, model=model, api_key=api_key, repair_note=str(e)
        )
        return json.loads(extract_json_blob(raw_retry))


def call_model_on_text(
    document_text: str,
    prompt_text: str,
    model: str = DEFAULT_MODEL,
    api_key: str | None = None,
    repair_note: str | None = None,
    timeout: int = 300,
) -> str:
    """Send prompt_text + pre-extracted document text as a plain text message
    (no file/plugin content type) — avoids OpenRouter's paid file-input gate
    entirely, at standard per-token pricing for the chosen model."""
    api_key = api_key or os.environ["OPENROUTER_API_KEY"]
    text = prompt_text
    if repair_note:
        text = f"{prompt_text}\n\nISSUE WITH YOUR PREVIOUS RESPONSE: {repair_note}\nReturn ONLY the corrected, complete JSON object, nothing else."

    full_text = f"{text}\n\n--- DOCUMENT TEXT START ---\n{document_text}\n--- DOCUMENT TEXT END ---"

    body = {
        "model": model,
        "temperature": 0,
        "max_tokens": 8000,
        "messages": [{"role": "user", "content": full_text}],
    }
    resp = requests.post(
        OPENROUTER_URL,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        data=json.dumps(body),
        timeout=timeout,
    )
    resp.raise_for_status()
    data = resp.json()
    if "choices" not in data:
        raise RuntimeError(f"OpenRouter error response: {data}")
    return data["choices"][0]["message"]["content"]


def call_model_and_parse_json_from_text(
    document_text: str,
    prompt_text: str,
    model: str = DEFAULT_MODEL,
    api_key: str | None = None,
) -> dict:
    raw = call_model_on_text(document_text, prompt_text, model=model, api_key=api_key)
    try:
        return json.loads(extract_json_blob(raw))
    except (ValueError, json.JSONDecodeError) as e:
        raw_retry = call_model_on_text(
            document_text, prompt_text, model=model, api_key=api_key, repair_note=str(e)
        )
        return json.loads(extract_json_blob(raw_retry))
