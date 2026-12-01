"""Complete-response boundaries using synthetic objects; never provider calls."""
from __future__ import annotations

import io
import json
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from anthropic.types import Message, RedactedThinkingBlock, TextBlock, ThinkingBlock, Usage

import sentinel_adapter as adapter
from saaf.core.agent import ComplianceAgent, ComplianceReportError
from saaf.core.audit_trail import AuditTrail
from saaf.core.llm import AnthropicClient, LLMError, LLMResponse, OpenAICompatibleClient
from saaf.core.mapper import FrameworkMatch, MappingResult
from tests.test_llm import _completion


def synthetic_agent(text, stop="end_turn", provider="anthropic"):
    agent = ComplianceAgent.__new__(ComplianceAgent)
    agent.config = SimpleNamespace(provider=provider, model="synthetic", max_tokens=100,
                                   max_retries=2, timeout_seconds=1)
    agent.client = SimpleNamespace(endpoint=None, complete=Mock(return_value=LLMResponse(
        text=text, stop_reason=stop, input_tokens=1, output_tokens=1)))
    agent.audit_trail = None
    return agent


class TestWholeReportResponse(unittest.TestCase):
    def test_non_objects_and_ambiguous_json_fail_with_typed_error(self):
        agent = synthetic_agent("")
        for raw in ("[]", "42", "null", '"text"', '{"x":1,"x":2}',
                    '{"x":NaN}', '{"x":Infinity}', '{"x":1e999}'):
            with self.subTest(raw=raw), self.assertRaises(ComplianceReportError) as ctx:
                agent._parse_and_validate(raw, adapter.trusted_input())
            self.assertEqual(ctx.exception.raw_response, raw)

    def test_whole_answer_is_required_without_salvage(self):
        raw = json.dumps(adapter.model_output())
        for wrapped in ("prefix " + raw, raw + " suffix", raw + " {}",
                        "```json\n" + raw + "\n``` suffix", "```json\n" + raw):
            with self.subTest(wrapped=wrapped[:20]), self.assertRaises(ComplianceReportError):
                synthetic_agent(wrapped).run(adapter.trusted_input())

    def test_complete_fences_and_normal_native_termination_remain_compatible(self):
        raw = json.dumps(adapter.model_output())
        for text in (raw, "```json\n" + raw + "\n```", "```\n" + raw + "\n```"):
            for provider, stop in (("anthropic", "end_turn"), ("openai", "stop")):
                with self.subTest(provider=provider, fenced=text.startswith("```")):
                    report, mapping = synthetic_agent(text, stop, provider).run(adapter.trusted_input())
                    self.assertEqual(len(report.framework_assessments), len(mapping.framework_matches))
                    self.assertEqual(report.audit_input, adapter.trusted_input())

    def test_nonfinal_model_results_are_not_retried_or_salvaged(self):
        raw = json.dumps(adapter.model_output())
        for stop in (None, "", "max_tokens", "length", "refusal", "tool_use", "stop"):
            agent = synthetic_agent(raw, stop)
            with self.subTest(stop=stop), self.assertRaises(ComplianceReportError):
                agent.run(adapter.trusted_input())
            self.assertEqual(agent.client.complete.call_count, 1)
        for text in (None, [], "", " \n"):
            with self.subTest(text=text), self.assertRaises(ComplianceReportError):
                synthetic_agent(text).run(adapter.trusted_input())

    def test_missing_or_duplicate_assessment_never_replaces_prior_audit_evidence(self):
        for defect in ("missing", "empty", "duplicate", "no_controls", "blank_rationale", "blank_control"):
            payload = adapter.model_output()
            if defect == "missing":
                payload["framework_assessments"].pop()
            elif defect == "empty":
                payload["framework_assessments"] = []
            elif defect == "duplicate":
                payload["framework_assessments"].append(deepcopy(payload["framework_assessments"][0]))
            elif defect == "no_controls":
                for assessment in payload["framework_assessments"]:
                    assessment["control_objectives"] = []
            elif defect == "blank_rationale":
                payload["framework_assessments"][0]["applicability_rationale"] = "  "
            else:
                payload["framework_assessments"][0]["control_objectives"][0]["description"] = "  "
            with tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "previous.json"
                path.write_bytes(b"previous reviewed evidence")
                agent = synthetic_agent(json.dumps(payload))
                agent.audit_trail = AuditTrail(directory)
                with self.subTest(defect=defect), self.assertRaises(ComplianceReportError):
                    agent.run(adapter.trusted_input())
                self.assertEqual(path.read_bytes(), b"previous reviewed evidence")
                self.assertEqual(list(Path(directory).iterdir()), [path])


