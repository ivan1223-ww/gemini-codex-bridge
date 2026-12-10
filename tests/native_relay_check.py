"""Exercise the official Codex CLI with a disposable chat and a local model fixture."""

import json
import os
import tempfile
import threading
import time
import uuid
from contextlib import ExitStack, contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from codex_session import AppServer, resolve_codex, stop_process
from desktop_service import DesktopService


class LocalModel(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length", 0)))
        text = "Received in the original Codex chat."
        request = "resp_" + uuid.uuid4().hex
        message = {"id": "msg_" + uuid.uuid4().hex, "type": "message", "role": "assistant",
                   "phase": "final_answer", "status": "completed",
                   "content": [{"type": "output_text", "text": text, "annotations": []}]}
        events = [
            ("response.created", {"response": {"id": request, "status": "in_progress"}}),
            ("response.output_item.added", {"output_index": 0, "item": {**message, "content": [], "status": "in_progress"}}),
            ("response.output_text.delta", {"item_id": message["id"], "output_index": 0, "content_index": 0, "delta": text}),
            ("response.output_item.done", {"output_index": 0, "item": message}),
            ("response.completed", {"response": {"id": request, "object": "response", "status": "completed",
                                                 "output": [message], "usage": {"input_tokens": 8, "output_tokens": 7,
                                                                               "total_tokens": 15}}}),
        ]
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for name, data in events:
            self.wfile.write(("data: " + json.dumps({"type": name, **data}) + "\n\n").encode())
        self.wfile.flush()


@contextmanager
def codex_fixture(root):
    cli = resolve_codex()
    with ExitStack() as resources:
        home, workspace = root / "codex", root / "项目 workspace"
        home.mkdir()
        workspace.mkdir()
        model = ThreadingHTTPServer(("127.0.0.1", 0), LocalModel)
        threading.Thread(target=model.serve_forever, daemon=True).start()
        resources.callback(model.server_close)
        resources.callback(model.shutdown)
        resources.enter_context(patch.dict(os.environ, {"CODEX_HOME": str(home)}))
        (home / "config.toml").write_text(
            'model="fixture-model"\nmodel_provider="localtest"\nmodel_reasoning_effort="high"\n'
            '[model_providers.localtest]\nname="Local fixture"\n'
            f'base_url="http://127.0.0.1:{model.server_port}/v1"\nwire_api="responses"\n'
            'requires_openai_auth=false\nsupports_websockets=false\n', encoding="utf-8")
        owner = AppServer(cli, workspace, 180, lambda: False)
        resources.callback(owner.close, stop_process)
        owner.start(experimental=True)
        thread = owner.request("thread/start", {"cwd": str(workspace), "model": "fixture-model",
                                                "sandbox": "read-only", "ephemeral": False})["thread"]["id"]

        def manual_turn(text):
            turn = owner.request("turn/start", {"threadId": thread, "input": [{"type": "text", "text": text}]})
            return owner.wait_turn(thread, turn["turn"]["id"])

        expected = manual_turn("Seed isolated chat.")
        yield cli, owner, thread, manual_turn, expected


def verify_relay(native, dispatch, owner, thread, manual_turn, expected):
    _, rows = native.catalogue()
    assert thread in {row["id"] for row in rows}, "Existing chat missing from workspace list"
    native.attach(thread)

    def prepare():
        token = native.issue(thread)
        response = dispatch("bind_chat", {"code": token})
        assert response["status"] == "ready"
        assert token not in json.dumps(response)
        assert "binding_id" not in response
        assert dispatch("bind_chat", {"code": token}) == response
        return token

    def exchange(token, request_id):
        request = {"binding_id": token, "request_id": request_id, "task": "Test Gemini handoff."}
        receipt = dispatch("send_to_codex", request)
        assert receipt["status"] == "queued", receipt["status"]
        assert dispatch("send_to_codex", request)["id"] == receipt["id"]
        queued = owner.request("thread/queue/list", {"threadId": thread})["data"]
        if queued:
            owner.request("thread/queue/start", {"threadId": thread, "queuedSubmissionId": queued[0]["id"]})
        query = {"binding_id": token, "job_id": receipt["id"]}
        for _ in range(20):
            reply = dispatch("get_codex_reply", query)
            if reply["status"] == "completed":
                break
            time.sleep(.3)
        assert reply["status"] == "completed" and reply["result"] == expected, reply["status"]
        return query

    previous = exchange(prepare(), "first-task")
    replacement = prepare()
    assert dispatch("get_codex_reply", previous)["result"] == expected
    print("Verified the active binding still works while its replacement awaits a task.")
    latest = exchange(replacement, "replacement-task")
    try:
        dispatch("get_codex_reply", previous)
    except ValueError:
        pass
    else:
        raise AssertionError("The replaced binding still returned a reply")
    native.pause(thread, True)
    assert manual_turn("Manual follow-up.") == expected
    try:
        dispatch("get_codex_reply", latest)
    except ValueError:
        pass
    else:
        raise AssertionError("Paused relay returned a reply")
    print("Verified original chat discovery, binding replacement, queue delivery, matching reply and manual takeover.")


def run():
    with tempfile.TemporaryDirectory(prefix="Codex relay 测试 ") as tmp, ExitStack() as resources:
        root = Path(tmp)
        cli, *fixture = resources.enter_context(codex_fixture(root))
        service = DesktopService(root / "helper", root / "runtime", codex=cli)
        service.start()
        resources.callback(service.close)
        verify_relay(service.native, service.dispatch, *fixture)


if __name__ == "__main__":
    run()
