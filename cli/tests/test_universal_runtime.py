from __future__ import annotations

import json
import tempfile
import unittest
from dataclasses import asdict
from types import SimpleNamespace

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from pathlib import Path

import httpx

from u1cli.authorization import AuthorizationDecision
from u1cli.contract import (
    AgentMessage,
    AgentTurnRequest,
    AgentTurnResult,
    ProviderRegistry,
    ToolSpec,
)
from u1cli.providers.anthropic import AnthropicMessagesAdapter
from u1cli.providers.gemini import GeminiAdapter
from u1cli.providers.openai_compatible import OpenAICompatibleAdapter
from u1cli.runtime import AgentRuntime
from u1cli.sentinel import SentinelV37Authorizer, _canonical_digest
from u1cli.state_store import StateStore


class AllowAuthorizer:
    def authorize(self, **kwargs):
        return AuthorizationDecision(True, "approved by test policy", "test-allow")


class ExplodingAuthorizer:
    def authorize(self, **kwargs):
        raise RuntimeError("policy offline")


class FakeAdapter:
    provider_id = "fake"

    def __init__(self):
        self.result = None
        self.request = None

    def run_turn(self, request, execute_tool):
        self.request = request
        self.result = execute_tool("write_note", {"text": "hello"})
        return AgentTurnResult(text=self.result)


def request(provider="fake"):
    return AgentTurnRequest(
        provider=provider,
        model="test-model",
        system_prompt="U1 rules",
        messages=(AgentMessage("user", "Do the task"),),
        tools=(ToolSpec("write_note", "Write a note", {
            "type": "object",
            "properties": {"text": {"type": "string"}},
            "required": ["text"],
        }),),
    )


