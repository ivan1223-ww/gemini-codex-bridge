"""Relay text to a user-owned Codex chat without taking ownership of its runtime."""
import hashlib
import os
import re
import secrets
import subprocess
import time
import uuid
from contextlib import closing, contextmanager
from pathlib import Path, PureWindowsPath, PurePosixPath

from codex_session import AppServer, OUTPUT_LIMIT, TurnStopped, resolve_codex, stop_process


CODEX_COLLABORATION = (
    "请独立核对任务的关键前提和建议方案。发现证据冲突、风险或更合适的方案时，请直接提出，"
    "给出依据（代码位置、文档、测试或可复现观察）、替代方案及取舍。"
    "如果某个答案会实质改变需求或实现方向，请把需要确认的问题集中列出，并说明你的建议。"
    "能按合理假设继续的部分请照常完成，注明假设和未验证项。"
)


def chat_id(value):
    match = re.fullmatch(r"(?:codex://(?:threads|chats)/)?([0-9a-fA-F-]{36})/?", value.strip())
    if match:
        try:
            return str(uuid.UUID(match[1]))
        except ValueError:
            pass
    raise ValueError("请粘贴 Codex 聊天 ID 或 codex://threads/ 开头的聊天链接。")


def hashed(value):
    return hashlib.sha256(value.encode()).hexdigest()


def workspace_path(value):
    return PureWindowsPath(value) if PureWindowsPath(value).drive else PurePosixPath(value)


def chat_metadata(thread):
    return {"id": thread["id"], "title": thread.get("name") or "未命名聊天",
            "cwd": thread["cwd"], "model": thread.get("model"), "effort": thread.get("reasoningEffort"),
            "project_id": thread.get("projectId"), "updated": thread.get("updatedAt") or 0}


def workspace_groups(rows, projects):
    """Use Codex membership first, then the closest registered workspace root."""
    names = {project["id"]: project["name"] for project in projects}
    order = {project["id"]: i for i, project in enumerate(projects)}
    roots = sorted(((workspace_path(root["path"]), project["id"])
                    for project in projects for root in project.get("roots", []) if root.get("path")),
                   key=lambda pair: len(pair[0].parts), reverse=True)
    groups = {}
    for row in rows:
        path = workspace_path(row["cwd"])
        identifier = row.get("project_id")
        if identifier not in names:
            identifier = next((key for root, key in roots if path == root or root in path.parents), identifier)
        key = ("project", identifier) if identifier else ("path", path)
        title = names.get(identifier) or path.name or str(path)
        group = groups.setdefault(key, {"key": key, "name": title, "chats": []})
        group["chats"].append(row)
    for group in groups.values():
        group["chats"].sort(key=lambda row: (-row.get("updated", 0), row["title"].casefold(), row["id"]))
    return sorted(groups.values(), key=lambda g: (order.get(g["key"][1], len(order)),
                                                  g["name"].casefold(), str(g["key"])))


