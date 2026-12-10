"""Exercise the official Codex CLI with a disposable chat and a local model fixture."""

import json
import os
import tempfile
import threading
import time
import uuid
from contextlib import ExitStack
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


def run():
    cli = resolve_codex()
    with ExitStack() as resources:
        root = Path(resources.enter_context(tempfile.TemporaryDirectory(prefix="Codex relay 测试 ")))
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
        owner = AppServer(cli, workspace, 100, lambda: False)
        resources.callback(owner.close, stop_process)
        owner.start(experimental=True)
        thread = owner.request("thread/start", {"cwd": str(workspace), "model": "fixture-model",
                                                "sandbox": "read-only", "ephemeral": False})["thread"]["id"]

        def manual_turn(text):
            turn = owner.request("turn/start", {"threadId": thread, "input": [{"type": "text", "text": text}]})
            return owner.wait_turn(thread, turn["turn"]["id"])

        expected = manual_turn("Seed isolated chat.")
        service = DesktopService(root / "helper", root / "runtime", codex=cli)
        service.start()
        resources.callback(service.close)
        _, rows = service.native.catalogue()
        assert thread in {row["id"] for row in rows}, "Existing chat missing from workspace list"
        service.native.attach(thread)
        token = service.dispatch("bind_chat", {"code": service.native.issue(thread)})["binding_id"]
        request = {"binding_id": token, "request_id": "native-check", "task": "Test Gemini handoff."}
        receipt = service.dispatch("send_to_codex", request)
        assert receipt["status"] == "queued", receipt["status"]
        assert service.dispatch("send_to_codex", request)["id"] == receipt["id"]
        queued = owner.request("thread/queue/list", {"threadId": thread})["data"]
        if queued:
            owner.request("thread/queue/start", {"threadId": thread, "queuedSubmissionId": queued[0]["id"]})
        query = {"binding_id": token, "job_id": receipt["id"]}
        for _ in range(20):
            reply = service.dispatch("get_codex_reply", query)
            if reply["status"] == "completed":
                break
            time.sleep(.3)
        assert reply["status"] == "completed" and reply["result"] == expected, reply["status"]
        service.native.pause(thread, True)
        assert manual_turn("Manual follow-up.") == expected
        try:
            service.dispatch("get_codex_reply", query)
        except ValueError:
            pass
        else:
            raise AssertionError("Paused relay returned a reply")
        print("Verified original chat discovery, queue delivery, correlated reply and manual takeover.")


if __name__ == "__main__":
    run()
