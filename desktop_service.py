"""Local mailbox service for existing native Codex chats."""

import filecmp
import os
import shlex
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from contextlib import closing
from pathlib import Path

from mcp_transport import validate_arguments
from codex_session import resolve_codex
from desktop_protocol import Mailbox, TOOL_SCHEMAS
from native_chats import NativeChats


CONNECTOR_FILES = ("mcp_transport.py", "desktop_protocol.py")


class DesktopService:
    def __init__(self, data, runtime=None, codex=None):
        self.data = Path(data).resolve()
        self.data.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.database = self.data / "desktop.sqlite3"
        self.stopped = threading.Event()
        self.last_mcp = 0
        self.broker_error = ""
        self.broker = None
        self.commandline = None
        self.codex = codex
        with closing(self.connect()) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS settings (name TEXT PRIMARY KEY, value TEXT NOT NULL);
            """)
            db.execute("INSERT OR IGNORE INTO settings VALUES ('instance', ?)", (uuid.uuid4().hex,))
            instance = db.execute("SELECT value FROM settings WHERE name='instance'").fetchone()[0]
            last = db.execute("SELECT value FROM settings WHERE name='last_mcp'").fetchone()
            self.last_mcp = float(last[0]) if last else 0
            path = db.execute("SELECT value FROM settings WHERE name='codex_path'").fetchone()
            self.codex_path = path[0] if path else ""
        directory = Path("/private/tmp") if sys.platform == "darwin" else Path(tempfile.gettempdir())
        self.runtime = Path(runtime) if runtime else directory / f"gemini-codex-{instance}"
        self.runtime = self.runtime.absolute()
        self.mailbox = Mailbox(self.runtime / "mcp.sqlite3")
        self.lock = None
        self.native = NativeChats(self.connect, self.codex or ([self.codex_path] if self.codex_path else None))

    def set_codex_path(self, value):
        command = resolve_codex(value) if value else None
        path = command[0] if command else ""
        with closing(self.connect()) as db, db:
            db.execute("INSERT OR REPLACE INTO settings VALUES ('codex_path', ?)", (path,))
        self.codex_path = path
        self.native.codex = command or self.codex

    def connect(self):
        db = sqlite3.connect(self.database, timeout=3)
        db.row_factory = sqlite3.Row
        return db

    def start(self):
        lock = sqlite3.connect(self.data / "desktop.lock.sqlite3", timeout=0)
        try:
            lock.execute("BEGIN EXCLUSIVE")
        except sqlite3.OperationalError as error:
            lock.close()
            raise ValueError("Gemini + Codex is already running.") from error
        self.lock = lock
        with closing(self.connect()) as db, db:
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='chats'").fetchone():
                db.execute("""UPDATE chats SET linked=0, code_hash=NULL, code_until=NULL
                              WHERE linked<>0 OR code_hash IS NOT NULL OR code_until IS NOT NULL""")
        self.runtime.mkdir(mode=0o700, parents=True, exist_ok=True)
        if self.runtime.is_symlink() or (os.name != "nt" and self.runtime.stat().st_uid != os.getuid()):
            raise ValueError("Invalid local connector directory")
        self.mailbox.initialize()
        self.commandline = self.connector_command()
        self.broker = threading.Thread(target=self.run_broker, daemon=True)
        self.broker.start()

    def run_broker(self):
        try:
            self.mailbox.receive(self.dispatch, self.stopped)
        except (OSError, sqlite3.Error) as error:
            self.broker_error = str(error)

    def close(self):
        self.stopped.set()
        if self.broker is not None:
            self.broker.join(timeout=1)
        if self.lock is not None:
            self.lock.close()
            self.lock = None

    def dispatch(self, name, arguments):
        if name not in TOOL_SCHEMAS:
            raise ValueError("Unknown desktop tool")
        validate_arguments(TOOL_SCHEMAS[name], arguments)
        now = time.time()
        if now - self.last_mcp >= 3:
            with closing(self.connect()) as db, db:
                db.execute("INSERT OR REPLACE INTO settings VALUES ('last_mcp', ?)", (str(now),))
        self.last_mcp = now
        if name == "connection_check":
            return {"connected": True, "next_step": "Bind this Gemini chat using a code from the desktop app."}
        if name == "bind_chat":
            return self.native.redeem(arguments["code"].strip())
        if name == "send_to_codex":
            return self.native.send(arguments["binding_id"], arguments["task"], arguments["request_id"])
        if name == "get_codex_reply":
            return self.native.reply(arguments["binding_id"], arguments["job_id"])
        raise ValueError("Unknown desktop tool")

    def connector_command(self):
        if self.commandline:
            return self.commandline
        source = Path(getattr(sys, "_MEIPASS", Path(__file__).parent))
        if sys.platform == "darwin":
            for name in CONNECTOR_FILES:
                self.install(source / name, executable=False)
            command = ["/usr/bin/python3", "-B", str(self.runtime / "desktop_protocol.py")]
            helper = source / "GeminiCodexMCP"
            if helper.is_file() and not Path("/Library/Developer/CommandLineTools").is_dir() and not Path(
                    "/Applications/Xcode.app").is_dir():
                command = [str(self.install(helper, executable=True))]
        elif getattr(sys, "frozen", False):
            command = [str(self.install(source / "GeminiCodexMCP.exe", executable=True))]
        else:
            command = [sys.executable, "-B", str(source / "desktop_protocol.py")]
        full = [*command, "--mailbox", str(self.mailbox.path)]
        return subprocess.list2cmdline(full) if os.name == "nt" else shlex.join(full)

    def install(self, source, executable):
        target = self.runtime / source.name
        if target.is_file() and not target.is_symlink() and filecmp.cmp(source, target, shallow=False):
            return target
        with tempfile.NamedTemporaryFile(dir=self.runtime, delete=False) as stream:
            staged = Path(stream.name)
            try:
                with source.open("rb") as origin:
                    shutil.copyfileobj(origin, stream)
                stream.close()
                staged.chmod(0o700 if executable else 0o600)
                staged.replace(target)
            finally:
                if staged.exists():
                    staged.unlink()
        return target