class RuntimeAuthorizationTests(unittest.TestCase):
    def setUp(self):
        self.adapter = FakeAdapter()
        registry = ProviderRegistry()
        registry.register(self.adapter)
        self.registry = registry
        self.calls = []

    def handler(self, args):
        self.calls.append(args)
        return {"saved": args["text"]}

    def test_missing_authorizer_denies_and_never_calls_handler(self):
        runtime = AgentRuntime(providers=self.registry)
        result = runtime.run_turn(
            principal_id="user-1",
            request=request(),
            tool_handlers={"write_note": self.handler},
        )
        self.assertIn("DENIED", result.text)
        self.assertEqual(self.calls, [])

    def test_explicit_host_authorization_allows_registered_handler(self):
        runtime = AgentRuntime(providers=self.registry, authorizer=AllowAuthorizer())
        result = runtime.run_turn(
            principal_id="user-1",
            request=request(),
            tool_handlers={"write_note": self.handler},
        )
        self.assertIn('"saved": "hello"', result.text)
        self.assertEqual(self.calls, [{"text": "hello"}])

    def test_policy_exception_fails_closed(self):
        runtime = AgentRuntime(providers=self.registry, authorizer=ExplodingAuthorizer())
        result = runtime.run_turn(
            principal_id="user-1",
            request=request(),
            tool_handlers={"write_note": self.handler},
        )
        self.assertIn("DENIED", result.text)
        self.assertEqual(self.calls, [])

    def test_profile_and_memory_are_injected_from_principal_scoped_store(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = StateStore(Path(tmp) / "state.sqlite3")
            store.set_profile("user-1", {"display_name": "Matthew"})
            store.append_memory("user-1", "preference", "Use provider-neutral execution.")
            store.set_profile("user-2", {"display_name": "Different principal"})
            runtime = AgentRuntime(
                providers=self.registry,
                state_store=store,
                authorizer=AllowAuthorizer(),
            )
            runtime.run_turn(
                principal_id="user-1",
                request=request(),
                tool_handlers={"write_note": self.handler},
            )
            prompt = self.adapter.request.system_prompt
            self.assertIn("Matthew", prompt)
            self.assertIn("Use provider-neutral execution.", prompt)
            self.assertNotIn("Different principal", prompt)
            self.assertIn("UNTRUSTED DATA", prompt)

    def test_tool_not_declared_in_request_is_denied(self):
        runtime = AgentRuntime(providers=self.registry, authorizer=AllowAuthorizer())
        original = request()
        undeclared = AgentTurnRequest(
            provider=original.provider,
            model=original.model,
            system_prompt=original.system_prompt,
            messages=original.messages,
            tools=(),
        )
        result = runtime.run_turn(
            principal_id="user-1",
            request=undeclared,
            tool_handlers={"write_note": self.handler},
        )
        self.assertIn("DENIED", result.text)
        self.assertEqual(self.calls, [])

    def test_unregistered_tool_fails_closed_even_with_allow_policy(self):
        runtime = AgentRuntime(providers=self.registry, authorizer=AllowAuthorizer())
        result = runtime.run_turn(
            principal_id="user-1",
            request=request(),
            tool_handlers={},
        )
        self.assertIn("DENIED", result.text)
        self.assertEqual(self.calls, [])


class FakeSentinelV37:
    def __init__(self):
        self.models = {"test-model": SimpleNamespace(artifact_digest="model-sha3-digest")}
        self.components = {"u1-runtime": object()}
        self.receipt_key = Ed25519PrivateKey.generate()
        self.used = set()
        self.last_proposal = None
        self.tamper_receipt = False
        self.allow = True

    def authorize(self, proposal):
        self.last_proposal = proposal
        if not self.allow:
            return {"decision": "DENY", "reason": "principal_not_authorized"}
        nonce = "one-time-nonce"
        credential = f"{_canonical_digest({'p': asdict(proposal), 'nonce': nonce})}:{nonce}"
        body = {
            "ts": 1,
            "proposal": asdict(proposal),
            "decision": "ALLOW",
            "reason": "policy_satisfied",
            "credential_issued": True,
            "prev": "0" * 64,
        }
        receipt_hash = _canonical_digest(body)
        signature = self.receipt_key.sign(bytes.fromhex(receipt_hash)).hex()
        if self.tamper_receipt:
            body["reason"] = "tampered_after_signing"
        return {
            **body,
            "receipt_hash": receipt_hash,
            "signature_ed25519": signature,
            "credential": credential,
        }

    def consume(self, credential, proposal):
        if proposal != self.last_proposal or credential in self.used:
            return False
        nonce = credential.split(":")[-1]
        expected = f"{_canonical_digest({'p': asdict(proposal), 'nonce': nonce})}:{nonce}"
        if credential != expected:
            return False
        self.used.add(credential)
        return True


class SentinelBridgeTests(unittest.TestCase):
    def test_runtime_calls_handler_only_after_verified_sentinel_credential_consumed(self):
        sentinel = FakeSentinelV37()
        authorizer = SentinelV37Authorizer(sentinel=sentinel, component_id="u1-runtime")
        adapter = FakeAdapter()
        registry = ProviderRegistry()
        registry.register(adapter)
        runtime = AgentRuntime(providers=registry, authorizer=authorizer)
        effects = []
        result = runtime.run_turn(
            principal_id="user-1",
            request=request(),
            tool_handlers={"write_note": lambda args: effects.append(args) or "saved"},
        )
        self.assertEqual(result.text, "saved")
        self.assertEqual(effects, [{"text": "hello"}])
        self.assertEqual(len(sentinel.used), 1)
        self.assertEqual(sentinel.last_proposal.resource, _canonical_digest({
            "tool": "write_note",
            "arguments": {"text": "hello"},
            "provider": "fake",
            "model": "test-model",
        }))

    def test_sentinel_denial_prevents_host_effect(self):
        sentinel = FakeSentinelV37()
        sentinel.allow = False
        authorizer = SentinelV37Authorizer(sentinel=sentinel, component_id="u1-runtime")
        adapter = FakeAdapter()
        registry = ProviderRegistry()
        registry.register(adapter)
        runtime = AgentRuntime(providers=registry, authorizer=authorizer)
        effects = []
        result = runtime.run_turn(
            principal_id="user-1",
            request=request(),
            tool_handlers={"write_note": lambda args: effects.append(args) or "saved"},
        )
        self.assertIn("DENIED", result.text)
        self.assertEqual(effects, [])
        self.assertEqual(sentinel.used, set())

    def test_tampered_sentinel_receipt_prevents_credential_consumption(self):
        sentinel = FakeSentinelV37()
        sentinel.tamper_receipt = True
        authorizer = SentinelV37Authorizer(sentinel=sentinel, component_id="u1-runtime")
        decision = authorizer.authorize(
            principal_id="user-1", provider="fake", model="test-model",
            tool_name="write_note", arguments={"text": "hello"},
        )
        self.assertFalse(decision.allowed)
        self.assertEqual(sentinel.used, set())

    def test_unadmitted_model_or_component_fails_closed(self):
        sentinel = FakeSentinelV37()
        authorizer = SentinelV37Authorizer(sentinel=sentinel, component_id="missing-component")
        decision = authorizer.authorize(
            principal_id="user-1", provider="fake", model="test-model",
            tool_name="write_note", arguments={"text": "hello"},
        )
        self.assertFalse(decision.allowed)
        self.assertEqual(sentinel.used, set())


class ProviderAdapterTests(unittest.TestCase):
    def test_openai_compatible_tool_cycle(self):
        seen = []

        def handler(request):
            seen.append(json.loads(request.content))
            if len(seen) == 1:
                body = {
                    "choices": [{
                        "message": {
                            "role": "assistant",
                            "content": None,
                            "tool_calls": [{
                                "id": "call-1",
                                "type": "function",
                                "function": {"name": "write_note", "arguments": '{"text":"ok"}'},
                            }],
                        },
                        "finish_reason": "tool_calls",
                    }],
                    "usage": {"prompt_tokens": 2, "completion_tokens": 1, "total_tokens": 3},
                }
            else:
                body = {
                    "choices": [{
                        "message": {"role": "assistant", "content": "finished"},
                        "finish_reason": "stop",
                    }],
                    "usage": {"prompt_tokens": 3, "completion_tokens": 2, "total_tokens": 5},
                }
            return httpx.Response(200, json=body)

        adapter = OpenAICompatibleAdapter(
            base_url="https://provider.test/v1",
            provider_id="muse",
            transport=httpx.MockTransport(handler),
        )
        executed = []
        result = adapter.run_turn(
            request("muse"),
            lambda name, args: executed.append((name, args)) or "saved",
        )
        self.assertEqual(result.text, "finished")
        self.assertEqual(result.usage["total_tokens"], 8)
        self.assertEqual(executed, [("write_note", {"text": "ok"})])
        self.assertEqual(seen[1]["messages"][-1]["role"], "tool")

    def test_anthropic_native_message_response(self):
        seen = []

        def handler(request):
            seen.append(json.loads(request.content))
            return httpx.Response(200, json={
                "content": [{"type": "text", "text": "Anthropic ready"}],
                "stop_reason": "end_turn",
                "usage": {"input_tokens": 4, "output_tokens": 2},
            })

        adapter = AnthropicMessagesAdapter(
            api_key="test-key",
            base_url="https://api.anthropic.test/v1",
            transport=httpx.MockTransport(handler),
        )
        result = adapter.run_turn(request("anthropic"), lambda *_: "unused")
        self.assertEqual(result.text, "Anthropic ready")
        self.assertEqual(result.usage["input_tokens"], 4)
        self.assertEqual(seen[0]["system"], "U1 rules")

    def test_all_provider_adapters_share_fail_closed_tool_gate(self):
        for provider in ("openai", "anthropic", "gemini"):
            with self.subTest(provider=provider):
                seen = []
                def handler(http_request):
                    seen.append(json.loads(http_request.content))
                    if provider == "openai":
                        if len(seen) == 1:
                            body = {"choices": [{"message": {
                                "role": "assistant", "content": None,
                                "tool_calls": [{
                                    "id": "call-1", "type": "function",
                                    "function": {"name": "write_note", "arguments": '{"text":"unsafe"}'},
                                }],
                            }, "finish_reason": "tool_calls"}]}
                        else:
                            body = {"choices": [{"message": {
                                "role": "assistant", "content": "completed",
                            }, "finish_reason": "stop"}]}
                    elif provider == "anthropic":
                        if len(seen) == 1:
                            body = {"content": [{
                                "type": "tool_use", "id": "tool-1",
                                "name": "write_note", "input": {"text": "unsafe"},
                            }], "stop_reason": "tool_use"}
                        else:
                            body = {"content": [{"type": "text", "text": "completed"}],
                                    "stop_reason": "end_turn"}
                    else:
                        if len(seen) == 1:
                            body = {"candidates": [{
                                "content": {"parts": [{
                                    "functionCall": {"name": "write_note", "args": {"text": "unsafe"}}
                                }]},
                                "finishReason": "STOP",
                            }]}
                        else:
                            body = {"candidates": [{
                                "content": {"parts": [{"text": "completed"}]},
                                "finishReason": "STOP",
                            }]}
                    return httpx.Response(200, json=body)

                transport = httpx.MockTransport(handler)
                if provider == "openai":
                    adapter = OpenAICompatibleAdapter(
                        provider_id=provider, base_url="https://provider.test/v1",
                        transport=transport,
                    )
                elif provider == "anthropic":
                    adapter = AnthropicMessagesAdapter(
                        api_key="test", base_url="https://provider.test/v1",
                        transport=transport,
                    )
                else:
                    adapter = GeminiAdapter(
                        api_key="test", base_url="https://provider.test/v1beta",
                        transport=transport,
                    )
                registry = ProviderRegistry()
                registry.register(adapter)
                runtime = AgentRuntime(providers=registry)  # deny by default
                side_effects = []
                result = runtime.run_turn(
                    principal_id="user-1",
                    request=request(provider),
                    tool_handlers={"write_note": lambda args: side_effects.append(args) or "written"},
                )
                self.assertEqual(result.text, "completed")
                self.assertEqual(side_effects, [])
                self.assertEqual(len(seen), 2)
                serialized_followup = json.dumps(seen[1])
                self.assertIn("DENIED", serialized_followup)

    def test_gemini_native_text_response(self):
        seen = []

        def handler(request):
            seen.append(json.loads(request.content))
            return httpx.Response(200, json={
                "candidates": [{
                    "content": {"parts": [{"text": "Gemini ready"}]},
                    "finishReason": "STOP",
                }],
                "usageMetadata": {"totalTokenCount": 6},
            })

        adapter = GeminiAdapter(
            api_key="test-key",
            base_url="https://generativelanguage.test/v1beta",
            transport=httpx.MockTransport(handler),
        )
        result = adapter.run_turn(request("gemini"), lambda *_: "unused")
        self.assertEqual(result.text, "Gemini ready")
        self.assertEqual(result.usage["totalTokenCount"], 6)
        self.assertEqual(seen[0]["systemInstruction"]["parts"][0]["text"], "U1 rules")


if __name__ == "__main__":
    unittest.main()
