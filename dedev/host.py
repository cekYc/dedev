"""The sharing side of a session: orders saves into versions and relays them.

Every participant, including the person who shared, connects to this object
through the normal protocol, so all peers run the same sync code. A session
holds one file or a whole folder. Every path has its own version number; a
save or delete is only accepted if it was based on the newest version of
that path, otherwise the peer merges and sends again.
"""
from __future__ import annotations

import asyncio
import base64
import logging
import uuid

from . import files, protocol, workspace

IDLE_TIMEOUT = 60
MAX_OUTBOX = 500
SNAPSHOT_CHUNK = 1024 * 1024
MAX_PRESENCE_FILES = 50
MAX_PRESENCE_RANGES = 20

log = logging.getLogger(__name__)


class Peer:
    def __init__(self, channel: protocol.Channel, name: str, cid: str):
        self.channel, self.name, self.cid = channel, name, cid
        self._outbox: asyncio.Queue = asyncio.Queue()
        self._writer = asyncio.get_running_loop().create_task(self._write_loop())

    def send(self, msg) -> None:
        """Queue a message, or a future that resolves to a list of messages."""
        if self._outbox.qsize() > MAX_OUTBOX:  # peer stopped reading
            self.close()
        else:
            self._outbox.put_nowait(msg)

    def close(self) -> None:
        self._outbox.put_nowait(None)

    async def _write_loop(self) -> None:
        try:
            while True:
                item = await self._outbox.get()
                if item is None:
                    break
                if isinstance(item, asyncio.Future):
                    for msg in await item:
                        await self.channel.send(msg)
                else:
                    await self.channel.send(item)
        except (OSError, ConnectionError):
            pass
        except Exception:
            log.exception("%s için gönderim başarısız", self.name)
        finally:
            self.channel.close()


class Entry:
    """Newest version of one path. ``content`` is None once it was deleted."""
    __slots__ = ("ver", "content", "author", "is_dir")

    def __init__(self, ver: int, content: bytes | None, author: str, is_dir: bool = False):
        self.ver, self.content, self.author, self.is_dir = ver, content, author, is_dir

    @property
    def state(self) -> str:
        return "x" if self.content is None else ("d" if self.is_dir else "f")


def _welcome_frames(welcome: dict, items: list) -> list[dict]:
    """The welcome message plus the initial snapshot (tar.gz) cut into chunks."""
    blob = workspace.pack_snapshot(items) if items else b""
    chunks = [blob[i:i + SNAPSHOT_CHUNK] for i in range(0, len(blob), SNAPSHOT_CHUNK)]
    return [dict(welcome, snap=len(chunks))] + [
        {"t": "snap", "i": i, "data": base64.b64encode(chunk).decode("ascii")}
        for i, chunk in enumerate(chunks)]


def _ranges(value) -> list[list[int]]:
    result = []
    for item in value if isinstance(value, list) else []:
        try:
            start, end = int(item[0]), int(item[1])
        except (TypeError, ValueError, IndexError, KeyError):
            continue
        if 0 <= start <= end < 10_000_000:
            result.append([start, end])
        if len(result) >= MAX_PRESENCE_RANGES:
            break
    return result


def clean_presence(value) -> list[dict]:
    """Validated list of the files a peer has open: [{p, dirty, active, lines}]."""
    result = []
    for item in value if isinstance(value, list) else []:
        if isinstance(item, dict) and isinstance(item.get("p"), str) and len(item["p"]) <= 1024:
            result.append({"p": item["p"], "dirty": bool(item.get("dirty")),
                           "active": bool(item.get("active")), "lines": _ranges(item.get("lines"))})
        if len(result) >= MAX_PRESENCE_FILES:
            break
    return result


