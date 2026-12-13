"""One pooled OpenAI-compatible client for the configured generation endpoint."""

from __future__ import annotations

from collections.abc import Iterator
from functools import lru_cache

from config import settings


class LLMNotConfigured(RuntimeError):
    """Raised when no DeepSeek API key is configured."""


def is_configured() -> bool:
    return bool(settings.DEEPSEEK_API_KEY.strip()) and settings.DEEPSEEK_API_KEY != "sk-your-key-here"


@lru_cache(maxsize=1)
def _client():
    if not is_configured():
        raise LLMNotConfigured("未检测到 DEEPSEEK_API_KEY，请在本地 .env 中配置。")
    from openai import OpenAI

    return OpenAI(
        api_key=settings.DEEPSEEK_API_KEY,
        base_url=settings.DEEPSEEK_BASE_URL,
        timeout=18.0,
        max_retries=0,
    )


def stream_turn(messages: list[dict], tools: list[dict]) -> Iterator[str | dict]:
    """Stream a normal reply or assemble the fragmented arguments of a tool call."""
    options = {}
    if settings.DEEPSEEK_OFFICIAL and settings.DEEPSEEK_MODEL == "deepseek-flash":
        options["extra_body"] = {"thinking": {"type": "disabled"}}
    calls = {}
    with _client().chat.completions.create(
        model=settings.DEEPSEEK_MODEL, messages=messages, tools=tools, stream=True,
        temperature=0.5, max_tokens=1200, **options,
    ) as stream:
        for chunk in stream:
            if not chunk.choices:
                continue
            delta = chunk.choices[0].delta
            if delta.content:
                yield delta.content
            for part in delta.tool_calls or ():
                call = calls.setdefault(part.index, {
                    "id": "", "type": "function", "function": {"name": "", "arguments": ""},
                })
                if part.id:
                    call["id"] = part.id
                if part.function:
                    call["function"]["name"] += part.function.name or ""
                    call["function"]["arguments"] += part.function.arguments or ""
    yield from calls.values()


def stream_chat(
    messages: list[dict],
    temperature: float = 0.2,
    max_tokens: int = 620,
) -> Iterator[str]:
    options = {}
    if settings.DEEPSEEK_OFFICIAL and settings.DEEPSEEK_MODEL == "deepseek-flash":
        options.update(
            extra_body={"thinking": {"type": "disabled"}},
            stream_options={"include_usage": True},
        )
    stream = _client().chat.completions.create(
        model=settings.DEEPSEEK_MODEL,
        messages=messages,
        temperature=temperature,
        max_tokens=max_tokens,
        stream=True,
        **options,
    )
    with stream:
        for chunk in stream:
            if chunk.choices and chunk.choices[0].delta.content:
                yield chunk.choices[0].delta.content


def chat(messages: list[dict], temperature: float = 0.2, max_tokens: int = 620) -> str:
    return "".join(stream_chat(messages, temperature=temperature, max_tokens=max_tokens))