class TestExplicitFrameworkContract(unittest.TestCase):
    def setUp(self):
        # This contract is deliberately independent of the mapper/fixture filler.
        self.mapping = MappingResult("synthetic", ["F_A", "F_B"], [
            FrameworkMatch("F_A", "First synthetic framework (AAA)", "", [], ""),
            FrameworkMatch("F_B", "Second synthetic framework (BBB)", "", [], ""),
        ], [])

    def report(self, names):
        payload = adapter.model_output()
        payload["mandatory_regulations"] = []
        payload["framework_assessments"] = [{
            "framework_name": name, "applicability_rationale": "Synthetic fixture",
            "control_objectives": [{
                "control_id": "SYN-01", "description": "Verify the synthetic review record",
                "requirement_source": "Synthetic procedure section 1",
                "testing_approach": "Inspect the synthetic reviewer and approval fields", "priority": "Low",
            }], "key_gaps": [], "risk_rating": "Low",
        } for name in names]
        return synthetic_agent("")._parse_and_validate(json.dumps(payload), adapter.trusted_input())

    def test_each_framework_once_and_supported_aliases_remain_compatible(self):
        for names in (["F_A", "F_B"], ["AAA", "Second synthetic framework (BBB)"],
                      ["first synthetic framework", "bbb"]):
            ComplianceAgent._check_grounding(self.report(names), self.mapping)

    def test_missing_duplicate_alias_and_unknown_frameworks_are_rejected(self):
        for names in ([], ["F_A"], ["F_A", "AAA", "F_B"], ["F_A", "F_B", "UNKNOWN"]):
            with self.subTest(names=names), self.assertRaises(ComplianceReportError) as ctx:
                ComplianceAgent._check_grounding(self.report(names), self.mapping, "ORIGINAL")
            self.assertEqual(ctx.exception.raw_response, "ORIGINAL")

    def test_contentless_assessments_cannot_satisfy_framework_coverage(self):
        for field, value in (("applicability_rationale", " "), ("control_objectives", [])):
            report = self.report(["F_A", "F_B"])
            setattr(report.framework_assessments[0], field, value)
            with self.subTest(field=field), self.assertRaises(ComplianceReportError):
                ComplianceAgent._check_grounding(report, self.mapping)
        for field in ("control_id", "description", "requirement_source", "testing_approach"):
            report = self.report(["F_A", "F_B"])
            setattr(report.framework_assessments[0].control_objectives[0], field, " \n")
            with self.subTest(field=field), self.assertRaises(ComplianceReportError):
                ComplianceAgent._check_grounding(report, self.mapping)

    def test_one_meaningful_control_with_no_reported_gaps_remains_compatible(self):
        report = self.report(["F_A", "F_B"])
        self.assertTrue(all(len(a.control_objectives) == 1 and a.key_gaps == [] for a in report.framework_assessments))
        ComplianceAgent._check_grounding(report, self.mapping)

    def test_shared_ambiguous_alias_cannot_be_assigned_to_the_first_framework(self):
        self.mapping.framework_matches[1].full_name = "Second synthetic framework (AAA)"
        with self.assertRaisesRegex(ComplianceReportError, "ambiguous"):
            ComplianceAgent._check_grounding(self.report(["AAA", "F_B"]), self.mapping)


class FakeStream:
    def __init__(self, final):
        self.final = final
    def __enter__(self):
        return self
    def __exit__(self, *args):
        return False
    def __iter__(self):
        return iter((SimpleNamespace(type="message_stop"),))
    def get_final_message(self):
        return self.final


def anthropic_response(blocks, stop="end_turn"):
    return SimpleNamespace(content=blocks, stop_reason=stop,
                           usage=SimpleNamespace(input_tokens=1, output_tokens=1))


