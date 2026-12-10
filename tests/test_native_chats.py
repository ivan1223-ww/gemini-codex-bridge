import subprocess
import tempfile
import unittest
import uuid
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import patch

from desktop_service import DesktopService


class CodexHistory:
    def __init__(self):
        self.thread = str(uuid.uuid4())
        self.turns = [{"id": "initial", "status": "completed"}]
        self.items = {}

    def request(self, method, params):
        if method == "thread/read":
            return {"thread": {"id": self.thread, "cwd": "/workspace", "name": "原聊天",
                               "model": "user-model", "reasoningEffort": "ultra"}}
        if method == "thread/turns/list":
            return {"data": self.turns[:params["limit"]]}
        if method == "thread/items/list":
            return {"data": [{"item": item} for item in self.items[params["turnId"]]]}
        raise AssertionError(method)

    def complete(self, *items):
        identifier = str(uuid.uuid4())
        self.turns.insert(0, {"id": identifier, "status": "completed"})
        self.items[identifier] = list(items)


def user(message):
    return {"type": "userMessage", "content": [{"type": "text", "text": message}]}


def answer(message, phase="final_answer"):
    return {"type": "agentMessage", "text": message, "phase": phase}


class NativeChatTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.service = DesktopService(self.root, codex=["codex"])
        self.native = self.service.native
        self.history = CodexHistory()
        reader = patch.object(self.native, "reader", return_value=nullcontext(self.history))
        reader.start()
        self.addCleanup(reader.stop)
        sender = patch("native_chats.subprocess.run", return_value=subprocess.CompletedProcess([], 0))
        self.queue = sender.start()
        self.addCleanup(sender.stop)
        self.thread = self.native.attach("codex://threads/" + self.history.thread)
        self.bind()

    def bind(self):
        self.token = self.native.issue(self.thread)
        result = self.service.dispatch("bind_chat", {"code": self.token})
        self.assertEqual(result["status"], "ready")
        self.assertNotIn(self.token, str(result))
        self.assertEqual(self.service.dispatch("bind_chat", {"code": self.token}), result)

    def send(self):
        return self.service.dispatch("send_to_codex", {"binding_id": self.token, "task": "hello", "request_id": "r1"})

    def reply(self, job):
        return self.service.dispatch("get_codex_reply", {"binding_id": self.token, "job_id": job["id"]})

    def test_only_matching_final_answer_and_original_settings(self):
        job = self.send()
        self.assertEqual(self.send()["id"], job["id"])
        self.queue.assert_called_once()
        argv = self.queue.call_args.args[0]
        self.assertEqual(argv[:-1], ["codex", "queue", "--thread", self.thread, "--message"])
        self.assertTrue(argv[-1].startswith(f"[Gemini {job['id']}]\nhello\n\n"))
        self.assertIn("请独立核对任务的关键前提", argv[-1])
        self.assertIn("替代方案及取舍", argv[-1])
        self.assertNotIn(self.token, argv[-1])
        self.assertEqual(self.native.chats()[0]["effort"], "ultra")
        self.history.complete(user(argv[-1]), answer("progress", "commentary"), answer("requested"))
        self.history.complete(user("my unrelated follow-up"), answer("private answer"))
        self.assertEqual(self.reply(job)["result"], "requested")
        reopened = DesktopService(self.root)
        cached = reopened.dispatch("get_codex_reply", {"binding_id": self.token, "job_id": job["id"]})
        self.assertEqual(cached["result"], "requested")
        with self.assertRaises(ValueError):
            self.service.dispatch("repo_read", {"binding_id": self.token, "path": "sample.txt"})

    def test_pause_and_rebind_do_not_deliver_manually_owned_work(self):
        job = self.send()
        self.native.pause(self.thread, True)
        with self.assertRaises(ValueError):
            self.reply(job)
        with self.assertRaises(ValueError):
            self.send()
        self.native.pause(self.thread, False)
        self.assertEqual(self.reply(job)["status"], "detached")
        previous = self.token
        self.bind()
        self.assertEqual(self.service.dispatch("get_codex_reply",
                                              {"binding_id": previous, "job_id": job["id"]})["status"], "detached")
        self.assertEqual(self.native.chats()[0]["binding_stage"], "ready")
        self.history.turns[0]["status"] = "inProgress"
        with self.assertRaisesRegex(ValueError, "上一条消息"):
            self.send()
        self.assertEqual(self.service.dispatch("get_codex_reply",
                                              {"binding_id": previous, "job_id": job["id"]})["status"], "detached")
        self.history.turns[0]["status"] = "completed"
        replacement = self.send()
        self.assertEqual(replacement["status"], "queued")
        self.assertIsNone(self.native.chats()[0]["binding_stage"])
        with self.assertRaises(ValueError):
            self.service.dispatch("get_codex_reply", {"binding_id": previous, "job_id": job["id"]})
        with self.assertRaises(ValueError):
            self.reply(job)
        with self.assertRaisesRegex(ValueError, "已失效"):
            self.service.dispatch("bind_chat", {"code": self.token})

    def test_expired_prepared_binding_preserves_active_binding(self):
        job = self.send()
        previous = self.token
        self.bind()
        with patch("native_chats.time.time", return_value=10**12):
            self.assertEqual(self.native.chats()[0]["binding_stage"], "expired")
            with self.assertRaises(ValueError):
                self.send()
            self.assertEqual(self.service.dispatch("get_codex_reply",
                {"binding_id": previous, "job_id": job["id"]})["status"], "queued")
        self.assertEqual(self.queue.call_count, 1)

    def test_mixed_turn_and_ambiguous_delivery(self):
        self.queue.side_effect = subprocess.TimeoutExpired(["codex"], 8)
        job = self.send()
        self.assertEqual(job["status"], "uncertain")
        self.assertEqual(self.send()["id"], job["id"])
        self.assertEqual(self.queue.call_count, 1)
        msg = self.queue.call_args.args[0][-1]
        self.history.complete(user(msg), user("private manual input"), answer("private answer"))
        result = self.reply(job)
        self.assertEqual(result["status"], "mixed")
        self.assertIsNone(result["result"])
