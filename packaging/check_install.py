"""Start the installed GUI and verify its packaged MCP adapter with an isolated profile."""

import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from contextlib import closing
from pathlib import Path


def check_adapter(command, mailbox):
    calls = [
        ("initialize", {"protocolVersion": "2025-11-25"}),
        ("tools/list", {}),
        ("tools/call", {"name": "connection_check", "arguments": {}}),
    ]
    data = "".join(json.dumps({"jsonrpc": "2.0", "id": index, "method": name, "params": args}) + "\n"
                   for index, (name, args) in enumerate(calls))
    completed = subprocess.run([*command, "--mailbox", str(mailbox)], input=data,
                               capture_output=True, encoding="utf-8", timeout=45, check=True)
    hello, catalogue, check = [json.loads(line)["result"] for line in completed.stdout.splitlines()]
    assert hello["serverInfo"]["name"] == "gemini-codex-desktop"
    assert {tool["name"] for tool in catalogue["tools"]} == {
        "connection_check", "bind_chat", "send_to_codex", "get_codex_reply"}
    assert json.loads(check["content"][0]["text"])["connected"] is True


def smoke(executable):
    with tempfile.TemporaryDirectory(prefix="Gemini Codex 安装 ") as tmp:
        data = Path(tmp) / "测试环境"
        runtime = None
        env = {**os.environ, "GEMINI_CODEX_HOME": str(data), "CODEX_HOME": str(Path(tmp) / "codex"),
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
                check_adapter([str(runtime / "GeminiCodexMCP.exe")], mailbox)
            else:
                check_adapter([str(Path(executable).parents[1] / "Frameworks" / "GeminiCodexMCP")], mailbox)
                if (runtime / "desktop_protocol.py").is_file() and (Path("/Applications/Xcode.app").is_dir()
                        or Path("/Library/Developer/CommandLineTools").is_dir()):
                    check_adapter(["/usr/bin/python3", "-B", str(runtime / "desktop_protocol.py")], mailbox)
            print("Installed desktop, tool discovery and local STDIO round trip passed.")
        finally:
            process.terminate()
            process.wait(timeout=20)
            if runtime is not None and runtime.is_dir():
                shutil.rmtree(runtime)


if __name__ == "__main__":
    smoke(Path(sys.argv[1]).resolve(strict=True))
