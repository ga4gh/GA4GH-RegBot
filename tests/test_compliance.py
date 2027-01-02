"""LLM response parsing through the production navigation-report retry loop."""

import json
import os
import unittest
from unittest import mock

import httpx
from openai import BadRequestError
from src.regbot.compliance import analyze_compliance, chat_followup_policy_qa

CHUNKS = [
    {
        "id": "policy_c1",
        "text": "Consent must be informed and voluntary.",
        "metadata": {"source": "policy.txt", "page": 0},
    }
]
VALID_RESPONSE = json.dumps(
    {
        "coverage": "partial",
        "recommendations": [
            {
                "text": "Consent must be informed and voluntary.",
                "evidence_chunk_ids": ["policy_c1"],
            }
        ],
    }
)
INVALID_RESPONSES = (
    '{"coverage": partial}',
    '```json\n{"coverage": partial}\n```',
    "[]",
    "null",
    "42",
    "true",
    '"not an object"',
    '[{"coverage": "complete"}]',
    "No JSON response is available.",
    "",
    None,
)
CONSENT = "Participants consent to genomic research."
# 4,000 words. Ollama's default context length of 4,096 tokens leaves 2,051 tokens of it.
LONG_CONSENT = " ".join([CONSENT] * 800)


def _response(content, prompt_tokens=None):
    return mock.Mock(
        choices=[mock.Mock(message=mock.Mock(content=content))],
        usage=mock.Mock(prompt_tokens=prompt_tokens),
    )


def _bad_request(message):
    request = httpx.Request("POST", "http://127.0.0.1:11434/v1/chat/completions")
    return BadRequestError(message, response=httpx.Response(400, request=request), body=None)


