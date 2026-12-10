from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from u1cli.contract import (
    AgentMessage,
    AgentTurnRequest,
    ProviderRegistry,
    ToolCall,
    ToolSpec,
)
from u1cli.state_store import StateStore


class ContractTests(unittest.TestCase):
    def test_provider_neutral_types_validate(self):
        tool = ToolSpec(
            name="read_file",
            description="Read a workspace file",
            parameters={"type": "object", "properties": {"path": {"type": "string"}}},
        )
        call = ToolCall("call-1", "read_file", {"path": "README.md"})
        message = AgentMessage("assistant", tool_calls=(call,))
        request = AgentTurnRequest(
            provider="anthropic",
            model="claude-test",
            system_prompt="U1 policy",
            messages=(message,),
            tools=(tool,),
        )
        self.assertEqual(request.provider, "anthropic")
        self.assertEqual(request.messages[0].tool_calls[0].arguments["path"], "README.md")

    def test_tool_result_requires_call_id(self):
        with self.assertRaises(ValueError):
            AgentMessage("tool", content="done")

    def test_registry_fails_closed_for_unknown_provider(self):
        registry = ProviderRegistry()
        with self.assertRaises(LookupError):
            registry.get("unregistered")


class StateStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / "u1-state.sqlite3"
        self.store = StateStore(self.db)

    def tearDown(self):
        self.tmp.cleanup()

    def test_profile_persists_across_store_instances(self):
        self.store.set_profile(
            "principal-1",
            {"display_name": "Matt", "preferences": {"tone": "direct"}},
        )
        reopened = StateStore(self.db)
        profile = reopened.get_profile("principal-1")
        self.assertEqual(profile["principal_id"], "principal-1")
        self.assertEqual(profile["schema_version"], "1.0")
        self.assertEqual(profile["preferences"]["tone"], "direct")

    def test_memories_are_scoped_to_principal(self):
        memory_id = self.store.append_memory(
            "principal-1", "preference", "Use Windows-compatible packaging."
        )
        self.store.append_memory("principal-2", "note", "Separate profile.")
        memories = self.store.list_memories("principal-1")
        self.assertEqual(len(memories), 1)
        self.assertEqual(memories[0]["memory_id"], memory_id)
        self.assertEqual(memories[0]["content"], "Use Windows-compatible packaging.")
        self.assertEqual(self.store.list_memories("principal-2")[0]["content"], "Separate profile.")

    def test_event_chain_verifies_and_detects_tampering(self):
        self.store.set_profile("principal-1", {"display_name": "Matt"})
        self.store.append_memory("principal-1", "preference", "Local-first.")
        valid = self.store.verify_event_chain()
        self.assertTrue(valid["valid"])
        self.assertEqual(valid["checked"], 2)

        with sqlite3.connect(self.db) as conn:
            conn.execute("UPDATE events SET payload_json = '{}' WHERE sequence = 1")
        invalid = self.store.verify_event_chain()
        self.assertFalse(invalid["valid"])
        self.assertEqual(invalid["failed_sequence"], 1)

    def test_invalid_memory_and_limits_are_rejected(self):
        with self.assertRaises(ValueError):
            self.store.append_memory("principal-1", "note", " ")
        with self.assertRaises(ValueError):
            self.store.list_memories("principal-1", limit=0)


if __name__ == "__main__":
    unittest.main()
