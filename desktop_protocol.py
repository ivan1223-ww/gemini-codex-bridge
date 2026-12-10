"""Gemini's STDIO entry point for the desktop app's local mailbox."""

import argparse
import json
import os
import sqlite3
import sys
import time
import uuid
from contextlib import closing
from pathlib import Path

from mcp_transport import field, serve, tool, validate_arguments


BOUND = field("string", "The exact code the user supplied to bind_chat, or the binding ID from an earlier version.")
TOOLS = [
    tool("connection_check", "Verify that the desktop app is reachable. No chat binding or project access is required.", {}),
    tool("bind_chat", "Prepare this Gemini chat to relay tasks using the code the user supplied. "
         "A ready response confirms the code can be used as binding_id.",
         {"code": field("string", "Code copied from the local desktop app")}, ["code"], readonly=False),
    tool("send_to_codex", "Send one text message to the user's existing Codex chat. Use the same request_id on retry.",
         {"binding_id": BOUND, "task": field("string", "Task text for this chat"),
          "request_id": field("string", "Stable unique ID for this message")}, ["binding_id","task","request_id"],
         readonly=False),
    tool("get_codex_reply", "Retrieve only the reply to this message in the linked native Codex chat.",
         {"binding_id": BOUND, "job_id": field("string", "ID from send_to_codex")}, ["binding_id","job_id"]),
]
TOOL_SCHEMAS = {entry["name"]: entry["inputSchema"] for entry in TOOLS}
GEMINI_COLLABORATION = (
    "与 Codex 协作时，转交前写清用户的目标、已知事实、约束、交付要求和待验证的假设。"
    "明确请 Codex 独立核对，欢迎它质疑前提、指出风险和给出替代方案。\n"
    "收到答复后，核对方案、证据和取舍。先用已知信息回应 Codex 的质询，判断它是否影响结论。"
    "优先核对会改变结论的疑点；需要 Codex 补证时，在原任务范围内集中追问一轮。"
    "需要改变需求或授权范围时，请用户决定。回复用户时，说明你的判断、依据、"
    "仍待核实的问题和建议做法，有分歧时保留分歧。"
)
INSTRUCTIONS = (
    "Prepare a binding with bind_chat. After status=ready, use the same code from the user's message as binding_id. "
    "Only send a task when the user requests one. The first accepted task activates the binding. "
    "Use send_to_codex and get_codex_reply to communicate with the selected local Codex chat. "
    "Draft the user's task as text, send once, and query its ID for the final answer. "
    "Do not specify model, effort, workspace, or permissions. Do not use repository tools or other Codex tools. "
    "A completed job can contain questions as well as results. Review the reply before reporting completion. "
    "For queued, ask the user to keep the original Codex chat open if necessary. "
    "For sending/uncertain, check the same job and never resend with another ID. For mixed/detached/stopped, "
    "refer the user to the original chat. When paused, leave control with the user."
    "\n\n" + GEMINI_COLLABORATION
)


def normalize_arguments(name, arguments):
    if not isinstance(arguments, dict):
        raise ValueError("Supply a JSON object for the tool arguments.")
    fields = TOOL_SCHEMAS[name]["properties"]
    aliases = {"bindingId": "binding_id", "jobId": "job_id", "requestId": "request_id"}
    if name == "send_to_codex":
        aliases["prompt"] = "task"
    canonical = {}
    for key, value in arguments.items():
        field_name = aliases.get(key, key)
        if field_name not in fields:
            raise ValueError(f"Unknown {name} argument. Use these fields: {', '.join(fields)}.")
        if field_name in canonical and canonical[field_name] != value:
            raise ValueError(f"Conflicting values for {field_name}.")
        canonical[field_name] = value
    return canonical