def anthropic_client(final):
    client = AnthropicClient.__new__(AnthropicClient)
    client._anthropic = SimpleNamespace(APIStatusError=RuntimeError, APIConnectionError=ConnectionError)
    client.model = "synthetic"
    client.client = SimpleNamespace(messages=SimpleNamespace(stream=Mock(return_value=FakeStream(final))))
    return client


class TestAnthropicCompleteContent(unittest.TestCase):
    def test_real_sdk_blocks_are_joined_and_thinking_metadata_retained(self):
        final = Message(id="msg_synthetic", type="message", role="assistant", model="synthetic",
                        stop_reason="end_turn", usage=Usage(input_tokens=1, output_tokens=1), content=[
            ThinkingBlock(type="thinking", thinking="synthetic", signature="opaque"),
            RedactedThinkingBlock(type="redacted_thinking", data="opaque"),
            TextBlock(type="text", text='{"first":'), TextBlock(type="text", text='true}'),
        ])
        client = anthropic_client(final)
        response = client.complete("s", "u", 100)
        self.assertEqual(response.text, '{"first":true}')
        self.assertEqual(client.client.messages.stream.call_args.kwargs["thinking"], {"type": "adaptive"})

    def test_first_or_last_valid_block_cannot_hide_extra_text(self):
        raw = json.dumps(adapter.model_output())
        for texts in (("extra ", raw), (raw, " extra"), (raw, "{}")):
            final = anthropic_response([TextBlock(type="text", text=text) for text in texts])
            response = anthropic_client(final).complete("s", "u", 100)
            with self.assertRaises(ComplianceReportError):
                synthetic_agent(response.text).run(adapter.trusted_input())

    def test_incomplete_or_malformed_content_cannot_supply_a_report(self):
        good = TextBlock(type="text", text="{}")
        for bad in (SimpleNamespace(type="tool_use"), SimpleNamespace(text="ignored"),
                    SimpleNamespace(type="text", text=[]), SimpleNamespace(type="thinking", thinking="x"),
                    SimpleNamespace(type="redacted_thinking", data=None)):
            with self.subTest(block=bad), self.assertRaises(LLMError):
                anthropic_client(anthropic_response([good, bad])).complete("s", "u", 100)
        for stop in (None, "max_tokens", "tool_use", "refusal"):
            with self.subTest(stop=stop), self.assertRaises(LLMError):
                anthropic_client(anthropic_response([good], stop)).complete("s", "u", 100)


class TestOpenAICompleteContent(unittest.TestCase):
    def complete(self, payload):
        client = OpenAICompatibleClient("", "synthetic", 1, "http://localhost:1/v1")
        raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        client._opener = SimpleNamespace(open=Mock(return_value=io.BytesIO(raw)))
        return client.complete("s", "u", 100)

    def test_nonfinal_mixed_or_missing_answers_are_rejected(self):
        payloads = []
        for reason in (None, "length", "content_filter", "tool_calls"):
            item = _completion()
            item["choices"][0]["finish_reason"] = reason
            payloads.append(item)
        payloads.extend(_completion(content) for content in (None, [], {}, "", "  "))
        for field, value in (("refusal", "cannot answer"), ("tool_calls", [{"id":"synthetic"}]),
                             ("tool_calls", {}), ("function_call", {}),
                             ("function_call", {"name":"synthetic"}), ("role", "tool")):
            item = _completion()
            item["choices"][0]["message"][field] = value
            payloads.append(item)
        item = _completion()
        item["choices"].append(deepcopy(item["choices"][0]))
        payloads.append(item)
        payloads.extend([[], b'{"choices":[],"choices":[]}', _completion(usage=[])])
        # An empty list in usage is malformed, even though it is falsey.
        for item in payloads:
            with self.subTest(payload=item), self.assertRaises(LLMError):
                self.complete(item)

    def test_leading_thinking_only_does_not_remove_tags_inside_json_data(self):
        raw = '{"quoted":"<think>preserve this data</think>"}'
        self.assertEqual(self.complete(_completion(raw)).text, raw)
        self.assertEqual(self.complete(_completion("<think>metadata</think>" + raw)).text, raw)
        with self.assertRaises(LLMError):
            self.complete(_completion("<think>metadata only</think>"))