class TestComplianceResponseParsing(unittest.TestCase):
    def _analyze(self, contents, *, retries=1, chunks=None, consent=CONSENT, prompt_tokens=None):
        responses = [
            _response(content, prompt_tokens)
            if content is None or isinstance(content, str)
            else content
            for content in contents
        ]
        client = mock.Mock()
        completion = client.chat.completions.create
        completion.side_effect = responses
        with (
            mock.patch.dict(os.environ, {"REGBOT_LLM_PROVIDER": "openai"}),
            mock.patch("src.regbot.compliance.OpenAI", return_value=client),
        ):
            report = analyze_compliance(
                consent,
                CHUNKS if chunks is None else chunks,
                study_type="genomic_research",
                api_key="test-key",
                max_grounding_retries=retries,
            )
        return report, completion

    def test_invalid_response_can_be_corrected_within_retry_budget(self) -> None:
        for content in INVALID_RESPONSES:
            with self.subTest(content=content):
                report, completion = self._analyze([content, VALID_RESPONSE])
                self.assertEqual(completion.call_count, 2)
                self.assertEqual(report["grounding_attempts"], 2)
                self.assertTrue(report["grounding"]["ok"])
                self.assertFalse(report["needs_human_review"])
                self.assertEqual(report["recommendations"][0]["evidence_chunk_ids"], ["policy_c1"])
                correction = completion.call_args_list[1].kwargs["messages"][-1]["content"]
                self.assertIn("GROUNDING_FIX_REQUIRED", correction)
                self.assertIn("valid JSON object", correction)
                self.assertIn("Return the full JSON object again", correction)
                self.assertIn("policy_c1", correction)

    def test_repeated_invalid_responses_exhaust_retries_and_require_review(self) -> None:
        for content in INVALID_RESPONSES:
            with self.subTest(content=content):
                report, completion = self._analyze([content] * 3, retries=2)
                self.assertEqual(completion.call_count, 3)
                self.assertEqual(report["grounding_attempts"], 3)
                self.assertEqual(report["coverage"], "unknown")
                self.assertEqual(report["recommendations"], [])
                self.assertFalse(report["grounding"]["ok"])
                self.assertTrue(report["needs_human_review"])
                self.assertEqual(report["review_reason"], "grounding_failed")
                self.assertTrue(
                    any("valid JSON object" in issue for issue in report["grounding"]["issues"])
                )

    def test_zero_retries_makes_one_attempt(self) -> None:
        report, completion = self._analyze(['{"coverage": partial}'], retries=0)
        self.assertEqual(completion.call_count, 1)
        self.assertEqual(report["grounding_attempts"], 1)
        self.assertFalse(report["grounding"]["ok"])
        self.assertEqual(report["review_reason"], "grounding_failed")

    def test_valid_plain_and_fenced_objects_are_accepted_without_retry(self) -> None:
        for content in (VALID_RESPONSE, f"```json\n{VALID_RESPONSE}\n```"):
            with self.subTest(content=content):
                report, completion = self._analyze([content])
                self.assertEqual(completion.call_count, 1)
                self.assertEqual(report["grounding_attempts"], 1)
                self.assertEqual(report["coverage"], "partial")
                self.assertTrue(report["grounding"]["ok"])
                self.assertFalse(report["needs_human_review"])

    def test_report_retries_citation_to_excerpt_left_out_of_prompt(self) -> None:
        omitted = {"id": "policy_omitted", "text": "Consent must be informed. " * 550}
        invalid_response = VALID_RESPONSE.replace("policy_c1", "policy_omitted")
        report, completion = self._analyze(
            [invalid_response, VALID_RESPONSE], chunks=[*CHUNKS, omitted]
        )

        first_prompt = completion.call_args_list[0].kwargs["messages"][-1]["content"]
        self.assertIn("[chunk_id=policy_c1 ", first_prompt)
        self.assertNotIn("[chunk_id=policy_omitted ", first_prompt)
        self.assertEqual(completion.call_count, 2)
        self.assertTrue(report["grounding"]["ok"])
        self.assertEqual(report["grounding"]["allowed_chunk_count"], 1)
        self.assertEqual(report["recommendations"][0]["evidence_chunk_ids"], ["policy_c1"])

    def test_answer_to_a_cut_prompt_is_replaced_by_the_offline_report(self) -> None:
        report, completion = self._analyze(
            [VALID_RESPONSE], consent=LONG_CONSENT, prompt_tokens=2051
        )
        self.assertEqual(completion.call_count, 1)
        self.assertIn("LLM_CONTEXT_TOO_SMALL", report["notes"])
        self.assertIn("OLLAMA_CONTEXT_LENGTH", report["notes"])
        self.assertNotIn("model", report)
        self.assertNotIn(
            "Consent must be informed and voluntary.",
            [rec["text"] for rec in report["recommendations"]],
        )

    def test_cut_retry_prompt_is_noticed(self) -> None:
        unknown_id = VALID_RESPONSE.replace("policy_c1", "unknown")
        report, completion = self._analyze(
            [_response(unknown_id, 5700), _response(VALID_RESPONSE, 2051)], consent=LONG_CONSENT
        )
        self.assertEqual(completion.call_count, 2)
        self.assertIn("LLM_CONTEXT_TOO_SMALL", report["notes"])

    def test_answer_to_a_complete_long_prompt_is_kept(self) -> None:
        for prompt_tokens in (6200, None):
            with self.subTest(prompt_tokens=prompt_tokens):
                report, completion = self._analyze(
                    [VALID_RESPONSE], consent=LONG_CONSENT, prompt_tokens=prompt_tokens
                )
                self.assertEqual(completion.call_count, 1)
                self.assertIn("model", report)
                self.assertEqual(report["recommendations"][0]["evidence_chunk_ids"], ["policy_c1"])

    def test_rejected_oversized_prompt_uses_the_offline_report(self) -> None:
        for message in (
            "the prompt is longer than the context length currently available to the model",
            "This model's maximum context length is 4096 tokens.",
            "the request exceeds the available context size",
        ):
            with self.subTest(message=message):
                error = _bad_request(message)
                report, completion = self._analyze([error, error], consent=LONG_CONSENT)
                self.assertEqual(completion.call_count, 2)
                self.assertIn("LLM_CONTEXT_TOO_SMALL", report["notes"])

    def test_other_rejected_requests_are_raised(self) -> None:
        error = _bad_request("unknown parameter")
        with self.assertRaises(BadRequestError):
            self._analyze([error, error])

    def _chat(self, answers, turns):
        client = mock.Mock()
        client.chat.completions.create.side_effect = answers
        with (
            mock.patch.dict(os.environ, {"REGBOT_LLM_PROVIDER": "openai"}),
            mock.patch("src.regbot.compliance.OpenAI", return_value=client),
        ):
            return chat_followup_policy_qa(CHUNKS, LONG_CONSENT, turns, api_key="test-key")

    def test_chat_does_not_answer_from_a_cut_prompt(self) -> None:
        question = [{"role": "user", "content": "What applies?"}]
        for answer in (_response("Anything goes.", 2051), _bad_request("maximum context length")):
            with self.subTest(answer=answer):
                reply = self._chat([answer], question)
                self.assertIn("LLM_CONTEXT_TOO_SMALL", reply)
                self.assertNotIn("Anything goes.", reply)

    def test_chat_checks_the_prompt_of_the_corrected_answer(self) -> None:
        answers = [
            _response("See [chunk_id=unknown].", 5700),
            _response("Anything goes [chunk_id=policy_c1].", 2051),
        ]
        reply = self._chat(answers, [{"role": "user", "content": "What applies?"}])
        self.assertIn("LLM_CONTEXT_TOO_SMALL", reply)
        self.assertNotIn("Anything goes", reply)

    def test_chat_may_lose_earlier_turns(self) -> None:
        turns = [
            {"role": "user", "content": "An earlier question. " * 1000},
            {"role": "assistant", "content": "An earlier answer."},
            {"role": "user", "content": "What applies?"},
        ]
        reply = self._chat([_response("See [chunk_id=policy_c1].", 5700)], turns)
        self.assertEqual(reply, "See [chunk_id=policy_c1].")

    def test_chat_rejects_persistent_citation_to_omitted_excerpt(self) -> None:
        omitted = {"id": "policy_omitted", "text": "Consent must be informed. " * 550}
        invalid = mock.Mock(message=mock.Mock(content="See [chunk_id=policy_omitted]."))
        client = mock.Mock()
        completion = client.chat.completions.create
        completion.return_value = mock.Mock(choices=[invalid])

        with (
            mock.patch.dict(os.environ, {"REGBOT_LLM_PROVIDER": "openai"}),
            mock.patch("src.regbot.compliance.OpenAI", return_value=client),
        ):
            reply = chat_followup_policy_qa(
                [*CHUNKS, omitted],
                "Participants consent to genomic research.",
                [{"role": "user", "content": "What applies?"}],
                api_key="test-key",
            )

        self.assertIn("CHAT_CITATION_GROUNDING_FAILED", reply)
        self.assertNotIn("policy_omitted", reply)
        self.assertEqual(completion.call_count, 2)


if __name__ == "__main__":
    unittest.main()
