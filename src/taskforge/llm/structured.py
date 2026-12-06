"""Structured JSON extraction and Pydantic validation repair helpers for LLM outputs."""

from __future__ import annotations

import json
import re
import typing as t

from pydantic import BaseModel, ValidationError

TModel = t.TypeVar("TModel", bound=BaseModel)

_FENCE_RE = re.compile(r"```(?:json|JSON)?\s*\n(.*?)```", re.DOTALL)
_THINK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)


def strip_reasoning_tags(raw_text: str) -> str:
    """Remove `<think>...</think>` reasoning traces emitted by DeepSeek-R1 / open reasoning models."""
    return _THINK_RE.sub("", raw_text).strip()


def extract_json_payload(raw_text: str) -> t.Any:
    """Extract a JSON object/array from raw LLM output (handling think tags, markdown fences, and prose)."""
    text = strip_reasoning_tags(raw_text)
    if not text:
        raise ValueError("Empty LLM response; expected JSON payload.")

    # Direct parse first
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass

    # Look inside fenced ```json ... ``` blocks
    for match in _FENCE_RE.finditer(text):
        candidate = match.group(1).strip()
        try:
            return json.loads(candidate)
        except json.JSONDecodeError:
            continue

    # Balanced outermost { ... } or [ ... ] scan
    for opener, closer in (("{", "}"), ("[", "]")):
        start = text.find(opener)
        end = text.rfind(closer)
        if start != -1 and end > start:
            candidate = text[start : end + 1]
            try:
                return json.loads(candidate)
            except json.JSONDecodeError:
                pass

    raise ValueError(f"Could not extract valid JSON from LLM response (len={len(text)}).")


def parse_structured_model[TModel: BaseModel](raw_text: str, schema: type[TModel]) -> TModel:
    """Parse raw text into a validated Pydantic model, raising ValueError on failure."""
    payload = extract_json_payload(raw_text)
    try:
        return schema.model_validate(payload)
    except ValidationError as exc:
        raise ValueError(f"Pydantic validation failed for {schema.__name__}: {exc}") from exc


def extract_python_code_block(raw_text: str) -> str:
    """Extract Python source code from a ```python fenced block or return raw code cleanly."""
    text = strip_reasoning_tags(raw_text)
    match = re.search(r"```(?:python|py)\s*\n(.*?)```", text, re.DOTALL)
    if match:
        return match.group(1).replace("\r\n", "\n").strip() + "\n"
    match_any = re.search(r"```\s*\n(.*?)```", text, re.DOTALL)
    if match_any:
        return match_any.group(1).replace("\r\n", "\n").strip() + "\n"
    return text.replace("\r\n", "\n").strip() + "\n"