class HostSession:
    def __init__(self, engine, code: str, key: bytes, sid: str, kind: str, name: str,
                 contents: dict[str, bytes], owner: str, dirs=()):
        self.engine = engine
        self.code, self.key, self.sid = code, key, sid
        self.kind, self.name = kind, name  # "file" or "folder"; shown to the others
        self.entries: dict[str, Entry] = {rel: Entry(1, data, owner) for rel, data in contents.items()}
        for rel in dirs:
            self.entries[rel] = Entry(1, b"", owner, True)
        self._live = {rel.casefold(): rel for rel in self.entries}  # for case-insensitive disks
        self.peers: dict[str, Peer] = {}
        self.presence: dict[str, list] = {}
        self.owner_cid = ""
        self.closed = False

    def names(self) -> list[str]:
        return [p.name for p in self.peers.values()]

    def _unique_name(self, wanted: str, cid: str) -> str:
        taken = {p.name for c, p in self.peers.items() if c != cid}
        name = " ".join(wanted.split())[:40] or "misafir"
        candidate, n = name, 2
        while candidate in taken:
            candidate, n = f"{name}_{n}", n + 1
        return candidate

    def _broadcast(self, msg: dict, skip: Peer | None = None) -> None:
        for peer in list(self.peers.values()):
            if peer is not skip:
                peer.send(msg)

    def _peers_changed(self) -> None:
        self._broadcast({"t": "peers", "peers": self.names()})

    async def serve(self, channel: protocol.Channel, hello: dict) -> None:
        cid = str(hello.get("cid") or uuid.uuid4().hex)[:64]
        is_owner = hello.get("role") == "host" and not self.owner_cid
        if is_owner:
            self.owner_cid = cid
        old = self.peers.get(cid)
        name = old.name if old else self._unique_name(str(hello.get("name", "")), cid)
        known = hello.get("known") if isinstance(hello.get("known"), dict) else {}
        manifest, items = [], []
        for rel, entry in self.entries.items():
            manifest.append([rel, entry.ver, entry.author, entry.state])
            if entry.state == "f" and known.get(rel) != entry.ver:
                items.append((rel, entry.content))
        presence = {p.name: self.presence[c] for c, p in self.peers.items()
                    if c != cid and self.presence.get(c)}
        welcome = {"t": "welcome", "you": name, "kind": self.kind, "name": self.name,
                   "peers": self.names() + ([] if old else [name]), "entries": manifest,
                   "presence": presence}
        peer = Peer(channel, name, cid)
        # Built in a thread, but queued now: later updates are sent after it.
        peer.send(asyncio.ensure_future(asyncio.to_thread(_welcome_frames, welcome, items)))
        if old:
            old.close()
        self.peers[cid] = peer
        self._peers_changed()
        if cid != self.owner_cid and not old:
            self.engine.notify("Katılım", f"{name}, {self.name} oturumuna katıldı.")
        try:
            while not self.closed:
                msg = await asyncio.wait_for(channel.recv(), IDLE_TIMEOUT)
                kind = msg.get("t")
                if kind in ("save", "delete"):
                    self._on_change(peer, msg)
                elif kind == "presence":
                    self._on_presence(peer, msg)
                elif kind == "ping":
                    peer.send({"t": "pong"})
                elif kind == "bye":
                    break
        except (asyncio.TimeoutError, asyncio.IncompleteReadError, ConnectionError, OSError,
                protocol.ProtocolError):
            pass
        finally:
            peer.close()
            if self.peers.get(cid) is peer:
                del self.peers[cid]
                if self.presence.pop(cid, None):
                    self._broadcast({"t": "presence", "who": name, "files": []})
                if not self.closed:
                    self._peers_changed()
                    if cid != self.owner_cid:
                        self.engine.notify("Ayrılma", f"{name}, {self.name} oturumundan ayrıldı.")

    def _refusal(self, rel, entry: Entry | None, deleting: bool) -> str:
        if not workspace.valid_rel(rel):
            return "geçersiz dosya yolu"
        if self.kind == "file" and (entry is None or deleting):
            return "bu oturumda yalnızca paylaşılan dosya değiştirilebilir"
        if not deleting and (entry is None or entry.content is None):
            same = self._live.get(rel.casefold())
            if same is not None and same != rel:
                return f"aynı adda bir dosya zaten var: {same}"
            if len(self._live) >= workspace.MAX_ENTRIES:
                return "oturumda çok fazla dosya var"
        return ""

    def _on_change(self, peer: Peer, msg: dict) -> None:
        rel = msg.get("p")
        deleting = msg.get("t") == "delete"
        entry = self.entries.get(rel) if isinstance(rel, str) else None
        current = entry.ver if entry is not None else 0
        try:
            parent = int(msg["parent"])
        except (KeyError, TypeError, ValueError):
            parent = -1
        problem = self._refusal(rel, entry, deleting)
        is_dir = bool(msg.get("dir")) and not deleting
        content = None
        if not problem and not deleting:
            if is_dir:
                content = b""
            else:
                try:
                    content = protocol.unpack(msg["content"])
                except (KeyError, protocol.ProtocolError):
                    problem = "bozuk içerik"
                else:
                    if len(content) > files.MAX_FILE_SIZE:
                        problem = "dosya çok büyük (en fazla 10 MB)"
        if problem:
            peer.send({"t": "reject", "p": rel, "ver": current, "refused": problem})
            return
        unchanged = (entry is None or entry.content is None) if deleting else (
            entry is not None and entry.content == content and entry.is_dir == is_dir)
        if parent != current or unchanged:
            # Based on an older version (or nothing to do): the peer merges and tries again.
            peer.send({"t": "reject", "p": rel, "ver": current})
            return
        ver = current + 1
        self.entries[rel] = Entry(ver, content, peer.name, is_dir)
        if content is None:
            self._live.pop(rel.casefold(), None)
        else:
            self._live[rel.casefold()] = rel
        update = {"t": "update", "p": rel, "ver": ver, "parent": parent, "author": peer.name}
        if deleting:
            update["deleted"] = True
        elif is_dir:
            update["dir"] = True
        else:
            update["content"] = msg["content"]
        if workspace.valid_rel(msg.get("from")):  # renamed: lets the others say so
            update["from"] = msg["from"]
        for other in list(self.peers.values()):
            other.send(dict(update, yours=other is peer))
        log.info("%s/%s: v%d (%s)", self.name, rel, ver, peer.name)

    def _on_presence(self, peer: Peer, msg: dict) -> None:
        clean = clean_presence(msg.get("files"))
        if self.presence.get(peer.cid, []) == clean:
            return
        self.presence[peer.cid] = clean
        self._broadcast({"t": "presence", "who": peer.name, "files": clean}, skip=peer)

    def close(self, reason: str = "") -> None:
        if self.closed:
            return
        self.closed = True
        for peer in list(self.peers.values()):
            peer.send({"t": "end", "reason": reason})
            peer.close()
        self.peers.clear()
