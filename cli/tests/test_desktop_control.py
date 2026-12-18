from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from u1cli.desktop_control import DesktopControlStore


class DesktopControlStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = DesktopControlStore(Path(self.temp.name) / "desktop.sqlite3")

    def tearDown(self):
        self.temp.cleanup()

    def test_task_creation_persists_and_notifies(self):
        task = self.store.create_task("Inspect release", "Review CI", "astra")
        self.assertEqual(task["status"], "queued")
        self.assertEqual(task["model_id"], "astra")
        notifications = self.store.list_notifications(unread_only=True)
        self.assertEqual(len(notifications), 1)
        self.assertEqual(notifications[0]["task_id"], task["task_id"])

    def test_waiting_approval_emits_warning_notification(self):
        task = self.store.create_task("Run deployment check", model_id="astra")
        updated = self.store.update_task(task["task_id"], "waiting_approval")
        self.assertEqual(updated["status"], "waiting_approval")
        unread = self.store.list_notifications(unread_only=True)
        self.assertEqual(unread[0]["severity"], "warning")
        self.assertEqual(unread[0]["title"], "Approval required")

    def test_task_status_is_validated(self):
        task = self.store.create_task("Task")
        with self.assertRaises(ValueError):
            self.store.update_task(task["task_id"], "authorized")

    def test_notification_read_state_persists(self):
        task = self.store.create_task("Task")
        note = self.store.list_notifications()[0]
        self.store.mark_notification_read(note["notification_id"])
        self.assertEqual(self.store.list_notifications(unread_only=True), [])

    def test_model_selection_is_per_conversation(self):
        self.store.set_chat_model("chat-a", "astra")
        self.store.set_chat_model("chat-b", "claude")
        self.assertEqual(self.store.get_chat_model("chat-a"), "astra")
        self.assertEqual(self.store.get_chat_model("chat-b"), "claude")

    def test_missing_task_and_notification_fail_explicitly(self):
        with self.assertRaises(KeyError):
            self.store.update_task("missing", "failed")
        with self.assertRaises(KeyError):
            self.store.mark_notification_read("missing")


if __name__ == "__main__":
    unittest.main()
