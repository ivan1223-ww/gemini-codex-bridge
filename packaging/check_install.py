"""Start the installed GUI and verify its packaged MCP adapter with an isolated profile."""

import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from contextlib import ExitStack, closing
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
from desktop_service import DesktopService
from native_relay_check import codex_fixture, verify_relay


def rpc(command, mailbox, *calls):
    data = "".join(json.dumps({"jsonrpc": "2.0", "id": index, "method": name, "params": args}) + "\n"
                   for index, (name, args) in enumerate(calls))
    completed = subprocess.run([*command, "--mailbox", str(mailbox)], input=data,
                               capture_output=True, encoding="utf-8", timeout=45, check=True)
    return [json.loads(line)["result"] for line in completed.stdout.splitlines()]


def check_adapter(command, mailbox):
    hello, catalogue = rpc(command, mailbox, ("initialize", {"protocolVersion": "2025-11-25"}), ("tools/list", {}))
    assert hello["serverInfo"]["name"] == "gemini-codex-desktop"
    version = os.environ.get("GEMINI_CODEX_EXPECTED_VERSION", "").removeprefix("v")
    if version:
        assert hello["serverInfo"]["version"] == version, hello["serverInfo"]
    assert "有分歧时保留分歧" in hello["instructions"]
    assert {tool["name"] for tool in catalogue["tools"]} == {
        "connection_check", "bind_chat", "send_to_codex", "get_codex_reply"}
    def dispatch(name, arguments):
        result, = rpc(command, mailbox, ("tools/call", {"name": name, "arguments": arguments}))
        text = result["content"][0]["text"]
        if result.get("isError"):
            raise ValueError(text)
        return json.loads(text)

    assert dispatch("connection_check", {})["connected"] is True
    return dispatch


def smoke(executable):
    with tempfile.TemporaryDirectory(prefix="Gemini Codex 安装 ") as tmp, ExitStack() as resources:
        cli, *fixture = resources.enter_context(codex_fixture(Path(tmp)))
        data = Path(tmp) / "测试环境"
        runtime = None
        env = {**os.environ, "GEMINI_CODEX_HOME": str(data),
               "QT_QPA_PLATFORM": "windows" if sys.platform == "win32" else "cocoa"}
        process = subprocess.Popen([executable], env=env)
        try:
            database = data / "desktop.sqlite3"
            for _ in range(240):
                if process.poll() is not None:
                    raise RuntimeError(f"Installed GUI exited with code {process.returncode}")
                if database.is_file():
                    try:
                        with closing(sqlite3.connect(database.as_uri()+"?mode=ro", uri=True)) as db:
                            instance = db.execute("SELECT value FROM settings WHERE name='instance'").fetchone()[0]
                        base = Path("/private/tmp") if sys.platform == "darwin" else Path(tempfile.gettempdir())
                        runtime = base / ("gemini-codex-" + instance)
                        mailbox = runtime / "mcp.sqlite3"
                        if mailbox.is_file():
                            with closing(sqlite3.connect(mailbox.as_uri()+"?mode=ro", uri=True)) as db:
                                if db.execute("SELECT updated FROM desktop_heartbeat").fetchone():
                                    break
                    except (sqlite3.OperationalError, TypeError):
                        pass
                time.sleep(0.25)
            else:
                raise RuntimeError("Installed GUI did not start its broker")
            if sys.platform == "win32":
                dispatch = check_adapter([str(runtime / "GeminiCodexMCP.exe")], mailbox)
            else:
                helper = Path(executable).parents[1] / "Frameworks" / "GeminiCodexMCP"
                dispatch = check_adapter([str(helper)], mailbox)
                if (runtime / "desktop_protocol.py").is_file() and (Path("/Applications/Xcode.app").is_dir()
                        or Path("/Library/Developer/CommandLineTools").is_dir()):
                    dispatch = check_adapter(["/usr/bin/python3", "-B", str(runtime / "desktop_protocol.py")], mailbox)
            print("Installed desktop, tool discovery and local STDIO round trip passed.")
            native = DesktopService(data, runtime, codex=cli).native
            verify_relay(native, dispatch, *fixture)
        finally:
            process.terminate()
            process.wait(timeout=20)
            if runtime is not None and runtime.is_dir():
                shutil.rmtree(runtime)


if __name__ == "__main__":
    smoke(Path(sys.argv[1]).resolve(strict=True))
