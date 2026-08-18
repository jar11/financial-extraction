"""STAGE 2 — Locator Agent (blueprint §2.4)."""
from __future__ import annotations

import json

from llm.router import call_llm_json, load_prompt
from schemas.models import DocumentBlock, Flag, LocatorOutput


def locate(file_entry: dict, blocks: list[DocumentBlock]) -> LocatorOutput:
    payload = [b.model_dump(by_alias=True) for b in blocks]
    user = load_prompt("locator.md") + "\n\nDOCUMENT BLOCKS:\n" + json.dumps(payload)

    result = call_llm_json(
        system=load_prompt("common_preamble.md"),
        user=user,
        schema_model=LocatorOutput,
    )
    if result is None:
        result = LocatorOutput(
            flags=[Flag(type="PARSER_FAILED", note="Locator agent failed after retries")]
        )
    result.file_id = file_entry["file_id"]
    return result
