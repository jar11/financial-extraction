"""Thin LLM access layer (blueprint §9 fallback strategy, JSON repair loop).

Every agent call goes through call_llm_json(): one call, parse JSON, validate
against a Pydantic schema; on failure, one repair retry with the validation
error appended; otherwise return None so the caller can flag PARSER_FAILED
and keep the pipeline moving instead of crashing on one bad page.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Optional, Type, TypeVar

import litellm
from dotenv import load_dotenv
from pydantic import BaseModel, ValidationError

load_dotenv()

DEFAULT_MODEL = os.environ.get("PIPELINE_LLM_MODEL", "openrouter/meta-llama/llama-3.3-70b-instruct")
PROMPTS_DIR = Path(__file__).resolve().parent.parent / "prompts"

T = TypeVar("T", bound=BaseModel)

_prompt_cache: dict[str, str] = {}


def load_prompt(name: str) -> str:
    if name not in _prompt_cache:
        _prompt_cache[name] = (PROMPTS_DIR / name).read_text()
    return _prompt_cache[name]


def _strip_fences(text: str) -> str:
    text = text.strip()
    text = re.sub(r"^```(json)?", "", text, flags=re.IGNORECASE).strip()
    text = re.sub(r"```$", "", text).strip()
    return text


def call_llm(system: str, user: str, model: Optional[str] = None, timeout: int = 60) -> str:
    response = litellm.completion(
        model=model or DEFAULT_MODEL,
        messages=[
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        temperature=0,
        timeout=timeout,
    )
    return response["choices"][0]["message"]["content"]


def call_llm_json(
    system: str,
    user: str,
    schema_model: Type[T],
    model: Optional[str] = None,
) -> Optional[T]:
    prompt_user = user
    last_error: Optional[Exception] = None
    for _attempt in range(2):
        try:
            raw = call_llm(system, prompt_user, model=model)
            data = json.loads(_strip_fences(raw))
            return schema_model.model_validate(data)
        except (json.JSONDecodeError, ValidationError) as exc:
            last_error = exc
            prompt_user = (
                f"{user}\n\nYour previous response failed validation with this error:\n{exc}\n"
                "Respond again with ONLY valid JSON matching the required schema — no prose, no fences."
            )
        except Exception as exc:  # noqa: BLE001 - network/provider errors, don't retry
            last_error = exc
            break
    print(f"[llm] PARSER_FAILED after retries: {last_error}")
    return None
