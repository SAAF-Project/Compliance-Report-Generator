"""Provider for any OpenAI-compatible ``/chat/completions`` endpoint (standard library only)."""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.request

from saaf.core.llm.base import LLMError, LLMResponse, strict_json_loads
from saaf.core.llm.endpoint import validate_base_url

DEFAULT_OPENAI_BASE_URL = "https://api.openai.com/v1"

_THINK_BLOCK = re.compile(r"\A\s*<think>.*?</think>\s*", re.DOTALL | re.IGNORECASE)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Never follow redirects: urllib would forward the Authorization header."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401
        return None


class OpenAICompatibleClient:
    """OpenAI-style ``POST {base_url}/chat/completions`` over the standard library."""

    def __init__(
        self,
        api_key: str,
        model: str,
        timeout: float,
        base_url: str = "",
    ) -> None:
        self.api_key = api_key
        self.model = model
        self.timeout = timeout
        base = validate_base_url(base_url or DEFAULT_OPENAI_BASE_URL)
        # Accept either a base URL (…/v1) or the full endpoint URL
        self.url = base if base.endswith("/chat/completions") else base + "/chat/completions"
        self.endpoint = self.url
        self._opener = urllib.request.build_opener(_NoRedirect)

    def complete(self, system: str, user: str, max_tokens: int) -> LLMResponse:
        body = {
            "model": self.model,
            "max_tokens": max_tokens,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        }
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        request = urllib.request.Request(
            self.url, data=json.dumps(body).encode("utf-8"), headers=headers, method="POST"
        )

        try:
            with self._opener.open(request, timeout=self.timeout) as resp:
                payload = strict_json_loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            detail = e.read()[:300].decode("utf-8", errors="replace").strip()
            raise LLMError(
                f"HTTP {e.code} from {self.url}: {detail or e.reason}",
                status_code=e.code,
                retryable=e.code >= 500,
            ) from e
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            raise LLMError(f"Connection error to {self.url}: {e}", retryable=True) from e
        except (ValueError, UnicodeDecodeError) as e:
            raise LLMError(f"Endpoint returned a non-JSON response: {e}") from e

        if not isinstance(payload, dict):
            raise LLMError("Endpoint response must be an object")
        choices = payload.get("choices")
        if not isinstance(choices, list) or len(choices) != 1 or not isinstance(choices[0], dict):
            raise LLMError("Endpoint response must contain exactly one complete choice")
        choice = choices[0]
        if choice.get("finish_reason") != "stop":
            raise LLMError("Endpoint response did not complete normally")
        message = choice.get("message")
        if not isinstance(message, dict) or message.get("role") != "assistant":
            raise LLMError("Endpoint response must contain an assistant message")
        if message.get("refusal") not in (None, ""):
            raise LLMError("Endpoint response contains a refusal")
        calls = message.get("tool_calls")
        if calls is not None and (not isinstance(calls, list) or calls):
            raise LLMError("Endpoint response contains unsupported tool content")
        if message.get("function_call") is not None:
            raise LLMError("Endpoint response contains a function request")
        content = message.get("content")
        if not isinstance(content, str) or not content.strip():
            raise LLMError("Endpoint response must contain non-empty text")

        usage = payload.get("usage")
        if usage is None:
            usage = {}
        if not isinstance(usage, dict):
            raise LLMError("Endpoint usage metadata must be an object")
        # Preserve the documented leading reasoning envelope only. Never remove
        # tags embedded inside JSON data or discard extra text after the answer.
        text = _THINK_BLOCK.sub("", content, count=1).strip()
        if not text:
            raise LLMError("Endpoint response has no final answer after reasoning metadata")
        return LLMResponse(
            text=text,
            input_tokens=usage.get("prompt_tokens"),
            output_tokens=usage.get("completion_tokens"),
            stop_reason=choice.get("finish_reason"),
        )
