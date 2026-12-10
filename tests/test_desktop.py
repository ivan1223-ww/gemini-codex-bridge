import json
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from desktop_service import DesktopService
from native_chats import workspace_groups


class DesktopFlowTest(unittest.TestCase):
    def test_installed_connector_only_accepts_native_binding(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp) / "state"
            data.mkdir()
            with closing(sqlite3.connect(data / "desktop.sqlite3")) as db, db:
                db.execute("CREATE TABLE projects (old_version TEXT)")
                db.execute("INSERT INTO projects VALUES ('retired workspace')")
                db.execute("CREATE TABLE chats (linked INTEGER, code_hash TEXT, code_until REAL)")
                db.execute("INSERT INTO chats VALUES(1,'retired-code',9999999999)")
            svc = DesktopService(data, Path(tmp) / "runtime")
            svc.start()
            try:
                for _ in range(40):
                    with closing(svc.mailbox.connect()) as db:
                        if db.execute("SELECT 1 FROM desktop_heartbeat").fetchone():
                            break
                    time.sleep(.05)
                requests = [("initialize", {"protocolVersion": "2025-11-25"}), ("tools/list", {}),
                            ("tools/call", {"name": "connection_check"}),
                            ("tools/call", {"name": "repo_read", "arguments": {"binding_id": "retired"}}),
                            ("tools/call", {"name": "bind_chat", "arguments": {"code": "retired"}})]
                payload = "".join(json.dumps({"jsonrpc": "2.0", "id": i, "method": name, "params": params})
                                  + "\n" for i, (name, params) in enumerate(requests))
                result = subprocess.run([sys.executable, "-B", str(Path(__file__).resolve().parents[1] /
                                        "desktop_protocol.py"), "--mailbox", str(svc.mailbox.path)],
                                        input=payload, text=True, capture_output=True, check=True, timeout=8)
                hello, tools, check, legacy, invalid_binding = [
                    json.loads(line)["result"] for line in result.stdout.splitlines()]
                self.assertIn("独立核对", hello["instructions"])
                self.assertIn("有分歧时保留分歧", hello["instructions"])
                self.assertEqual({t["name"] for t in tools["tools"]},
                                 {"connection_check", "bind_chat", "send_to_codex", "get_codex_reply"})
                self.assertTrue(json.loads(check["content"][0]["text"])["connected"])
                self.assertTrue(legacy["isError"])
                self.assertTrue(invalid_binding["isError"])
                with self.assertRaises(ValueError):
                    svc.dispatch("codex_session_send", {})
                self.assertFalse((data / "projects").exists())
                with closing(svc.connect()) as db:
                    self.assertEqual(tuple(db.execute("SELECT * FROM chats").fetchone()), (0, None, None))
            finally:
                svc.close()

    def test_workspace_membership_nested_and_windows_roots(self):
        projects = [{"id": "parent", "name": "Main", "roots": [{"path": "/work"}]},
                    {"id": "nested", "name": "Nested", "roots": [{"path": "/work/sub"}]},
                    {"id": "win", "name": "Windows", "roots": [{"path": r"C:\Work"}]}]
        rows = [{"id": i, "title": "同名聊天", "cwd": cwd, "project_id": p}
                for i, cwd, p in [("a", "/elsewhere", "parent"), ("b", "/work/sub/app", None),
                                  ("c", r"c:\work\src", None), ("d", "/first/demo", None),
                                  ("e", "/second/demo", None), ("f", "/workshop", None)]]
        groups = workspace_groups(rows, projects)
        members = {str(g["key"][1]): {r["id"] for r in g["chats"]} for g in groups}
        self.assertEqual([g["name"] for g in groups[:3]], ["Main", "Nested", "Windows"])
        self.assertEqual(members, {"parent": {"a"}, "nested": {"b"}, "win": {"c"},
                                   "/first/demo": {"d"}, "/second/demo": {"e"}, "/workshop": {"f"}})

    def test_refresh_pages_and_updates_saved_title_without_creating_bindings(self):
        with tempfile.TemporaryDirectory() as tmp:
            svc = DesktopService(tmp)
            with closing(svc.connect()) as db, db:
                db.execute("INSERT INTO native_chats(id,title,cwd,access_hash) VALUES('a','Old','/old','hash')")
            responses = [{"data": [{"id": "p", "name": "Workspace", "roots": []}]},
                         {"data": [{"id": "a", "name": "New", "cwd": "/new", "projectId": "p"}], "nextCursor": "more"},
                         {"data": [{"id": "b", "name": None, "cwd": "/new"}]}]
            with patch.object(svc.native, "reader") as reader:
                reader.return_value.__enter__.return_value.request.side_effect = responses
                _, rows = svc.native.catalogue()
            saved = svc.native.chats()
            self.assertEqual([r["title"] for r in rows], ["New", "未命名聊天"])
            self.assertEqual([(r["title"], r["cwd"], r["project_id"], r["linked"]) for r in saved],
                             [("New", "/new", "p", 1)])
