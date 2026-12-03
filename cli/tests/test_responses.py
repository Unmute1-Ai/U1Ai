from __future__ import annotations

import copy
import unittest
from unittest.mock import patch

from u1cli.responses import _response_text, _responses_tools, run_responses_agent


CHAT_TOOLS = [{
    "type": "function",
    "function": {
        "name": "read_file",
        "description": "Read a workspace file",
        "parameters": {
            "type": "object",
            "properties": {"path": {"type": "string"}},
            "required": ["path"],
        },
    },
}]


class FakeResponse:
    def __init__(self, payload, status_code=200):
        self._payload = payload
        self.status_code = status_code
        self.text = ""

    def raise_for_status(self):
        if self.status_code >= 400:
            import httpx
            request = httpx.Request("POST", "https://api.openai.com/v1/responses")
            response = httpx.Response(self.status_code, request=request, text=self.text)
            raise httpx.HTTPStatusError("bad status", request=request, response=response)

    def json(self):
        return self._payload


class FakeClient:
    def __init__(self, responses, calls):
        self.responses = iter(responses)
        self.calls = calls

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def post(self, url, headers, json):
        self.calls.append({"url": url, "headers": headers, "json": copy.deepcopy(json)})
        return next(self.responses)


class ResponsesHarnessTests(unittest.TestCase):
    def test_converts_chat_tool_schema_to_responses_format(self):
        tools = _responses_tools(CHAT_TOOLS)
        self.assertEqual(tools[0]["type"], "function")
        self.assertEqual(tools[0]["name"], "read_file")
        self.assertEqual(tools[0]["parameters"]["required"], ["path"])
        self.assertNotIn("function", tools[0])

    def test_extracts_assistant_text(self):
        response = {
            "output": [{
                "type": "message",
                "content": [{"type": "output_text", "text": "Implemented and verified."}],
            }]
        }
        self.assertEqual(_response_text(response), "Implemented and verified.")

    def test_executes_function_call_and_returns_tool_output(self):
        calls = []
        fake_responses = [
            FakeResponse({
                "id": "resp_1",
                "status": "completed",
                "output": [{
                    "type": "function_call",
                    "call_id": "call_1",
                    "name": "read_file",
                    "arguments": '{"path":"README.md"}',
                }],
            }),
            FakeResponse({
                "id": "resp_2",
                "status": "completed",
                "output": [{
                    "type": "message",
                    "content": [{"type": "output_text", "text": "Read complete."}],
                }],
            }),
        ]
        execute = []
        def execute_tool(name, args):
            execute.append((name, args))
            return "README contents"

        with patch("u1cli.responses.httpx.Client", return_value=FakeClient(fake_responses, calls)):
            answer, _ = run_responses_agent(
                base_url="https://api.openai.com/v1",
                api_key="test-key",
                model="gpt-test",
                instructions="Be safe.",
                task="Read README",
                chat_tools=CHAT_TOOLS,
                execute_tool=execute_tool,
            )

        self.assertEqual(answer, "Read complete.")
        self.assertEqual(execute, [("read_file", {"path": "README.md"})])
        self.assertEqual(calls[0]["url"], "https://api.openai.com/v1/responses")
        self.assertEqual(calls[0]["headers"]["Authorization"], "Bearer test-key")
        self.assertFalse(calls[0]["json"]["store"])
        followup_input = calls[1]["json"]["input"]
        self.assertEqual(followup_input[-1]["type"], "function_call_output")
        self.assertEqual(followup_input[-1]["output"], "README contents")
        self.assertNotIn("previous_response_id", calls[1]["json"])

    def test_keeps_conversation_in_caller_owned_memory(self):
        transcript = [{"role": "user", "content": "Earlier task"}]
        fake_responses = [FakeResponse({
            "id": "resp_3",
            "status": "completed",
            "output": [{
                "type": "message",
                "content": [{"type": "output_text", "text": "Done."}],
            }],
        })]
        calls = []
        with patch("u1cli.responses.httpx.Client", return_value=FakeClient(fake_responses, calls)):
            answer, _ = run_responses_agent(
                base_url="https://api.openai.com/v1/",
                api_key="",
                model="gpt-test",
                instructions="Be safe.",
                task="Continue",
                chat_tools=[],
                execute_tool=lambda name, args: "unused",
                conversation=transcript,
            )
        self.assertEqual(answer, "Done.")
        self.assertEqual(transcript[0]["content"], "Earlier task")
        self.assertEqual(transcript[1], {"role": "user", "content": "Continue"})
        self.assertTrue(any(item.get("type") == "message" for item in transcript[2:]))

    def test_invalid_tool_arguments_are_returned_as_tool_error(self):
        calls = []
        fake_responses = [
            FakeResponse({
                "id": "resp_4",
                "status": "completed",
                "output": [{
                    "type": "function_call",
                    "call_id": "call_bad",
                    "name": "read_file",
                    "arguments": "not-json",
                }],
            }),
            FakeResponse({
                "id": "resp_5",
                "status": "completed",
                "output": [{
                    "type": "message",
                    "content": [{"type": "output_text", "text": "Handled."}],
                }],
            }),
        ]
        with patch("u1cli.responses.httpx.Client", return_value=FakeClient(fake_responses, calls)):
            answer, _ = run_responses_agent(
                base_url="https://api.openai.com/v1",
                api_key="",
                model="gpt-test",
                instructions="Be safe.",
                task="Try tool",
                chat_tools=CHAT_TOOLS,
                execute_tool=lambda name, args: self.fail("Invalid args must not execute"),
            )
        self.assertEqual(answer, "Handled.")
        self.assertIn("ERROR: invalid tool arguments", calls[1]["json"]["input"][-1]["output"])


if __name__ == "__main__":
    unittest.main()
