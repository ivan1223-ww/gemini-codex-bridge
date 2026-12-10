"""A bounded STDIO client for Codex's native thread API."""

import itertools
import json
import os
import queue
import shutil
import signal
import subprocess
import tempfile
import threading
import time
from collections import deque
from pathlib import Path


OUTPUT_LIMIT = 20_000
MAX_MESSAGE_BYTES = 2_000_000


MAC_CODEX = Path("/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex")


def resolve_codex(explicit=None):
    executable = explicit or shutil.which("codex.exe" if os.name == "nt" else "codex")
    if not executable and os.name == "nt":
        shim = shutil.which("codex.cmd")
        node = shutil.which("node.exe")
        if shim and node:
            npm_entry = Path(shim).parent / "node_modules" / "@openai" / "codex" / "bin" / "codex.js"
            if npm_entry.is_file():
                return [node, str(npm_entry)]
    if not executable and os.name != "nt":
        executable = next((str(p) for p in (MAC_CODEX, Path("/Applications/Codex.app/Contents/Resources/codex"))
                           if p.is_file()), None)
    if not executable:
        raise ValueError("未找到 Codex CLI。请在连接设置中选择 Codex 可执行文件。")
    path = Path(executable).expanduser().resolve(strict=True)
    if not path.is_file() or not os.access(path, os.X_OK):
        raise ValueError("请选择可以运行的 Codex 程序文件。")
    if os.name == "nt" and path.suffix.lower() != ".exe":
        raise ValueError("On Windows use a native codex.exe or the Codex npm install on PATH")
    return [str(path)]


