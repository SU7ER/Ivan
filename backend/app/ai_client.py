from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

import requests

from app.config import get_settings


Complexity = Literal["default", "complex"]


class AIClientError(RuntimeError):
    pass


@dataclass
class AIResult:
    text: str
    model: str


def is_openai_configured() -> bool:
    return bool(get_settings().openai_api_key.strip())


def pick_model(complexity: Complexity = "default") -> str:
    settings = get_settings()
    if complexity == "complex":
        return settings.openai_model_complex
    return settings.openai_model_default


def _extract_content(payload: dict) -> str:
    # chat.completions format
    choices = payload.get("choices")
    if isinstance(choices, list) and choices:
        msg = choices[0].get("message", {})
        content = msg.get("content", "")
        if isinstance(content, str):
            return content.strip()
        if isinstance(content, list):
            parts: list[str] = []
            for chunk in content:
                if isinstance(chunk, dict):
                    txt = chunk.get("text") or chunk.get("content") or ""
                    if txt:
                        parts.append(str(txt))
            return "\n".join(parts).strip()

    # responses-like fallback
    if isinstance(payload.get("output_text"), str):
        return payload["output_text"].strip()

    output = payload.get("output")
    if isinstance(output, list):
        parts: list[str] = []
        for item in output:
            if not isinstance(item, dict):
                continue
            for chunk in item.get("content", []) or []:
                if isinstance(chunk, dict):
                    txt = chunk.get("text") or chunk.get("content") or ""
                    if txt:
                        parts.append(str(txt))
        if parts:
            return "\n".join(parts).strip()

    return ""


def complete_text(
    *,
    system_prompt: str,
    user_prompt: str,
    complexity: Complexity = "default",
) -> AIResult:
    settings = get_settings()
    api_key = settings.openai_api_key.strip()
    if not api_key:
        raise AIClientError("OPENAI_API_KEY is not configured")

    model = pick_model(complexity)
    url = f"{settings.openai_base_url}/chat/completions"
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "temperature": settings.openai_temperature,
    }
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }

    try:
        resp = requests.post(url, json=payload, headers=headers, timeout=settings.openai_timeout_sec)
    except Exception as exc:
        raise AIClientError(f"OpenAI request failed: {exc}") from exc

    if not resp.ok:
        detail = resp.text[:500]
        raise AIClientError(f"OpenAI API error {resp.status_code}: {detail}")

    data = resp.json()
    text = _extract_content(data)
    if not text:
        raise AIClientError("OpenAI returned empty content")
    return AIResult(text=text, model=model)

