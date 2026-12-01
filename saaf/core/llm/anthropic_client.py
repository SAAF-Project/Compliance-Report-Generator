"""Native Anthropic Messages API provider (the default)."""

from __future__ import annotations

import logging
import os

from saaf.core.llm.base import LLMError, LLMResponse

log = logging.getLogger("saaf.llm")


def validate_custom_anthropic_credentials(base_url: str) -> None:
    if base_url and (os.environ.get("ANTHROPIC_AUTH_TOKEN") or os.environ.get("ANTHROPIC_CUSTOM_HEADERS")):
        raise ValueError(
            "Unset ANTHROPIC_AUTH_TOKEN and ANTHROPIC_CUSTOM_HEADERS for a custom Anthropic endpoint."
        )


class AnthropicClient:
    """Native Anthropic Messages API, streamed, with adaptive thinking."""

    def __init__(
        self,
        api_key: str,
        model: str,
        timeout: float,
        base_url: str = "",
    ) -> None:
        validate_custom_anthropic_credentials(base_url)
        import anthropic  # lazy: only needed for this provider

        self._anthropic = anthropic
        self.model = model
        # The SDK reads ANTHROPIC_BASE_URL when the base URL is omitted.
        # Keep the destination used to resolve credentials explicit.
        self.client = anthropic.Anthropic(
            api_key=api_key, timeout=timeout, base_url=base_url or "https://api.anthropic.com",
        )
        self.endpoint = str(self.client.base_url)

    def complete(self, system: str, user: str, max_tokens: int) -> LLMResponse:
        anthropic = self._anthropic
        try:
            with self.client.messages.stream(
                model=self.model,
                max_tokens=max_tokens,
                thinking={"type": "adaptive"},
                system=system,
                messages=[{"role": "user", "content": user}],
            ) as stream:
                saw_message_stop = False
                for event in stream:
                    if event.type == "message_stop":
                        saw_message_stop = True
                # The SDK can return an accumulated snapshot even after an early EOF.
                if not saw_message_stop:
                    raise LLMError("Anthropic response did not complete normally (missing message_stop)")
                final = stream.get_final_message()
        except anthropic.APIStatusError as e:
            raise LLMError(
                f"{e.message}", status_code=e.status_code, retryable=e.status_code >= 500
            ) from e
        except anthropic.APIConnectionError as e:
            raise LLMError(f"Connection error: {e}", retryable=True) from e

        if getattr(final, "stop_reason", None) != "end_turn":
            raise LLMError("Anthropic response did not complete normally")
        if not isinstance(getattr(final, "content", None), list) or not final.content:
            raise LLMError("Anthropic response has no complete content")
        text_blocks = []
        thinking_chars = 0
        for block in final.content:
            kind = getattr(block, "type", None)
            if kind == "text" and isinstance(getattr(block, "text", None), str):
                text_blocks.append(block.text)
            elif kind == "thinking" and isinstance(getattr(block, "thinking", None), str) and isinstance(getattr(block, "signature", None), str):
                thinking_chars += len(block.thinking)
            elif kind == "redacted_thinking" and isinstance(getattr(block, "data", None), str):
                continue  # Opaque provider metadata, never part of report text.
            else:
                raise LLMError("Anthropic response contains unsupported or malformed content")
        text = "".join(text_blocks)
        if not text.strip():
            raise LLMError("Anthropic response has no complete text")
        if thinking_chars:
            log.debug("Thinking block: ~%d chars", thinking_chars)
        return LLMResponse(
            text=text,
            input_tokens=final.usage.input_tokens,
            output_tokens=final.usage.output_tokens,
            stop_reason=final.stop_reason,
        )