class NativeChats:
    def __init__(self, connect, codex=None):
        self.connect = connect
        self.codex = codex
        with closing(connect()) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS native_chats (
                    id TEXT PRIMARY KEY, title TEXT NOT NULL, cwd TEXT NOT NULL, model TEXT, effort TEXT,
                    paused INTEGER NOT NULL DEFAULT 0, code_hash TEXT UNIQUE, code_until REAL,
                    access_hash TEXT UNIQUE
                );
                CREATE TABLE IF NOT EXISTS native_requests (
                    id TEXT PRIMARY KEY, thread TEXT NOT NULL, access_hash TEXT NOT NULL,
                    request_id TEXT NOT NULL, task_hash TEXT NOT NULL, baseline TEXT,
                    status TEXT NOT NULL, result TEXT, UNIQUE(thread, access_hash, request_id)
                );
            """)
            columns = {row[1] for row in db.execute("PRAGMA table_info(native_chats)")}
            if "project_id" not in columns:
                db.execute("ALTER TABLE native_chats ADD COLUMN project_id TEXT")
            if "code_ready" not in columns:
                db.execute("ALTER TABLE native_chats ADD COLUMN code_ready INTEGER NOT NULL DEFAULT 0")

    @contextmanager
    def reader(self, *, catalogue=False):
        server = AppServer(self.codex or resolve_codex(), Path.home(), 60 if catalogue else 12, lambda: False)
        try:
            server.start(experimental=catalogue)
            yield server
        except TurnStopped as error:
            raise ValueError("读取 Codex 聊天超时。请打开原聊天，再试一次。") from error
        finally:
            server.close(stop_process)

    def catalogue(self):
        with self.reader(catalogue=True) as server:
            try:
                projects = list(self.pages(server, "project/list", {"limit": 100}))
            except ValueError as error:
                if not any(word in str(error).lower() for word in ("not found", "unknown", "unsupported")):
                    raise
                projects = []
            threads = self.pages(server, "thread/list", {"limit": 50, "archived": False,
                                                       "sourceKinds": [], "modelProviders": []})
            rows = [chat_metadata(thread) for thread in threads if thread.get("cwd") and not thread.get("ephemeral")]
        with closing(self.connect()) as db, db:
            db.executemany("""UPDATE native_chats SET title=:title,cwd=:cwd,model=:model,
                           effort=:effort,project_id=:project_id WHERE id=:id""", rows)
        return projects, rows

    def attach(self, value):
        identifier = chat_id(value)
        with self.reader() as server:
            thread = server.request("thread/read", {"threadId": identifier, "includeTurns": False})["thread"]
            if thread["id"] != identifier or thread.get("ephemeral") or not thread.get("cwd"):
                raise ValueError("请选择已保存、带有本地工作区的 Codex 聊天。")
            self.latest_turn(server, identifier)  # Check history compatibility before pairing.
        row = chat_metadata(thread)
        with closing(self.connect()) as db, db:
            db.execute("""INSERT INTO native_chats(id,title,cwd,model,effort,project_id)
                VALUES(:id,:title,:cwd,:model,:effort,:project_id)
                ON CONFLICT(id) DO UPDATE SET title=excluded.title,cwd=excluded.cwd,
                model=excluded.model,effort=excluded.effort,project_id=excluded.project_id""", row)
        return identifier

    def chats(self):
        with closing(self.connect()) as db:
            return [dict(row) for row in db.execute("""SELECT id,title,cwd,model,effort,project_id,paused,
                access_hash IS NOT NULL AS linked,
                CASE WHEN code_until < ? THEN 'expired'
                     WHEN code_ready=1 THEN 'ready'
                     WHEN code_hash IS NOT NULL THEN 'waiting' END AS binding_stage
                FROM native_chats ORDER BY rowid DESC""", (time.time(),))]

    def issue(self, identifier):
        code = "chat-" + secrets.token_urlsafe(16)
        with closing(self.connect()) as db, db:
            updated = db.execute("UPDATE native_chats SET code_hash=?,code_until=?,code_ready=0 WHERE id=? AND paused=0",
                                 (hashed(code), time.time() + 600, identifier))
            if not updated.rowcount:
                raise ValueError("请先恢复这个聊天的 Gemini 转接。")
        return code

    def redeem(self, code):
        with closing(self.connect()) as db, db:
            updated = db.execute("""UPDATE native_chats SET code_ready=1 WHERE code_hash=?
                AND code_until>=? AND paused=0""", (hashed(code), time.time()))
            if not updated.rowcount:
                raise ValueError("绑定指令已失效，请重新复制。")
        return {"status": "ready",
                "next_step": "Use the code from the user's message as binding_id. The first task activates the binding."}

    def pause(self, identifier, paused):
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("UPDATE native_chats SET paused=?,code_hash=NULL,code_until=NULL,code_ready=0 WHERE id=?",
                       (int(paused), identifier))
            if paused:
                db.execute("""UPDATE native_requests SET status='detached',result=NULL WHERE thread=?
                    AND status IN ('queued','running','sending','uncertain')""", (identifier,))

    @staticmethod
    def authorized(db, access_hash, *, allow_pending=False):
        row = db.execute("""SELECT id,paused,access_hash FROM native_chats WHERE access_hash=?
            OR (? AND code_hash=? AND code_ready=1 AND code_until>=?)""",
                         (access_hash, allow_pending, access_hash, time.time())).fetchone()
        if not row or row["paused"]:
            raise ValueError("Gemini 转接已暂停或绑定已更换。请在连接助手查看。")
        return row

    @staticmethod
    def latest_turn(server, thread):
        data = server.request("thread/turns/list", {"threadId": thread, "limit": 1,
                              "sortDirection": "desc", "itemsView": "notLoaded"})["data"]
        return data[0] if data else {}

    @staticmethod
    def receipt(row):
        result = {key: row[key] for key in ("id", "status", "result")}
        steps = {
            "queued": "Wait for the same job. If it stays queued, open the original Codex chat and start its queued message.",
            "running": "Check this job again when Codex finishes.",
            "sending": "Delivery has started. Check this same job ID without resending.",
            "uncertain": "Delivery is unconfirmed. Check the original Codex queue and this ID; do not resend.",
            "mixed": "This turn includes manual input. Read its reply privately in Codex.",
            "detached": "The user took over in Codex. Leave this task with them.",
            "stopped": "Codex ended the turn without a confirmed final reply. Check the original chat.",
        }
        if row["status"] in steps:
            result["next_step"] = steps[row["status"]]
        return result

    def send(self, token, task, request_id):
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,80}", request_id) or not task.strip() or "\0" in task:
            raise ValueError("请提供任务正文和稳定的请求编号。")
        if len(task.encode("utf-16-le")) > 24_000:
            raise ValueError("任务过长，请缩短为 12000 个 UTF-16 单元以内。")
        access_hash = hashed(token)
        with closing(self.connect()) as db:
            thread = self.authorized(db, access_hash, allow_pending=True)["id"]

            def existing():
                return db.execute("""SELECT * FROM native_requests WHERE thread=? AND access_hash=?
                    AND request_id=?""", (thread, access_hash, request_id)).fetchone()

            def previous(row):
                if row["task_hash"] != hashed(task):
                    raise ValueError("同一请求编号已用于另一条消息。")
                return self.receipt(row)

            row = existing()
            if row:
                return previous(row)
            with self.reader() as server:
                latest = self.latest_turn(server, thread)
            if latest.get("status") == "inProgress":
                raise ValueError("Codex 正在处理上一条消息。请等它结束后再发送。")
            identifier = uuid.uuid4().hex
            with db:
                db.execute("BEGIN IMMEDIATE")
                binding = self.authorized(db, access_hash, allow_pending=True)
                row = existing()
                if row:
                    return previous(row)
                if binding["access_hash"] != access_hash:
                    db.execute("""UPDATE native_chats SET access_hash=?,code_hash=NULL,code_until=NULL,code_ready=0
                        WHERE id=?""", (access_hash, thread))
                db.execute("INSERT INTO native_requests VALUES (?,?,?,?,?,?,?,NULL)",
                           (identifier, thread, access_hash, request_id, hashed(task), latest.get("id"), "sending"))
            # Keep the durable receipt before the external side effect. A crash must never cause a resend.
            message = f"[Gemini {identifier}]\n{task}\n\nCodex 协作要求\n{CODEX_COLLABORATION}"
            try:
                run = subprocess.run([*(self.codex or resolve_codex()), "queue", "--thread", thread,
                                      "--message", message], capture_output=True, timeout=8,
                                     creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
                status = "queued" if run.returncode == 0 else "uncertain"
            except (subprocess.TimeoutExpired, OSError):
                status = "uncertain"
            with db:
                db.execute("UPDATE native_requests SET status=? WHERE id=? AND status='sending'", (status, identifier))
                self.authorized(db, access_hash)
                return self.receipt(existing())

    def reply(self, token, identifier):
        access_hash = hashed(token)
        with closing(self.connect()) as db:
            thread = self.authorized(db, access_hash)["id"]

            def current():
                row = db.execute("SELECT * FROM native_requests WHERE id=? AND thread=? AND access_hash=?",
                                 (identifier, thread, access_hash)).fetchone()
                if not row:
                    raise ValueError("该请求不属于当前绑定。")
                return row

            row = current()
            if row["status"] not in ("sending", "uncertain", "queued", "running"):
                return self.receipt(row)
            with self.reader() as server:
                outcome = self.find_reply(server, thread, row)
            with db:
                db.execute("BEGIN IMMEDIATE")
                self.authorized(db, access_hash)
                if outcome:
                    db.execute("""UPDATE native_requests SET status=?,result=? WHERE id=?
                        AND status IN ('sending','uncertain','queued','running')""", (*outcome, identifier))
                return self.receipt(current())

    @staticmethod
    def pages(server, method, params):
        cursor = None
        while True:
            args = {**params, "cursor": cursor} if cursor is not None else params
            page = server.request(method, args)
            yield from page["data"]
            cursor = page.get("nextCursor")
            if cursor is None:
                break

    def find_reply(self, server, thread, request):
        turns = self.pages(server, "thread/turns/list", {"threadId": thread, "limit": 20,
                          "sortDirection": "desc", "itemsView": "notLoaded"})
        marker = f"[Gemini {request['id']}]\n"
        for turn in turns:
            if turn["id"] == request["baseline"]:
                break
            entries = self.pages(server, "thread/items/list", {"threadId": thread, "turnId": turn["id"],
                                 "limit": 20, "sortDirection": "asc", "deferOutput": {}})
            found, users, answer = False, 0, None
            for entry in entries:
                item = entry["item"]
                if item["type"] == "userMessage":
                    users += 1
                    found = found or any(x.get("type") == "text" and x.get("text", "").startswith(marker)
                                 for x in item["content"])
                if found and item["type"] == "agentMessage" and item.get("phase") in (None, "final_answer"):
                    answer = item.get("text")
            if not found:
                continue
            if users != 1:
                return "mixed", None
            if turn["status"] == "inProgress":
                return "running", None
            if turn["status"] == "completed" and answer:
                if len(answer) > OUTPUT_LIMIT:
                    answer = answer[:OUTPUT_LIMIT] + "\n（内容已截断，完整回复见 Codex。）"
                return "completed", answer
            return "stopped", None
        return None
