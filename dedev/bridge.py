"""Local bridge for editor extensions (the Dedev VS Code extension).

Newline-delimited JSON over TCP on 127.0.0.1. The engine writes bridge.json
(port and a random token, readable only by the user) into its settings
folder; an extension reads it and has to send the token first. A web page
cannot use the bridge: it cannot read the token, and the first line of an
HTTP request is not a valid hello, so such connections are dropped at once.

extension -> engine
  hello{token, app, folders}                        first message
  folders{folders}                                  workspace folders changed
  editors{files: [{path, dirty, active, lines}]}    open files, sent on every change
  saved{path}                                       a file was saved: look at it now
  req{id, op, ...}                                  state, share, join, start_join, leave,
                                                    apply, ignore, rollback, resolve_delete,
                                                    merge_buffer
engine -> extension
  welcome{version, name}   state{name, code, sessions}   res{id, ok, data | error}
  event{kind: notify | activity | remote | conflict | ask_delete, path, ...}
Events about a file only go to the windows that show it.
"""
from __future__ import annotations

import asyncio
import hmac
import json
import logging
import os
import secrets

from . import __version__, codes, editors
from .host import clean_presence

BRIDGE_PORT = 47870
BRIDGE_FILE = "bridge.json"
HELLO_TIMEOUT = 5
MAX_LINE = 32 * 1024 * 1024  # merge_buffer carries a whole file
MAX_OUTBOX = 2000
MAX_FILES = 200
STATE_DELAY = 0.1

# Bridge request -> (SyncClient/Doc action, extra arguments taken from the request)
ACTIONS = {
    "apply": ("apply_pending", ()),
    "ignore": ("ignore_incoming", ()),
    "rollback": ("rollback", ()),
    "resolve_delete": ("resolve_delete", ("keep",)),
    "merge_buffer": ("merge_buffer", ("text",)),
}

log = logging.getLogger(__name__)


def _norm(path: str) -> str:
    return os.path.normcase(os.path.abspath(path))


def _abs_path(msg: dict) -> str:
    path = msg.get("path")
    if not isinstance(path, str) or not os.path.isabs(path):
        raise ValueError("Geçersiz yol.")
    return os.path.abspath(path)


class Connection:
    """One editor window."""

    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        self.reader, self.writer = reader, writer
        self.app = ""
        self.folders: list[str] = []
        self.files: dict[str, dict] = {}
        self._outbox: asyncio.Queue = asyncio.Queue()
        self._task = asyncio.get_running_loop().create_task(self._write_loop())

    def send(self, msg: dict) -> None:
        if self._outbox.qsize() > MAX_OUTBOX:  # the editor stopped reading
            self.close()
        else:
            self._outbox.put_nowait(msg)

    def close(self) -> None:
        self._outbox.put_nowait(None)

    async def _write_loop(self) -> None:
        try:
            while True:
                msg = await self._outbox.get()
                if msg is None:
                    break
                self.writer.write(json.dumps(msg).encode("ascii") + b"\n")
                await self.writer.drain()
        except (OSError, ConnectionError):
            pass
        finally:
            self.writer.close()

    def set_folders(self, folders) -> None:
        items = folders if isinstance(folders, list) else []
        self.folders = [_norm(f) for f in items if isinstance(f, str) and os.path.isabs(f)][:50]

    def set_files(self, items) -> None:
        result = {}
        for item in items if isinstance(items, list) else []:
            path = item.get("path") if isinstance(item, dict) else None
            if isinstance(path, str) and os.path.isabs(path):
                clean = clean_presence([dict(item, p=path)])
                if clean:
                    result[_norm(path)] = dict(clean[0], path=os.path.abspath(path))
            if len(result) >= MAX_FILES:
                break
        self.files = result

    def covers(self, path: str) -> bool:
        """The window shows this path: inside one of its folders, or open on its own."""
        key = _norm(path)
        return key in self.files or any(
            key == f or key.startswith(f.rstrip(os.sep) + os.sep) for f in self.folders)


