"""The model behind Genie, behind a small interface so tests can script it.

Real calls go to the Anthropic API with the official SDK. The model is a setting
(GENIE_MODEL, default Claude Haiku 5.5: D-019). Every call streams, so text reaches
the user as it is written, and returns the whole reply at the end.
"""

from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Protocol

import anthropic

from app.config import settings

MAX_TOKENS = 4096        # room for the model's thinking plus a chat reply
REQUEST_TIMEOUT_S = 15.0
MAX_RETRIES = 1          # the SDK retries 429/5xx/timeouts itself; one retry fits the turn budget

# USD per million tokens: input, output, cache read, cache write (5-minute cache).
PRICES = {
    "claude-haiku-5-5": (0.10, 0.50, 0.01, 0.125),
    "claude-sonnet-5-5": (2.00, 10.00, 0.10, 2.50),
    "claude-opus-5-5": (4.00, 20.00, 0.20, 5.00),
}


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0

    def add(self, other: "Usage") -> None:
        self.input_tokens += other.input_tokens
        self.output_tokens += other.output_tokens
        self.cache_read_tokens += other.cache_read_tokens
        self.cache_write_tokens += other.cache_write_tokens

    def cost_usd(self, model: str) -> float | None:
        price = PRICES.get(model)
        if price is None:
            return None
        tokens = (self.input_tokens, self.output_tokens, self.cache_read_tokens, self.cache_write_tokens)
        return round(sum(t * p for t, p in zip(tokens, price)) / 1_000_000, 6)


@dataclass
class Reply:
    content: list[dict]          # content blocks, stored and sent back unchanged
    stop_reason: str
    model: str
    usage: Usage = field(default_factory=Usage)


class LLM(Protocol):
    model: str

    def stream(self, *, system: str, tools: list[dict], messages: list[dict],
               allow_tools: bool) -> AsyncIterator[str | Reply]:
        """Yields text pieces as they arrive, then one Reply."""


class AnthropicLLM:
    def __init__(self, api_key: str, model: str, effort: str):
        self.model = model
        self.effort = effort
        self.client = anthropic.AsyncAnthropic(api_key=api_key, timeout=REQUEST_TIMEOUT_S,
                                               max_retries=MAX_RETRIES)

    async def stream(self, *, system, tools, messages, allow_tools):
        async with self.client.messages.stream(
            model=self.model,
            max_tokens=MAX_TOKENS,
            system=system,
            tools=tools,
            # "none" keeps the tools in the request (so the cached prefix still matches)
            # but makes the model answer in text: used when the tool-call limit is reached.
            tool_choice={"type": "auto" if allow_tools else "none"},
            messages=messages,
            output_config={"effort": self.effort},
            # Caches the longest stable prefix (tools, system prompt, earlier turns):
            # each later call in a conversation reads it at a tenth of the price.
            cache_control={"type": "ephemeral"},
        ) as stream:
            async for event in stream:
                if event.type == "text":
                    yield event.text
            final = await stream.get_final_message()
        u = final.usage
        yield Reply(
            content=[block.to_dict(mode="json") for block in final.content],
            stop_reason=final.stop_reason or "end_turn",
            model=final.model,
            usage=Usage(u.input_tokens or 0, u.output_tokens or 0,
                        u.cache_read_input_tokens or 0, u.cache_creation_input_tokens or 0),
        )


_llm: AnthropicLLM | None = None


def get_llm() -> LLM | None:
    """FastAPI dependency. None when no API key is configured (Genie answers 503)."""
    global _llm
    if not settings.anthropic_api_key:
        return None
    if _llm is None or _llm.model != settings.genie_model:
        _llm = AnthropicLLM(settings.anthropic_api_key, settings.genie_model, settings.genie_effort)
    return _llm