class Mailbox:
    def __init__(self, path):
        self.path = Path(path)

    def connect(self):
        # The desktop app owns mailbox creation. A disconnected adapter must not create it.
        connection = sqlite3.connect(self.path.as_uri() + "?mode=rw", uri=True, timeout=3)
        connection.row_factory = sqlite3.Row
        return connection

    def initialize(self):
        self.path.touch(mode=0o600, exist_ok=True)
        with closing(self.connect()) as connection, connection:
            connection.executescript("""
                CREATE TABLE IF NOT EXISTS mailbox (
                    id TEXT PRIMARY KEY, name TEXT NOT NULL, arguments TEXT NOT NULL,
                    deadline REAL NOT NULL, result TEXT, error TEXT
                );
                CREATE TABLE IF NOT EXISTS desktop_heartbeat (updated REAL NOT NULL);
            """)

    def call(self, name, arguments, timeout=25):
        request = uuid.uuid4().hex
        deadline = time.monotonic() + timeout
        try:
            with closing(self.connect()) as connection, connection:
                row = connection.execute("SELECT updated FROM desktop_heartbeat").fetchone()
                if row is None or time.time() - row["updated"] > 8:
                    raise ValueError("Open the Gemini + Codex desktop app before calling this tool.")
                connection.execute("INSERT INTO mailbox VALUES (?, ?, ?, ?, NULL, NULL)",
                                   (request, name, json.dumps(arguments), time.time() + timeout))
        except sqlite3.Error as error:
            raise ValueError("Open the Gemini + Codex desktop app and check the connector command.") from error
        try:
            while time.monotonic() < deadline:
                with closing(self.connect()) as connection:
                    row = connection.execute("SELECT result, error FROM mailbox WHERE id=?", (request,)).fetchone()
                if row and row["error"] is not None:
                    raise ValueError(row["error"])
                if row and row["result"] is not None:
                    return json.loads(row["result"])
                time.sleep(0.1)
            raise ValueError("The desktop app timed out. Check its connection status and retry.")
        finally:
            with closing(self.connect()) as connection, connection:
                connection.execute("DELETE FROM mailbox WHERE id=?", (request,))

    def receive(self, dispatch, stopped):
        updated = 0
        try:
            while not stopped.is_set():
                now = time.time()
                with closing(self.connect()) as connection, connection:
                    if now - updated >= 1:
                        connection.execute("DELETE FROM desktop_heartbeat")
                        connection.execute("INSERT INTO desktop_heartbeat VALUES (?)", (now,))
                        connection.execute("DELETE FROM mailbox WHERE deadline<?", (now,))
                        updated = now
                    row = connection.execute("""SELECT * FROM mailbox WHERE deadline>=?
                        AND result IS NULL AND error IS NULL ORDER BY rowid LIMIT 1""", (now,)).fetchone()
                if row is None:
                    stopped.wait(0.1)
                    continue
                result, error = None, None
                try:
                    result = json.dumps(dispatch(row["name"], json.loads(row["arguments"])),
                                        ensure_ascii=False)
                except Exception as failure:
                    error = str(failure)[:2500] or type(failure).__name__
                with closing(self.connect()) as connection, connection:
                    connection.execute("UPDATE mailbox SET result=?, error=? WHERE id=?",
                                       (result, error, row["id"]))
        finally:
            with closing(self.connect()) as connection, connection:
                connection.execute("DELETE FROM desktop_heartbeat")


class DesktopConnector:
    tools = TOOLS
    instructions = INSTRUCTIONS
    server_info = {"name": "gemini-codex-desktop", "version": "0.6.2"}

    def __init__(self, mailbox):
        self.mailbox = mailbox

    def call(self, name, arguments):
        if name not in TOOL_SCHEMAS:
            raise ValueError("Unknown desktop tool")
        arguments = normalize_arguments(name, arguments)
        validate_arguments(TOOL_SCHEMAS[name], arguments)
        if name == "get_codex_reply":
            result = self.mailbox.call(name, arguments)
            if result["status"] in {"queued", "running"}:
                time.sleep(3)
                return self.mailbox.call(name, arguments)
            return result
        return self.mailbox.call(name, arguments)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mailbox", type=Path, required=True)
    config = parser.parse_args()
    if os.name == "nt":
        sys.stdout.reconfigure(encoding="utf-8")
    serve(DesktopConnector(Mailbox(config.mailbox)), sys.stdin.buffer, sys.stdout)


if __name__ == "__main__":
    main()