class Bridge:
    def __init__(self, engine, folder: str, port: int = BRIDGE_PORT):
        self.engine, self.folder, self.wanted_port = engine, folder, port
        self.token = secrets.token_urlsafe(24)
        self.port: int | None = None
        self.connections: set[Connection] = set()
        self._server: asyncio.AbstractServer | None = None
        self._state_handle = None
        self._requests: set[asyncio.Task] = set()

    @property
    def file(self) -> str:
        return os.path.join(self.folder, BRIDGE_FILE)

    async def start(self) -> None:
        for port in (self.wanted_port, 0):  # a second copy (other profile) gets a free port
            try:
                self._server = await asyncio.start_server(self._handle, "127.0.0.1", port,
                                                          limit=MAX_LINE)
                break
            except OSError:
                if port == 0:
                    raise
        self.port = self._server.sockets[0].getsockname()[1]
        os.makedirs(self.folder, exist_ok=True)
        data = json.dumps({"port": self.port, "token": self.token, "pid": os.getpid(),
                           "version": __version__})
        tmp = self.file + ".tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(data)
        os.replace(tmp, self.file)

    async def stop(self) -> None:
        if self._server is not None:
            self._server.close()
            self._server = None
        for conn in list(self.connections):
            conn.close()
        self.connections.clear()
        try:
            with open(self.file, encoding="utf-8") as f:
                ours = json.load(f).get("token") == self.token
            if ours:
                os.unlink(self.file)
        except (OSError, ValueError, AttributeError):
            pass

    # ------------------------------------------------------------ connections

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            hello = json.loads(await asyncio.wait_for(reader.readline(), HELLO_TIMEOUT))
            token = str(hello.get("token", "")).encode() if isinstance(hello, dict) else b""
            if hello.get("t") != "hello" or not hmac.compare_digest(token, self.token.encode()):
                raise ValueError("bad hello")
        except (ValueError, AttributeError, asyncio.TimeoutError, OSError, ConnectionError):
            writer.close()
            return
        conn = Connection(reader, writer)
        conn.app = str(hello.get("app") or "")[:60]
        conn.set_folders(hello.get("folders"))
        self.connections.add(conn)
        conn.send({"t": "welcome", "version": __version__, "name": self.engine.config.name})
        conn.send(self.state())
        try:
            while True:
                line = await reader.readline()
                if not line:
                    break
                msg = json.loads(line)
                if not isinstance(msg, dict):
                    break
                self._dispatch(conn, msg)
        except (ValueError, OSError, ConnectionError):
            pass
        finally:
            self.connections.discard(conn)
            conn.close()
            if conn.files:
                self.engine.editors_changed()

    def _dispatch(self, conn: Connection, msg: dict) -> None:
        kind = msg.get("t")
        if kind == "editors":
            conn.set_files(msg.get("files"))
            self.engine.editors_changed()
        elif kind == "folders":
            conn.set_folders(msg.get("folders"))
        elif kind == "saved" and isinstance(msg.get("path"), str) and os.path.isabs(msg["path"]):
            self.engine.poke(msg["path"])
        elif kind == "req":  # in a task: joining can take seconds, keep reading meanwhile
            task = asyncio.get_running_loop().create_task(self._request(conn, msg))
            self._requests.add(task)
            task.add_done_callback(self._requests.discard)

    async def _request(self, conn: Connection, msg: dict) -> None:
        rid = msg.get("id")
        try:
            data = await self._run(str(msg.get("op") or ""), msg)
        except Exception as exc:
            if not isinstance(exc, (ValueError, KeyError, OSError)) and \
                    exc.__class__.__name__ not in ("JoinError", "FileProblem", "InvalidCode"):
                log.exception("Köprü isteği başarısız: %s", msg.get("op"))
            conn.send({"t": "res", "id": rid, "ok": False,
                       "error": str(exc) or exc.__class__.__name__})
        else:
            conn.send({"t": "res", "id": rid, "ok": True, "data": data})

    async def _run(self, op: str, msg: dict):
        engine = self.engine
        if op == "state":
            return self.state()
        if op == "share":
            return await engine.share(_abs_path(msg))
        if op == "join":
            return await engine.join(str(msg.get("invite") or ""))
        if op == "start_join":
            return await engine.start_join(int(msg["id"]), _abs_path(msg), bool(msg.get("backup", True)))
        if op == "leave":
            await engine.leave(int(msg["id"]))
            return None
        if op in ACTIONS:
            action, names = ACTIONS[op]
            args = []
            for name in names:
                args.append(bool(msg.get(name)) if name == "keep" else str(msg.get(name) or ""))
            return await engine.file_action(_abs_path(msg), action, *args)
        raise ValueError(f"Bilinmeyen istek: {op}")

    # ----------------------------------------------------------------- state

    def state(self) -> dict:
        return {"t": "state", "name": self.engine.config.name,
                "code": codes.pretty(self.engine.next_code),
                "sessions": [c.info() for c in self.engine.clients.values()]}

    def _send_state(self) -> None:
        self._state_handle = None
        if self.connections:
            state = self.state()
            for conn in list(self.connections):
                conn.send(state)

    def schedule_state(self) -> None:
        if self._state_handle is None:
            self._state_handle = asyncio.get_running_loop().call_later(STATE_DELAY, self._send_state)

    def on_event(self, kind: str, data: dict) -> None:
        """Engine events (called on the engine's loop)."""
        if kind in ("session", "session_removed", "code"):
            self.schedule_state()
        elif kind in ("notify", "activity", "remote_change", "conflict"):
            path = data.get("path")
            if not path:
                return
            event = dict(data, t="event", kind="remote" if kind == "remote_change" else kind)
            for conn in list(self.connections):
                if conn.covers(path):
                    conn.send(event)

    def ask_delete(self, data: dict) -> None:
        for conn in list(self.connections):
            if conn.covers(data["path"]):
                conn.send(dict(data, t="event", kind="ask_delete"))

    # ------------------------------------------------------------ editor state

    def file_state(self, path: str) -> str | None:
        """DIRTY / CLEAN if a window with the extension has the file open, else None."""
        key = _norm(path)
        state = None
        for conn in list(self.connections):
            info = conn.files.get(key)
            if info is not None:
                if info["dirty"]:
                    return editors.DIRTY
                state = editors.CLEAN
        return state

    def covers(self, path: str) -> bool:
        return any(conn.covers(path) for conn in list(self.connections))

    def apps(self) -> tuple[str, ...]:
        return tuple({conn.app.lower() for conn in self.connections if conn.app})

    def open_files(self) -> list[dict]:
        """Open files of all windows (dirty if dirty anywhere)."""
        merged: dict[str, dict] = {}
        for conn in list(self.connections):
            for key, info in conn.files.items():
                seen = merged.get(key)
                if seen is None:
                    merged[key] = dict(info)
                else:
                    seen["dirty"] = seen["dirty"] or info["dirty"]
                    seen["active"] = seen["active"] or info["active"]
                    seen["lines"] = (seen["lines"] + info["lines"])[:20]
        return list(merged.values())