def stop_process(process):
    if process.poll() is not None:
        return
    try:
        if os.name == "nt":
            subprocess.run(["taskkill.exe", "/PID", str(process.pid), "/T", "/F"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5,
                           creationflags=subprocess.CREATE_NO_WINDOW)
        else:
            os.killpg(process.pid, signal.SIGTERM)
        process.wait(timeout=3)
    except (OSError, subprocess.TimeoutExpired):
        if process.poll() is None:
            try:
                if os.name == "nt":
                    process.kill()
                else:
                    os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        process.wait(timeout=5)


class TurnStopped(Exception):
    def __init__(self, status):
        super().__init__(status)
        self.status = status


class AppServer:
    def __init__(self, executable, workdir, timeout, cancelled):
        self.deadline = time.monotonic() + timeout
        self.cancelled = cancelled
        self.messages = queue.Queue(maxsize=256)
        self.notifications = deque(maxlen=128)
        self.ids = itertools.count(1)
        self.closed = threading.Event()
        self.errors = tempfile.TemporaryFile()
        process_group = (
            {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW}
            if os.name == "nt" else {"start_new_session": True}
        )
        try:
            self.process = subprocess.Popen(
                [*executable, "app-server", "--listen", "stdio://"],
                cwd=workdir, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=self.errors, **process_group,
            )
        except BaseException:
            self.errors.close()
            raise
        self.reader = threading.Thread(target=self.read_stdout, daemon=True)
        self.reader.start()

    def publish(self, value):
        while not self.closed.is_set():
            try:
                self.messages.put(value, timeout=0.2)
                return
            except queue.Full:
                continue

    def read_stdout(self):
        try:
            while not self.closed.is_set():
                line = self.process.stdout.readline(MAX_MESSAGE_BYTES + 1)
                if not line:
                    return
                if len(line) > MAX_MESSAGE_BYTES:
                    while line and not line.endswith(b"\n"):
                        line = self.process.stdout.readline(MAX_MESSAGE_BYTES + 1)
                    continue
                try:
                    message = json.loads(line)
                except (ValueError, UnicodeError, RecursionError):
                    continue
                if isinstance(message, dict):
                    self.publish(message)
        finally:
            self.publish(None)

    def send(self, message):
        self.process.stdin.write((json.dumps(message, ensure_ascii=True) + "\n").encode("utf-8"))
        self.process.stdin.flush()

    def next_message(self):
        while True:
            if self.cancelled():
                raise TurnStopped("cancelled")
            if time.monotonic() >= self.deadline:
                raise TurnStopped("timed_out")
            try:
                message = self.messages.get(timeout=0.2)
            except queue.Empty:
                continue
            if message is None:
                self.errors.seek(0, os.SEEK_END)
                self.errors.seek(max(0, self.errors.tell() - 3000))
                details = self.errors.read().decode("utf-8", errors="replace").strip()
                raise ValueError(f"Codex App Server closed the connection. {details}".strip())
            if "id" in message and "method" in message:
                self.send({"id": message["id"], "error": {
                    "code": -32601, "message": "Interactive approvals are unavailable in this worker.",
                }})
                continue
            return message

    def request(self, method, parameters):
        request_id = next(self.ids)
        self.send({"id": request_id, "method": method, "params": parameters})
        while True:
            message = self.next_message()
            if message.get("id") != request_id:
                if message.get("method") in {"item/completed", "turn/started", "turn/completed"}:
                    self.notifications.append(message)
                continue
            if "error" in message:
                error = message["error"]
                detail = error.get("message", "") if isinstance(error, dict) else str(error)
                raise ValueError(f"Codex {method}: {detail or 'request failed'}")
            result = message.get("result")
            if not isinstance(result, dict):
                raise ValueError(f"Codex returned an invalid {method} result")
            return result

    def start(self, experimental=False):
        params = {"clientInfo": {"name": "local-gemini-codex", "version": "0.5.0"}}
        if experimental:
            params["capabilities"] = {"experimentalApi": True}
        self.request("initialize", params)
        self.send({"method": "initialized"})

    def resolve_skills(self, workdir, names):
        if not names:
            return []
        response = self.request("skills/list", {"cwds": [str(workdir)]})
        skills = [skill for row in response.get("data", []) for skill in row.get("skills", [])
                  if skill.get("enabled")]
        entries = []
        for name in names:
            matches = [skill for skill in skills if skill.get("name") == name]
            if len(matches) != 1:
                raise ValueError(f"Expected one enabled Codex Skill named {name!r} in this workspace")
            entries.append({"type": "skill", "name": name, "path": matches[0]["path"]})
        return entries

    def wait_turn(self, thread_id, turn_id=None, compact=False):
        messages = deque(maxlen=8)
        while True:
            event = self.notifications.popleft() if self.notifications else self.next_message()
            params = event.get("params")
            if not isinstance(params, dict) or params.get("threadId") != thread_id:
                continue
            method = event.get("method")
            if method == "item/completed":
                item = params.get("item", {})
                if (turn_id is None or params.get("turnId") == turn_id) and item.get("type") == "agentMessage":
                    if isinstance(item.get("text"), str):
                        messages.append(item["text"][-OUTPUT_LIMIT:])
            elif method == "turn/completed":
                turn = params.get("turn", {})
                if turn_id is not None and turn.get("id") != turn_id:
                    continue
                status = turn.get("status")
                if status == "interrupted":
                    raise TurnStopped("cancelled")
                if status != "completed":
                    failure = turn.get("error")
                    detail = failure.get("message", "") if isinstance(failure, dict) else ""
                    raise ValueError(detail or f"Codex turn ended with status {status!r}")
                if compact:
                    return "Codex compacted the conversation."
                if not messages:
                    raise ValueError("Codex completed the turn without an assistant response")
                return "\n\n".join(messages)[-OUTPUT_LIMIT:]

    def interrupt(self, thread_id, turn_id):
        if turn_id is None:
            return
        try:
            self.send({"id": next(self.ids), "method": "turn/interrupt",
                       "params": {"threadId": thread_id, "turnId": turn_id}})
        except OSError:
            pass

    def close(self, terminate):
        self.closed.set()
        try:
            self.process.stdin.close()
            try:
                self.process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                terminate(self.process)
        finally:
            self.reader.join(timeout=2)
            self.process.stdout.close()
            self.errors.close()
