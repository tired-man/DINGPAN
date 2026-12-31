"""OpenAI SDK dual-model router with strictly isolated LLM_PROXY_URL.

Compatible with Gemini OpenAI Endpoint, DeepSeek, and any OpenAI-compatible API.
- `fast` route (`LLM_FAST_MODEL`): news cleaning/tagging & screenshot watchlist vision.
- `reasoning` route (`LLM_REASONING_MODEL`): multi-dimensional stock trend & 9:26 briefing.
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any

import httpx

from app.config import get_settings

logger = logging.getLogger("dingpan.ai.client")


def _build_httpx_client() -> httpx.Client:
    """Create an httpx client honoring ONLY LLM_PROXY_URL (never ambient DATA_PROXY_URL)."""
    proxy = get_settings().llm_proxy_url.strip() or None
    return httpx.Client(proxy=proxy, timeout=45.0, trust_env=False)


def get_fast_client() -> tuple[Any | None, str]:
    settings = get_settings()
    api_key = settings.effective_fast_api_key
    if not api_key:
        return None, settings.llm_fast_model
    from openai import OpenAI

    client = OpenAI(
        api_key=api_key,
        base_url=settings.effective_fast_base_url,
        http_client=_build_httpx_client(),
        max_retries=2,
    )
    return client, settings.llm_fast_model


def get_reasoning_client() -> tuple[Any | None, str]:
    settings = get_settings()
    api_key = settings.llm_api_key.strip()
    if not api_key:
        return None, settings.llm_reasoning_model
    from openai import OpenAI

    client = OpenAI(
        api_key=api_key,
        base_url=settings.llm_base_url.strip(),
        http_client=_build_httpx_client(),
        max_retries=2,
    )
    return client, settings.llm_reasoning_model


def extract_json_object(text: str) -> Any:
    """Extract JSON object or array from raw LLM text (handles markdown code fences)."""
    raw = (text or "").strip()
    if not raw:
        raise ValueError("Empty LLM response")

    # Strip ```json ... ``` fences if present
    fence = re.search(r"```(?:json)?\s*([\s\S]*?)```", raw, re.IGNORECASE)
    if fence:
        raw = fence.group(1).strip()

    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        # Fallback: locate outermost { ... } or [ ... ]
        start_obj = raw.find("{")
        start_arr = raw.find("[")
        starts = [i for i in (start_obj, start_arr) if i != -1]
        if not starts:
            raise
        start = min(starts)
        end = raw.rfind("}" if raw[start] == "{" else "]")
        if end == -1:
            raise
        return json.loads(raw[start : end + 1])


def chat_json_with_retry(
    route: str,
    system_prompt: str,
    user_content: Any,
    temperature: float = 0.25,
    retries: int = 2,
) -> dict[str, Any] | list[Any] | None:
    """Call OpenAI-compatible chat completion on `fast` or `reasoning` route and parse JSON."""
    client, model = get_fast_client() if route == "fast" else get_reasoning_client()
    if client is None:
        return None

    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_content},
    ]

    last_err: Exception | None = None
    for attempt in range(retries + 1):
        try:
            kwargs: dict[str, Any] = {
                "model": model,
                "messages": messages,
                "temperature": temperature,
            }
            # Only pass json_object hint when user_content is plain text (some vision endpoints omit it)
            if isinstance(user_content, str):
                kwargs["response_format"] = {"type": "json_object"}
            resp = client.chat.completions.create(**kwargs)
            content = resp.choices[0].message.content or ""
            return extract_json_object(content)
        except Exception as exc:
            last_err = exc
            logger.warning("LLM route=%s model=%s attempt=%d failed: %s", route, model, attempt + 1, exc)
            # Retry once without response_format in case provider rejects it
            if attempt == 0 and isinstance(user_content, str):
                try:
                    resp = client.chat.completions.create(
                        model=model,
                        messages=messages,
                        temperature=temperature,
                    )
                    content = resp.choices[0].message.content or ""
                    return extract_json_object(content)
                except Exception as inner_exc:
                    last_err = inner_exc
    logger.error("LLM route=%s exhausted retries: %s", route, last_err)
    return None
