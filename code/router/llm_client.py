"""Shared retry/timeout wrapper for one-shot Claude calls. Used by both
reasoner.py (T3 routing judgment, text-only) and media.py (image enrichment,
vision) so retry semantics -- what's retriable, backoff, refusal handling --
can't drift between the two call sites.
"""
from __future__ import annotations

import time

import anthropic

RETRIABLE_EXCEPTIONS = (
    anthropic.RateLimitError,
    anthropic.APIConnectionError,
    anthropic.InternalServerError,
)


def call_model(
    client: anthropic.Anthropic,
    *,
    model: str,
    system: str,
    messages: list[dict],
    max_tokens: int,
    timeout_seconds: float,
    max_retries: int,
) -> tuple[str | None, str | None]:
    """Returns (text, error). text is None iff the call ultimately failed, was
    refused, or returned no text -- error explains why in that case."""
    last_error: str | None = None
    for attempt in range(max_retries + 1):
        try:
            response = client.with_options(timeout=timeout_seconds).messages.create(
                model=model,
                max_tokens=max_tokens,
                temperature=0,
                system=system,
                messages=messages,
            )
        except RETRIABLE_EXCEPTIONS as exc:
            last_error = str(exc)
            time.sleep(min(2**attempt, 8))
            continue
        except anthropic.APIError as exc:
            return None, str(exc)

        if response.stop_reason == "refusal":
            return None, "model refused to respond"

        text_blocks = [block.text for block in response.content if block.type == "text"]
        if not text_blocks:
            return None, "empty response"
        return "".join(text_blocks), None

    return None, last_error or "exhausted retries"
