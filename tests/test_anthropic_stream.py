"""Exercise the native Anthropic SDK and CRG with synthetic HTTP events."""
from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

import anthropic
import httpx2
from rich.console import Console

import cli
import sentinel_adapter
from saaf.core.llm import AnthropicClient, LLMError

_BASE_URL = "https://sdk-test.invalid"


def _event(kind, **fields):
    data = json.dumps({"type": kind, **fields})
    return f"event: {kind}\ndata: {data}\n\n"


def _stream(text_blocks, *, terminal=True, stop_reason="end_turn"):
    events = [_event("message_start", message={
        "id": "msg_synthetic",
        "type": "message",
        "role": "assistant",
        "model": "claude-synthetic-test",
        "content": [],
        "stop_reason": None,
        "stop_sequence": None,
        "usage": {"input_tokens": 13, "output_tokens": 0},
    })]
    for index, text in enumerate(text_blocks):
        events.extend([
            _event("content_block_start", index=index, content_block={"type": "text", "text": ""}),
            _event("content_block_delta", index=index, delta={"type": "text_delta", "text": text}),
            _event("content_block_stop", index=index),
        ])
    events.append(_event("message_delta", delta={
        "stop_reason": stop_reason, "stop_sequence": None,
    }, usage={"output_tokens": 7}))
    if terminal:
        events.append(_event("message_stop"))
    return "".join(events).encode()


class TestAnthropicStream(unittest.TestCase):
    @contextmanager
    def _transport(self, stream):
        requests = []

        def respond(request):
            requests.append(request)
            self.assertEqual(request.method, "POST")
            self.assertEqual(str(request.url), f"{_BASE_URL}/v1/messages")
            self.assertIs(json.loads(request.content)["stream"], True)
            return httpx2.Response(200, headers={"content-type": "text/event-stream"}, content=stream)

        sdk = anthropic.Anthropic
        with httpx2.Client(transport=httpx2.MockTransport(respond), trust_env=False) as http:
            with patch.object(anthropic, "Anthropic", side_effect=lambda **kwargs: sdk(
                **kwargs, http_client=http, max_retries=0,
            )) as factory:
                try:
                    yield
                finally:
                    factory.assert_called_once()
                    self.assertEqual(len(requests), 1)

    def _complete(self, stream):
        with self._transport(stream):
            client = AnthropicClient("synthetic-key", "claude-synthetic-test", 2, _BASE_URL)
            return client.complete("synthetic system", "synthetic input", 100)

    def test_terminal_stream_keeps_all_text_and_usage(self):
        result = self._complete(_stream(['{"synthetic":', 'true}']))
        self.assertEqual(result.text, '{"synthetic":true}')
        self.assertEqual((result.input_tokens, result.output_tokens, result.stop_reason), (13, 7, "end_turn"))

    def test_missing_terminal_event_is_non_retryable(self):
        for stream in (_stream(["{}"], terminal=False), b""):
            with self.subTest(empty=not stream):
                with self.assertRaisesRegex(LLMError, "missing message_stop") as error:
                    self._complete(stream)
                self.assertFalse(error.exception.retryable)

    def test_terminal_event_does_not_override_unsuccessful_stop_reason(self):
        for reason in ("max_tokens", "tool_use", "refusal"):
            with self.subTest(reason=reason):
                with self.assertRaisesRegex(LLMError, "^Anthropic response did not complete normally$") as error:
                    self._complete(_stream(["{}"], stop_reason=reason))
                self.assertFalse(error.exception.retryable)

    def test_cli_writes_report_only_after_terminal_event(self):
        audit_input = sentinel_adapter.trusted_input()
        text = json.dumps(sentinel_adapter.model_output(audit_input))
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "report.json"
            audit_dir = Path(directory) / "audit"
            args = [
                "saaf", "--provider", "anthropic", "--model", "claude-synthetic-test",
                "--base-url", _BASE_URL, "--company", audit_input.company_name,
                "--industry", audit_input.industry, "--country", audit_input.country,
                "--listed-status", audit_input.listed_status, "--audit-topic", audit_input.audit_topic,
                "--yes", "--output", "json", "--output-file", str(output), "--audit-trail-dir", str(audit_dir),
            ]

            def run(terminal):
                err = io.StringIO()
                with (
                    self._transport(_stream([text], terminal=terminal)),
                    patch.dict(os.environ, {
                        "SAAF_BASE_URL": _BASE_URL,
                        "SAAF_ENDPOINT_API_KEY": "synthetic-key",
                    }, clear=True),
                    patch.object(sys, "argv", args),
                    patch.object(cli, "console", Console(file=io.StringIO())),
                    patch.object(cli, "err_console", Console(file=err, width=120)),
                ):
                    return cli.main(), err.getvalue()

            failed, error_text = run(False)
            self.assertEqual(failed, 1)
            self.assertIn("missing message_stop", error_text)
            self.assertFalse(output.exists())
            self.assertEqual(list(audit_dir.glob("*.json")), [])

            succeeded, error_text = run(True)
            self.assertEqual(succeeded, 0, error_text)
            prior_report = output.read_bytes()
            report = json.loads(prior_report)
            self.assertEqual(report["audit_input"], audit_input.model_dump())
            prior_records = {file.name: file.read_bytes() for file in audit_dir.glob("*.json")}
            self.assertEqual(list(prior_records), [f"{report['report_id']}.json"])
            self.assertEqual(json.loads(next(iter(prior_records.values())))["call"]["stop_reason"], "end_turn")

            failed_again, error_text = run(False)
            self.assertEqual(failed_again, 1)
            self.assertIn("missing message_stop", error_text)
            self.assertEqual(output.read_bytes(), prior_report)
            self.assertEqual({file.name: file.read_bytes() for file in audit_dir.glob("*.json")}, prior_records)
