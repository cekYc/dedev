"""Keeps local files in sync with a session: one shared file or a whole folder.

Every path of the session is a Doc with three versions (None: the path does
not exist in that version):
  base - the version the local file is derived from (the common ancestor)
  head - the newest version known from the session
  disk - what is on disk now (as last seen or written by us)

When somebody else saves a file:
  * the local file is updated directly if the user is not editing it, or
  * the new version is written as a side file when the user's editor shows
    unsaved changes: next to it as a_melih.py or, in shadow mode, as
    .dedev/gelen/a_melih.py where compilers and linters never see it. The user
    keeps working on a.py; on the next save both are merged (three-way, using
    base) into a.py and the side files are removed.
When the user saves, the file is merged with anything newer and sent. In a
folder session new, renamed and deleted files and folders are sent too; a
file somebody deleted is only removed here after asking if it may have unsaved
changes. Before every automatic merge the user's version is copied to
.dedev/history so the merge can be undone.
"""
from __future__ import annotations

import asyncio
import base64
import binascii
import itertools
import logging
import os
import time
import uuid

from . import codes, discovery, editors, files, history, merge, protocol, workspace
from .config import POLICY_DIRECT, POLICY_SIDE, SIDE_SHADOW
from .host import clean_presence

POLL_INTERVAL = 0.25
FULL_CHECK_INTERVAL = 3.0
HOT_SECONDS = 10.0       # recently changed files are checked on every poll, not only on scans
PING_INTERVAL = 15
IDLE_TIMEOUT = 60
WELCOME_TIMEOUT = 120    # packing a big folder can take a while
MAX_CANDIDATES = 8
MAX_SNAPSHOT_CHUNKS = 400
PRESENCE_INTERVAL = 0.2
PUBLISH_INTERVAL = 0.1
MERGE_UNDO_SECONDS = 600
TOO_BIG = "dosya çok büyük (en fazla 10 MB)"

log = logging.getLogger(__name__)
_ids = itertools.count(1)
_UNSET = object()


class JoinError(Exception):
    pass


def spawn(coro) -> asyncio.Task:
    task = asyncio.get_running_loop().create_task(coro)
    task.add_done_callback(_report_failure)
    return task


def _report_failure(task: asyncio.Task) -> None:
    if not task.cancelled() and task.exception() is not None:
        log.error("Görev hata verdi", exc_info=task.exception())


def _names(items, limit: int = 3) -> str:
    items = list(items)
    text = ", ".join(items[:limit])
    return text + (f" ve {len(items) - limit} dosya daha" if len(items) > limit else "")


class Doc:
    """Sync state of one path of the session."""

    def __init__(self, client: "SyncClient", rel: str, is_dir: bool = False):
        self.client, self.rel, self.is_dir = client, rel, is_dir
        self.head_ver, self.head, self.head_author = 0, None, ""
        self.base_ver, self.base = 0, None
        self.disk: bytes | None = None
        self.inflight: tuple[int, bytes | None] | None = None
        self.candidates: list[bytes] = []  # older texts the editor may still be based on
        self.side_files: dict[str, str] = {}
        self.authors: set[str] = set()     # who saved since base
        self.conflict = False
        self.merge_files: dict[str, str] = {}  # inputs for a merge editor while in conflict
        self.pending_delete = ""           # who deleted it, while the user decides
        self.refused = ""                  # why the session did not take this path
        self.renamed_from = ""             # sent along with the next save
        self.buffer_merged = False         # the editor buffer already contains head
        self.last_merge: tuple[float, str] | None = None
        self.sig = None
        self.pending_sig = _UNSET

    # ---------------------------------------------------------------- helpers

    @property
    def path(self) -> str:
        return self.client.local_path(self.rel)

    @property
    def label(self) -> str:
        return self.client.label(self.rel)

    @property
    def engine(self):
        return self.client.engine

    def read_local(self) -> bytes | None:
        if self.is_dir:
            return b"" if os.path.isdir(self.path) else None
        return files.read_file(self.path)

    def observe(self, sig) -> str | None:
        """Feed the file's stat signature; "changed" or "gone" once it is stable."""
        if sig == self.sig:
            self.pending_sig = _UNSET
            return None
        if sig != self.pending_sig:
            self.pending_sig = sig  # still being written: look again next time
            return None
        self.sig, self.pending_sig = sig, _UNSET
        return "gone" if sig is None else "changed"

    def info(self) -> dict | None:
        """What the UI shows for this file, or None if there is nothing to show."""
        data: dict = {}
        if self.side_files:
            data["pending"] = [{"author": a, "path": p} for a, p in sorted(self.side_files.items())]
        if self.conflict:
            data["conflict"] = True
            if self.merge_files:
                data["merge"] = dict(self.merge_files)
        if self.pending_delete:
            data["deleted_by"] = self.pending_delete
        if self.buffer_merged:
            data["buffer_merged"] = True
        if self.last_merge and time.time() - self.last_merge[0] < MERGE_UNDO_SECONDS:
            data["merged"] = {"time": self.last_merge[0], "who": self.last_merge[1]}
        if self.refused:
            data["refused"] = self.refused
        if data:
            data["path"] = self.path
        return data or None

    def _theirs(self) -> str:
        return ", ".join(sorted(self.authors)) or self.head_author or "gelen"

    # --------------------------------------------------------------- incoming

    async def on_update(self, ver: int, content: bytes | None, author: str, yours: bool,
                        renamed_from: str = "") -> None:
        if ver <= self.head_ver:
            return
        self.head_ver, self.head, self.head_author = ver, content, author
        if yours:  # our own change, accepted by the session
            self.inflight = None
            self.base_ver, self.base = ver, content
            self.authors.clear()
            if self.disk != content:
                await self.process_local()  # saved again in the meantime
            return
        self.authors.add(author)
        self.client.activity(self, author)
        if self.inflight is None and self.client.started:
            await self.remote_changed(renamed_from)

    async def on_reject(self, msg: dict) -> None:
        # Our change was based on an outdated version: merge with the newest and resend.
        self.inflight = None
        if msg.get("refused"):
            self.refused = str(msg["refused"])[:200]
            self.engine.log(f"{self.label} oturuma gönderilemedi: {self.refused}", "warn")
            return
        await self.process_local()

    async def remote_changed(self, renamed_from: str = "") -> None:
        current = self.read_local()
        if current is not None and current != self.disk:
            self.disk = current  # a save we have not processed yet
        if self.head is not None:
            self.pending_delete = ""
        if self.conflict:
            if self.head is not None and not self.is_dir:
                self.write_side()  # the user is resolving; just show the newest version
            return
        if self.disk != self.base:
            await self.process_local()  # unsent local change: merge right away
            return
        if self.head is None:
            await self.remote_deleted()
        elif self.disk is None or self.is_dir:
            self.apply_head(renamed_from)  # nothing local to protect
        elif await self.editing():
            side, created = self.write_side()
            if created:
                self.engine.notify(
                    f"{self.head_author} kaydetti",
                    f"{self.label} dosyasında kaydedilmemiş değişikliklerin olabilir. Gelen "
                    f"sürüm {self.client.short(side)} dosyasına yazıldı; {self.label} "
                    "dosyasını kaydettiğinde ikisi birleştirilecek.", path=self.path, kind="side")
        else:
            self.apply_head(renamed_from)

    async def editing(self) -> bool:
        policy = self.engine.config.policy
        if policy == POLICY_SIDE:
            return True
        if policy == POLICY_DIRECT:
            return False
        state = await asyncio.to_thread(self.engine.file_state, self.path)
        return state in (editors.DIRTY, editors.OPEN)

    async def remote_deleted(self) -> None:
        """Somebody deleted it: ask first while it may have unsaved changes here."""
        if self.disk is not None and not self.is_dir and self.engine.config.policy != POLICY_DIRECT:
            state = await asyncio.to_thread(self.engine.file_state, self.path)
            if state in (editors.DIRTY, editors.OPEN):
                if not self.pending_delete:
                    self.pending_delete = self.head_author or "biri"
                    self.engine.ask_delete(self.client, self)
                return
        self.apply_delete()

    def apply_head(self, renamed_from: str = "") -> None:
        previous = self.disk
        if self.is_dir:
            self.make_dir()
        elif not self.write_main(self.head):
            self.client.queue("local", self.rel)
            return
        if previous is not None and not self.is_dir:
            self.candidates = (self.candidates + [previous])[-MAX_CANDIDATES:]
        who = self._theirs()
        self.base_ver, self.base = self.head_ver, self.head
        self.authors.clear()
        self.drop_side_files()
        self.pending_delete = ""
        self.buffer_merged = False
        if self.is_dir:
            return
        if renamed_from:
            self.engine.log(f"{self.client.label(renamed_from)} → {self.label} "
                            f"({who} yeniden adlandırdı).")
        elif previous is None:
            self.engine.log(f"{self.label} oluşturuldu ({who}).")
        else:
            self.engine.log(f"{self.label} güncellendi ({who} kaydetti).")
        self.client.changed_lines(self, previous, self.head, who)

    def apply_delete(self) -> None:
        who = self.head_author or "biri"
        existed = self.disk is not None
        if existed and not self.remove_main():
            self.client.queue("local", self.rel)  # saved again meanwhile
            return
        self.pending_delete = ""
        self.base_ver, self.base = self.head_ver, None
        self.authors.clear()
        self.drop_side_files()
        if existed:
            what = "klasörü" if self.is_dir else "dosyası"
            self.engine.log(f"{self.label} {what} silindi ({who} sildi).")

    # ------------------------------------------------------------------ local

    async def process_local(self) -> None:
        """Merge the local file with the newest version if needed, then send it."""
        c = self.client
        if self.inflight is not None or c.state != "online" or not c.started or self.refused:
            return
        mine = self.disk
        if mine is None:
            await self._send_delete()
            return
        if self.is_dir:
            if self.head is None:
                self.inflight = (self.head_ver, b"")
                await c.send({"t": "save", "p": self.rel, "parent": self.head_ver, "dir": True})
            else:
                self.base_ver, self.base = self.head_ver, self.head
            return
        if self.conflict:
            if merge.has_conflict_markers(mine):
                self.engine.notify("Çakışma", f"{self.label} hâlâ çakışma işaretleri "
                                   "(<<<<<<< ======= >>>>>>>) içeriyor. Düzenleyip tekrar kaydet.",
                                   path=self.path, kind="markers")
                return
            self.conflict = False
            self.drop_merge_files()
        self.pending_delete = ""

        base = self.base
        if self.candidates and base is not None:
            base = await asyncio.to_thread(self._pick_base, mine)
        ours, theirs = f"{c.name} (senin)", self._theirs()
        if self.head is None or (base == self.base and self.base_ver == self.head_ver):
            result, conflicts = mine, 0
            if self.head is None and self.base_ver != self.head_ver and self.base is not None:
                self.engine.notify("Dosya geri getirildi", f"{theirs}, {self.label} dosyasını sildi "
                                   "ama sende kaydedilmiş değişiklikler vardı; dosya senin sürümünle "
                                   "geri getirildi.", path=self.path, kind="restored")
        elif files.is_binary(mine) or files.is_binary(self.head):
            result, conflicts = mine, 0  # cannot be merged: ours wins, theirs is kept
            history.save(c.root, c.hist_rel(self.rel), self.head, history.IGNORED)
            self.engine.notify("Birleştirilemedi", f"{self.label}: {theirs} ile ikiniz de "
                               "değiştirdiniz ve dosya metin değil. Senin sürümün gönderildi; "
                               f"{theirs} sürümü .dedev/history içinde.", path=self.path, kind="binary")
        else:
            merged = await asyncio.to_thread(merge.merge3, base or b"", mine, self.head, ours, theirs)
            result, conflicts = merged.content, merged.conflicts

        if result != mine:
            history.save(c.root, c.hist_rel(self.rel), mine, history.MERGE)
            if not self.write_main(result):
                c.queue("local", self.rel)  # saved again while merging
                return
            self.candidates = [] if conflicts else [mine]
            if not conflicts:
                self.last_merge = (time.time(), theirs)
                c.changed_lines(self, mine, result, theirs)
        else:
            self.candidates = []

        merged_with = sorted(self.authors)
        if self.base_ver != self.head_ver:
            self.drop_side_files()
            self.base_ver, self.base = self.head_ver, self.head
            self.authors.clear()
        self.buffer_merged = False
        if conflicts:
            self.conflict = True
            self.write_merge_files(base or b"", mine, self.head, ours, theirs)
            self.engine.notify(
                "Çakışma!",
                f"{self.label}: aynı satırlar farklı değiştirildi ({conflicts} yer). "
                "<<<<<<< ve >>>>>>> arasındaki bölümleri düzenleyip kaydet.", path=self.path,
                kind="conflict")
            c.conflict_event(self)
            return
        if result != mine and merged_with:
            self.engine.notify("Birleştirildi", f"{self.label}: değişikliklerin "
                               f"{', '.join(merged_with)} ile birleştirildi.", path=self.path,
                               kind="merged",
                               actions=[{"label": "Birleştirmeyi Geri Al", "op": "rollback"}])
        elif result != mine:
            self.engine.log(f"{self.label}: düzenleyicin eski bir sürümü kaydetti; gelen "
                            "değişiklikler korunarak birleştirildi.")
        if result == self.head:
            return
        self.inflight = (self.head_ver, result)
        msg = {"t": "save", "p": self.rel, "parent": self.head_ver, "content": protocol.pack(result)}
        if self.renamed_from:
            msg["from"], self.renamed_from = self.renamed_from, ""
        await c.send(msg)

    async def _send_delete(self) -> None:
        if self.head is None:  # gone from the session too (or was never there)
            self.base_ver, self.base = self.head_ver, None
            self.drop_side_files()
            return
        if self.base_ver != self.head_ver and not self.is_dir:
            # A newer version from someone else was waiting: keep a copy of it.
            history.save(self.client.root, self.client.hist_rel(self.rel), self.head, history.DELETED)
        self.drop_side_files()
        self.conflict = False
        self.drop_merge_files()
        self.inflight = (self.head_ver, None)
        await self.client.send({"t": "delete", "p": self.rel, "parent": self.head_ver})

    def _pick_base(self, mine: bytes) -> bytes:
        """The version the user's editor buffer was most likely based on.

        Normally that is ``base``. But if we replaced the file while the editor
        held unsaved changes (it could not reload), the user's save is based on
        an older text; picking the closest one keeps the others' changes.
        """
        best, best_size = self.base, None
        for candidate in [self.base] + self.candidates[::-1]:
            size = merge.diff_size(candidate, mine)
            if best_size is None or size < best_size:
                best, best_size = candidate, size
        return best

    # ------------------------------------------------------------ user actions

    async def apply_pending(self) -> None:
        if self.conflict:
            self.engine.notify("Çakışma", f"Önce {self.label} içindeki çakışmaları çözüp kaydet.",
                               path=self.path, kind="markers")
            return
        if self.pending_delete:
            self.apply_delete()
            return
        current = self.read_local()
        if current is not None and current != self.disk:
            self.disk = current
        if self.disk != self.base:
            await self.process_local()
        elif self.base_ver != self.head_ver:
            if self.head is None:
                self.apply_delete()
            else:
                self.apply_head()
        else:
            self.engine.log(f"{self.label}: bekleyen değişiklik yok.")

    async def ignore_incoming(self) -> None:
        """Keep our version: the waiting one is dropped (a copy stays in the history)."""
        if self.head is None or self.base_ver == self.head_ver or self.conflict:
            self.engine.log(f"{self.label}: yok sayılacak bekleyen sürüm yok.")
            return
        who = self._theirs()
        history.save(self.client.root, self.client.hist_rel(self.rel), self.head, history.IGNORED)
        self.drop_side_files()
        self.candidates = []
        self.base_ver, self.base = self.head_ver, self.head
        self.authors.clear()
        self.buffer_merged = False
        current = self.read_local()
        if current is not None:
            self.disk = current
        self.engine.notify("Yok sayıldı", f"{self.label}: {who} sürümü yok sayıldı, senin sürümün "
                           "geçerli. Onun sürümü .dedev/history içinde duruyor.", path=self.path,
                           kind="ignored")
        await self.process_local()

    async def rollback(self) -> None:
        """Undo the last automatic merge: the version before it is restored and sent."""
        root, rel = self.client.root, self.client.hist_rel(self.rel)
        backup = history.latest(root, rel, history.MERGE)
        content = files.read_file(backup) if backup else None
        if content is None:
            raise ValueError(f"{self.label} için geri alınacak bir birleştirme yok.")
        current = self.read_local()
        if current is not None and current != content:
            history.save(root, rel, current, history.ROLLBACK)
        files.write_file(self.path, content)
        files.remove_file(backup)  # a second undo goes one merge further back
        self.disk = content
        self.sig, self.pending_sig = files.stat_signature(self.path), _UNSET
        self.candidates = []  # a deliberate new version, not a stale editor buffer
        self.last_merge = None
        self.engine.notify("Geri alındı", f"{self.label}: son birleştirme geri alındı, önceki "
                           "sürüm herkese gönderiliyor.", path=self.path, kind="rolled_back")
        await self.process_local()

    async def resolve_delete(self, keep: bool) -> None:
        if not self.pending_delete:
            return
        who, self.pending_delete = self.pending_delete, ""
        if not keep:
            self.apply_delete()
            return
        self.base_ver, self.base = self.head_ver, None  # bring it back for everyone
        current = self.read_local()
        if current is not None:
            self.disk = current
        self.engine.log(f"{self.label}: {who} silmişti, senin kopyan korundu ve geri getirildi.")
        await self.process_local()

    async def merge_buffer(self, text: str) -> dict:
        """Merge the waiting version into unsaved editor text (the editor keeps it unsaved)."""
        if self.head is None or self.base_ver == self.head_ver:
            return {"text": text, "conflicts": 0, "changed": False}
        mine = text.encode("utf-8")
        base = self._pick_base(mine) if self.candidates and self.base is not None else (self.base or b"")
        merged = await asyncio.to_thread(merge.merge3, base, mine, self.head,
                                         f"{self.client.name} (senin)", self._theirs())
        try:
            out = merged.content.decode("utf-8")
        except UnicodeDecodeError:
            raise ValueError("Yalnızca UTF-8 dosyalar düzenleyicide birleştirilebilir.") from None
        if out != text:
            history.save(self.client.root, self.client.hist_rel(self.rel), mine, history.MERGE)
        # The next save is based on head: let _pick_base find it.
        self.candidates = (self.candidates + [self.head])[-MAX_CANDIDATES:]
        self.buffer_merged = True
        if merged.conflicts:
            self.conflict = True  # nothing with markers is sent
        return {"text": out, "conflicts": merged.conflicts, "changed": out != text}

    # ------------------------------------------------------------------ files

    def _check_inside(self) -> None:
        if self.client.kind == "folder" and not self.client.inside(self.path):
            raise files.FileProblem(f"{self.rel} paylaşılan klasörün dışını gösteriyor.")

    def write_main(self, content: bytes) -> bool:
        """Write the local file unless the user saved something we have not seen."""
        current = files.read_file(self.path)
        if current is not None and current != self.disk:
            return False
        self._check_inside()
        files.write_file(self.path, content)
        self.disk = content
        self.sig, self.pending_sig = files.stat_signature(self.path), _UNSET
        return True

    def make_dir(self) -> None:
        self._check_inside()
        os.makedirs(self.path, exist_ok=True)
        self.disk = b""
        self.client.saw_dir(self.rel)

    def remove_main(self) -> bool:
        """Delete the local file unless the user saved something we have not seen."""
        if self.is_dir:
            try:
                os.rmdir(self.path)
            except OSError:
                pass  # still holds files kept or ignored here: leave it
            self.disk = None
            return True
        current = files.read_file(self.path)
        if current is not None and current != self.disk:
            return False
        files.remove_file(self.path)
        self.disk = None
        self.sig, self.pending_sig = None, _UNSET
        self.client.prune_dirs(self.rel)
        return True

    def write_side(self) -> tuple[str, bool]:
        """Write the newest version to a_<author>.py; returns (path, newly created)."""
        author = self.head_author or "gelen"
        path = self.side_files.get(author)
        created = path is None
        if created:
            taken = set(self.side_files.values())
            for index in itertools.count(1):
                path = self.client.side_path(self.path, author, index)
                if path not in taken and (path in self.client.side_paths or not os.path.exists(path)):
                    break
            self.side_files[author] = path
            self.client.side_paths.add(path)
        files.write_file(path, self.head)
        return path, created

    def drop_side_files(self) -> None:
        for path in self.side_files.values():
            files.remove_file(path)
        self.side_files.clear()

    def write_merge_files(self, base: bytes, mine: bytes, theirs: bytes, ours_label: str,
                          theirs_label: str) -> None:
        """Inputs of a three-way merge editor (VS Code) for the current conflict."""
        rel = self.client.hist_rel(self.rel)
        folder = workspace.local_path(workspace.meta_dir(self.client.root, "merge"), rel)
        stem, ext = os.path.splitext(os.path.basename(rel))
        paths = {key: os.path.join(os.path.dirname(folder), f"{stem}.{key}{ext}")
                 for key in ("base", "ours", "theirs")}
        for key, content in (("base", base), ("ours", mine), ("theirs", theirs)):
            files.write_file(paths[key], content)
        self.merge_files = dict(paths, ours_label=ours_label, theirs_label=theirs_label)

    def drop_merge_files(self) -> None:
        for key in ("base", "ours", "theirs"):
            if key in self.merge_files:
                files.remove_file(self.merge_files[key])
        self.merge_files = {}


class SyncClient:
    def __init__(self, engine, *, code: str, key: bytes, sid: str, addresses, role: str,
                 name: str, rediscover: bool = False, preload: workspace.Tree | None = None):
        self.engine = engine
        self.id = next(_ids)
        self.code, self.key, self.sid = code, key, sid
        self.addresses = list(addresses)
        self.rediscover = rediscover
        self.role = role
        self.wanted_name = self.name = name
        self.cid = uuid.uuid4().hex

        self.kind = "file"                 # or "folder"
        self.file_name = ""                # name of the shared file or folder
        self.path: str | None = None       # the local file, or the local folder
        self.root: str | None = None       # where .dedev lives (the file's folder in file sessions)
        self.started = False
        self.peers: list[str] = []
        self.presence: dict[str, list] = {}  # others' open files: name -> [{p, dirty, active, lines}]
        self.state = "connecting"  # connecting, online, offline, ended
        self.end_reason = ""

        self.docs: dict[str, Doc] = {}
        self.side_paths: set[str] = set()
        self.scanner: workspace.Scanner | None = None
        self._seen_dirs: set[str] = set()
        self._safe_dirs: dict[str, bool] = {}
        self._hot: dict[str, float] = {}
        self._open: set[str] = set()
        self._warned: set[str] = set()
        self._my_presence: list = []
        self._presence_sent: list | None = None
        self._presence_task: asyncio.Task | None = None
        self._publish_handle = None

        self._events: asyncio.Queue = asyncio.Queue()
        self._channel: protocol.Channel | None = None
        self._tasks: list[asyncio.Task] = []
        self._welcomed = asyncio.get_running_loop().create_future()
        self._last_full_check = 0.0
        if preload is not None:  # the sharer: its own files are the session's first versions
            for rel, content in preload.files.items():
                self._preload(rel, content, preload.sigs.get(rel))
            for rel in preload.dirs:
                self._preload(rel, b"", None, is_dir=True)

    def _preload(self, rel: str, content: bytes, sig, is_dir: bool = False) -> None:
        doc = self._doc(rel, is_dir)
        doc.head_ver = doc.base_ver = 1
        doc.head = doc.base = doc.disk = content
        doc.head_author = self.name
        doc.sig = sig

    # ------------------------------------------------------------------ public

    async def connect(self) -> None:
        """Connect and wait for the session's welcome (raises JoinError)."""
        self._tasks.append(spawn(self._process_events()))
        self._tasks.append(spawn(self._connection_loop()))
        await self._welcomed

    async def start(self, path: str, backup: bool = True) -> None:
        done = asyncio.get_running_loop().create_future()
        await self._events.put(("start", os.path.abspath(path), backup, done))
        await done

    async def apply_pending(self, rel: str | None = None) -> None:
        await self._events.put(("apply", rel))

    async def run(self, action: str, rel: str | None, *args):
        """Run a Doc action (ignore_incoming, rollback, ...) in the event order."""
        done = asyncio.get_running_loop().create_future()
        await self._events.put(("action", action, rel, args, done))
        return await done

    def poke(self, rel: str) -> None:
        """An editor saved ``rel``: look at it now instead of on the next scan."""
        if not self.started:
            return
        if rel not in self.docs:
            if self.kind != "folder" or self.scanner.ignored(rel):
                return
            self._doc(rel)
        self._hot[rel] = time.monotonic() + HOT_SECONDS
        self.queue("local", rel, True)

    def set_open(self, rels: set[str]) -> None:
        self._open = set(rels)

    def set_presence(self, items: list) -> None:
        if items == self._my_presence:
            return
        self._my_presence = items
        if self._presence_task is None or self._presence_task.done():
            self._presence_task = spawn(self._send_presence())

    async def close(self) -> None:
        if self.state == "ended":
            return
        self.state = "ended"
        channel = self._channel
        if channel is not None:
            try:
                await asyncio.wait_for(channel.send({"t": "bye"}), 2)
            except Exception:
                pass
            channel.close()
        for task in self._tasks:
            task.cancel()
        self._publish(now=True)

    def info(self) -> dict:
        level, status = self._status()
        details = {}
        for rel, doc in self.docs.items():
            data = doc.info()
            if data:
                details[rel] = data
        presence = {}
        if self.started:
            for who, items in self.presence.items():
                shown = [dict(item, path=self.local_path(item["p"])) for item in items
                         if self.kind == "file" or workspace.valid_rel(item["p"])]
                if shown and who != self.name:
                    presence[who] = shown
        return {
            "id": self.id, "role": self.role, "kind": self.kind, "file": self.file_name,
            "path": self.path, "root": self.root, "code": codes.pretty(self.code),
            "peers": list(self.peers), "name": self.name, "level": level, "status": status,
            "side_files": sorted(p for d in self.docs.values() for p in d.side_files.values()),
            "invite": self.engine.invite(self.code) if self.role == "host" else "",
            "count": sum(1 for d in self.docs.values() if not d.is_dir and d.head is not None),
            "files": details, "presence": presence,
        }

    # --------------------------------------------------------- paths & helpers

    def local_path(self, rel: str) -> str:
        if self.kind == "file":
            return self.path or ""
        return workspace.local_path(self.path or "", rel)

    def rel_for(self, path: str) -> str | None:
        """Session path of a local file of this session (None if it is not part of it)."""
        if not self.started:
            return None
        if self.kind == "file":
            same = os.path.normcase(os.path.abspath(path)) == os.path.normcase(self.path)
            return next(iter(self.docs), None) if same else None
        rel = workspace.rel_path(self.path, path)
        if rel is None or not workspace.valid_rel(rel):
            return None
        if rel not in self.docs and self.scanner.ignored(rel):
            return None
        return rel

    def label(self, rel: str) -> str:
        return self.file_name if self.kind == "file" else rel

    def hist_rel(self, rel: str) -> str:
        """Path used under .dedev/ (history, merge inputs)."""
        return os.path.basename(self.path) if self.kind == "file" else rel

    def short(self, path: str) -> str:
        """A path as shown to the user: relative to the shared folder (or .dedev/...)."""
        rel = workspace.rel_path(self.root, path) if self.root else None
        if rel and (self.kind == "folder" or rel.startswith(workspace.META_DIR + "/")):
            return rel
        return os.path.basename(path)

    def inside(self, path: str) -> bool:
        """Writing ``path`` stays inside the shared folder (no link leads out of it)."""
        folder = os.path.dirname(path)
        safe = self._safe_dirs.get(folder)
        if safe is None:
            safe = self._safe_dirs[folder] = workspace.is_inside(self.root, path)
        return safe

    def side_path(self, path: str, author: str, index: int) -> str:
        if self.engine.config.side_mode == SIDE_SHADOW:
            workspace.meta_dir(self.root)
            return files.shadow_side_path(self.root, path, author, index)
        return files.side_path(path, author, index)

    def saw_dir(self, rel: str) -> None:
        self._seen_dirs.add(rel)

    def prune_dirs(self, rel: str) -> None:
        """Remove folders left empty by a deletion if the session deleted them too."""
        parts = rel.split("/")[:-1]
        while parts and self.kind == "folder":
            doc = self.docs.get("/".join(parts))
            if doc is None or not doc.is_dir or doc.head is not None:
                return
            try:
                os.rmdir(doc.path)
            except OSError:
                return
            parts.pop()

    def queue(self, *event) -> None:
        self._events.put_nowait(event)

    async def send(self, msg: dict) -> None:
        channel = self._channel
        if channel is None:
            return  # resent after reconnecting (see _on_welcome)
        try:
            await channel.send(msg)
        except (OSError, ConnectionError):
            channel.close()

    def activity(self, doc: Doc, author: str) -> None:
        self.engine.emit("activity", session=self.id, path=doc.path, file=doc.label, author=author)

    def changed_lines(self, doc: Doc, old: bytes | None, new: bytes | None, who: str) -> None:
        ranges = []
        if (old is not None and new is not None and len(new) < 1024 * 1024
                and not files.is_binary(new)):
            ranges = merge.changed_ranges(old, new)
        self.engine.emit("remote_change", session=self.id, path=doc.path, file=doc.label,
                         author=who, ranges=ranges)

    def conflict_event(self, doc: Doc) -> None:
        self.engine.emit("conflict", session=self.id, path=doc.path, file=doc.label,
                         merge=dict(doc.merge_files))

    def _doc(self, rel: str, is_dir: bool = False) -> Doc:
        doc = self.docs[rel] = Doc(self, rel, is_dir)
        return doc

    def _find(self, rel: str | None) -> Doc:
        if rel is None and self.kind == "file" and self.docs:
            return next(iter(self.docs.values()))
        doc = self.docs.get(rel) if rel is not None else None
        if doc is None:
            raise ValueError("Bu dosya oturumda değil.")
        return doc

    def _side_rels(self) -> frozenset:
        """Visible side files inside the shared folder: never shared themselves."""
        return frozenset(r for r in (workspace.rel_path(self.path, p) for p in self.side_paths) if r)

    def _known(self) -> dict:
        return {rel: doc.head_ver for rel, doc in self.docs.items() if doc.head_ver}

    # ------------------------------------------------------------- connection

    async def _connection_loop(self) -> None:
        delay, failures = 1.0, 0
        while self.state != "ended":
            pinger = None
            try:
                channel, _ = await protocol.connect(self.addresses, self.sid, self.key)
                await channel.send({"t": "hello", "name": self.wanted_name, "cid": self.cid,
                                    "role": self.role, "known": self._known()})
                pinger = spawn(self._ping(channel))  # the snapshot may take longer than IDLE_TIMEOUT
                welcome, snapshot = await self._receive_welcome(channel)
            except (protocol.AuthError, protocol.SessionNotFound, protocol.VersionMismatch) as exc:
                if pinger is not None:
                    pinger.cancel()
                if not self._welcomed.done():
                    self._welcomed.set_exception(JoinError(str(exc)))
                    self.state = "ended"
                else:
                    await self._events.put(("end", str(exc)))
                return
            except (OSError, asyncio.TimeoutError, asyncio.IncompleteReadError,
                    protocol.ProtocolError) as exc:
                if pinger is not None:
                    pinger.cancel()
                if not self._welcomed.done():
                    self._welcomed.set_exception(JoinError(str(exc) or "Bağlanılamadı."))
                    self.state = "ended"
                    return
                failures += 1
                if self.rediscover and failures % 3 == 0:
                    found = await discovery.find(self.sid, port=self.engine.discovery_port)
                    if found:
                        self.addresses = found
                await asyncio.sleep(delay)
                delay = min(delay * 2, 10.0)
                continue

            delay, failures = 1.0, 0
            self._channel = channel
            await self._events.put(("welcome", welcome, snapshot))
            if not self._welcomed.done():
                self._welcomed.set_result(welcome)
            try:
                while True:
                    msg = await asyncio.wait_for(channel.recv(), IDLE_TIMEOUT)
                    kind = msg.get("t")
                    if kind == "end":
                        await self._events.put(("end", msg.get("reason") or ""))
                        return
                    if kind in ("update", "reject", "peers", "presence"):
                        await self._events.put((kind, msg))
            except (OSError, asyncio.TimeoutError, asyncio.IncompleteReadError,
                    protocol.ProtocolError):
                pass
            finally:
                pinger.cancel()
                channel.close()
                self._channel = None
            if self.state != "ended":
                await self._events.put(("offline",))

    async def _receive_welcome(self, channel: protocol.Channel):
        welcome = await asyncio.wait_for(channel.recv(), WELCOME_TIMEOUT)
        if welcome.get("t") != "welcome":
            raise protocol.ProtocolError("beklenmeyen yanıt")
        try:
            count = int(welcome.get("snap") or 0)
        except (TypeError, ValueError):
            count = -1
        if not 0 <= count <= MAX_SNAPSHOT_CHUNKS:
            raise protocol.ProtocolError("başlangıç paketi çok büyük")
        parts = []
        for index in range(count):
            msg = await asyncio.wait_for(channel.recv(), IDLE_TIMEOUT)
            if msg.get("t") != "snap" or msg.get("i") != index:
                raise protocol.ProtocolError("bozuk başlangıç paketi")
            try:
                parts.append(base64.b64decode(msg.get("data") or "", validate=True))
            except (binascii.Error, TypeError, ValueError) as exc:
                raise protocol.ProtocolError("bozuk başlangıç paketi") from exc
        if not parts:
            return welcome, {}
        try:
            return welcome, await asyncio.to_thread(workspace.unpack_snapshot, b"".join(parts))
        except ValueError as exc:
            raise protocol.ProtocolError(str(exc)) from exc

    async def _ping(self, channel: protocol.Channel) -> None:
        while True:
            await asyncio.sleep(PING_INTERVAL)
            try:
                await channel.send({"t": "ping"})
            except (OSError, ConnectionError):
                return

    async def _send_presence(self) -> None:
        while self.state != "ended":
            await asyncio.sleep(PRESENCE_INTERVAL)
            current = self._my_presence
            if current == self._presence_sent or self._channel is None:
                return
            await self.send({"t": "presence", "files": current})
            self._presence_sent = current

    # ----------------------------------------------------------------- events

    async def _process_events(self) -> None:
        while True:
            event = await self._events.get()
            try:
                await getattr(self, "_on_" + event[0])(*event[1:])
            except Exception as exc:
                done = event[-1] if isinstance(event[-1], asyncio.Future) else None
                if done is not None and not done.done():
                    done.set_exception(exc)
                else:
                    log.exception("%s işlenemedi", event[0])
                    self.engine.log(f"{self.file_name}: hata: {exc}", "error")
            self._publish()

    async def _on_start(self, path: str, backup: bool, done: asyncio.Future) -> None:
        if self.kind == "folder":
            await self._start_folder(path, backup)
        else:
            self._start_file(path, backup)
        self.started = True
        self._tasks.append(spawn(self._watch()))
        done.set_result(None)
        for doc in list(self.docs.values()):
            if doc.disk != doc.base:
                await doc.process_local()

    def _start_file(self, path: str, backup: bool) -> None:
        if not self.docs:
            raise JoinError("Oturumda paylaşılan bir dosya yok.")
        if os.path.isdir(path):
            raise JoinError("Bu oturumda bir dosya paylaşılıyor; bir klasör değil dosya seç.")
        doc = next(iter(self.docs.values()))
        self.path, self.root = path, os.path.dirname(path)
        existing = files.read_file(path)
        if self.role == "host":
            doc.disk = existing  # newer than the shared copy if edited meanwhile
        else:
            if existing is not None and existing != doc.head:
                if backup:
                    copy = files.backup_path(path)
                    files.write_file(copy, existing)
                    self.engine.log(f"Mevcut dosyanın yedeği alındı: {os.path.basename(copy)}")
                files.write_file(path, doc.head)
            elif existing is None:
                files.write_file(path, doc.head)
            doc.disk = doc.head
        doc.base_ver, doc.base = doc.head_ver, doc.head
        doc.sig = files.stat_signature(path)

    async def _start_folder(self, path: str, backup: bool) -> None:
        if os.path.exists(path) and not os.path.isdir(path):
            raise JoinError("Bu oturumda bir klasör paylaşılıyor; dosya değil klasör seç.")
        os.makedirs(path, exist_ok=True)
        self.path = self.root = path
        self.scanner = workspace.Scanner(path)
        if self.role != "host":
            backups, problems = await asyncio.to_thread(self._materialize, backup)
            if backups:
                self.engine.log(f"Klasördeki {backups} dosyanın önceki hâli .dedev/history "
                                "içine yedeklendi.")
            for rel, problem in problems[:5]:
                self.engine.log(f"{rel} yazılamadı: {problem}", "warn")
        found, dirs, skipped = await asyncio.to_thread(self.scanner.scan, self._side_rels())
        self._seen_dirs = set(dirs)
        for rel in dirs:
            doc = self.docs.get(rel) or self._doc(rel, True)
            if doc.is_dir:
                doc.disk = b""
        for rel, sig in found.items():
            doc = self.docs.get(rel) or self._doc(rel)
            if doc.is_dir or doc.sig == sig:
                continue
            content = files.read_file(doc.path)  # local only, or changed since it was read
            doc.sig = sig
            if content is None:
                continue
            if len(content) > files.MAX_FILE_SIZE:
                doc.refused = TOO_BIG
            else:
                doc.disk = content
        for doc in self.docs.values():
            if (not doc.is_dir and doc.disk is not None and doc.rel not in found
                    and not os.path.lexists(doc.path)):
                doc.disk, doc.sig = None, None  # deleted since sharing
        self._warn_skipped(skipped)

    def _materialize(self, backup: bool):
        """Write the session's files into the chosen folder (runs in a thread)."""
        backups, problems = 0, []
        for doc in sorted(self.docs.values(), key=lambda d: d.rel):
            if doc.head is None:
                doc.base_ver, doc.base = doc.head_ver, None
                continue
            try:
                doc._check_inside()
                if doc.is_dir:
                    os.makedirs(doc.path, exist_ok=True)
                    doc.disk = b""
                else:
                    existing = files.read_file(doc.path)
                    if existing != doc.head:
                        if existing is not None and backup:
                            history.save(self.root, doc.rel, existing, history.JOIN)
                            backups += 1
                        files.write_file(doc.path, doc.head)
                    doc.disk = doc.head
                    doc.sig = files.stat_signature(doc.path)
            except (OSError, files.FileProblem) as exc:
                doc.refused = str(exc)
                problems.append((doc.rel, str(exc)))
                continue
            doc.base_ver, doc.base = doc.head_ver, doc.head
        return backups, problems

    def _warn_skipped(self, skipped) -> None:
        new = [rel for rel in skipped if rel not in self._warned]
        if new:
            self._warned.update(new)
            self.engine.log(f"Her işletim sisteminde geçerli olmayan adlar paylaşılmadı: {_names(new)}",
                            "warn")

    async def _on_welcome(self, msg: dict, snapshot: dict) -> None:
        self.state = "online"
        self.name = str(msg.get("you") or self.name)
        if not self.started:
            self.kind = "folder" if msg.get("kind") == "folder" else "file"
        # Only ever used as a default name: never let it point elsewhere.
        name = os.path.basename(str(msg.get("name") or "").replace("\\", "/")).strip(" .")
        default = "paylasilan" if self.kind == "folder" else "paylasilan.txt"
        self.file_name = name or self.file_name or default
        self.peers = list(msg.get("peers") or [])
        presence = msg.get("presence") if isinstance(msg.get("presence"), dict) else {}
        self.presence = {str(who): clean_presence(items) for who, items in presence.items()}
        self._presence_sent = None
        if self._my_presence and (self._presence_task is None or self._presence_task.done()):
            self._presence_task = spawn(self._send_presence())

        for item in msg.get("entries") if isinstance(msg.get("entries"), list) else []:
            try:
                rel, ver, author, state = str(item[0]), int(item[1]), str(item[2] or ""), str(item[3])
            except (TypeError, ValueError, IndexError, KeyError):
                continue
            if not workspace.valid_rel(rel) or state not in ("f", "d", "x"):
                continue
            if self.kind == "file" and self.docs and rel not in self.docs:
                continue  # a file session has exactly one file
            doc = self.docs.get(rel) or self._doc(rel, state == "d")
            sent, doc.inflight = doc.inflight, None  # resent below unless it arrived
            if ver != doc.head_ver:
                if state == "f":
                    content = snapshot.get(rel)
                    if content is None:
                        continue
                else:
                    content = b"" if state == "d" else None
                doc.head_ver, doc.head, doc.head_author = ver, content, author
            if sent is not None and doc.head_author == self.name and doc.head == sent[1] \
                    and doc.head_ver > sent[0]:
                doc.base_ver, doc.base = doc.head_ver, doc.head
                doc.authors.clear()
        if not self.started:
            return
        for doc in list(self.docs.values()):
            if doc.base_ver != doc.head_ver:
                doc.authors.add(doc.head_author)
                await doc.remote_changed()
            elif doc.disk != doc.base:
                await doc.process_local()

    async def _on_offline(self) -> None:
        if self.state != "ended":
            self.state = "offline"

    async def _on_end(self, reason: str) -> None:
        self.state = "ended"
        self.end_reason = reason
        for task in self._tasks:
            if task is not asyncio.current_task():
                task.cancel()
        text = f"{self.file_name} oturumu sona erdi."
        if reason:
            text += f" ({reason})"
        side = [self.short(p) for d in self.docs.values() for p in d.side_files.values()]
        if side:
            text += f" Bekleyen değişiklikler {_names(side)} dosyasında duruyor."
        self.engine.notify("Oturum bitti", text)

    async def _on_peers(self, msg: dict) -> None:
        self.peers = list(msg.get("peers") or [])
        self.presence = {who: items for who, items in self.presence.items() if who in self.peers}

    async def _on_presence(self, msg: dict) -> None:
        who = str(msg.get("who") or "")
        items = clean_presence(msg.get("files"))
        if items:
            self.presence[who] = items
        else:
            self.presence.pop(who, None)

    async def _on_update(self, msg: dict) -> None:
        rel = msg.get("p")
        if not workspace.valid_rel(rel) or (self.kind == "file" and rel not in self.docs):
            return
        try:
            ver = int(msg["ver"])
        except (KeyError, TypeError, ValueError):
            return
        if msg.get("deleted"):
            content, is_dir = None, None
        elif msg.get("dir"):
            content, is_dir = b"", True
        else:
            content, is_dir = protocol.unpack(msg["content"]), False
        doc = self.docs.get(rel)
        if doc is None:
            doc = self._doc(rel, bool(is_dir))
        elif is_dir is not None and doc.is_dir != is_dir and doc.disk is None and doc.head is None:
            doc.is_dir = is_dir  # a folder where a file used to be, or the other way round
        renamed = msg.get("from") if workspace.valid_rel(msg.get("from")) else ""
        await doc.on_update(ver, content, str(msg.get("author") or ""), bool(msg.get("yours")), renamed)

    async def _on_reject(self, msg: dict) -> None:
        doc = self.docs.get(msg.get("p"))
        if doc is not None:
            await doc.on_reject(msg)

    async def _on_local(self, rel: str, saved: bool = False) -> None:
        doc = self.docs.get(rel)
        if doc is None or doc.is_dir or not self.started or self.state == "ended":
            return
        content = files.read_file(doc.path)
        if content is None:
            return
        if content == doc.disk:
            # Saved without changes (e.g. Ctrl+S): take the pending versions in.
            if saved and doc.side_files and not doc.conflict and content == doc.base:
                doc.apply_head()
            return
        if len(content) > files.MAX_FILE_SIZE:
            if doc.refused != TOO_BIG:
                doc.refused = TOO_BIG
                self.engine.log(f"{doc.label} paylaşılmadı: {TOO_BIG}", "warn")
            return
        doc.disk = content
        if doc.refused:
            doc.refused = ""  # a new version: try again
        await doc.process_local()

    async def _on_gone(self, rel: str) -> None:
        doc = self.docs.get(rel)
        if doc is None or doc.disk is None or os.path.lexists(doc.path):
            return
        doc.disk = None
        await doc.process_local()

    async def _on_dir(self, rel: str, exists: bool) -> None:
        doc = self.docs.get(rel)
        if exists:
            doc = doc or self._doc(rel, True)
            if not doc.is_dir or doc.disk is not None:
                return
            doc.disk = b""
        else:
            if doc is None or not doc.is_dir or doc.disk is None or os.path.isdir(doc.path):
                return
            doc.disk = None
        await doc.process_local()

    async def _on_scan(self, found: dict, dirs: set, skipped: list) -> None:
        if not self.started or self.state == "ended":
            return
        now = time.monotonic()
        changed, gone = [], []
        for rel, sig in found.items():
            doc = self.docs.get(rel) or self._doc(rel)
            if doc.is_dir:
                continue
            result = doc.observe(sig)
            if result == "changed":
                changed.append(rel)
            elif doc.pending_sig is not _UNSET:
                self._hot[rel] = now + HOT_SECONDS  # look again soon, not only on the next scan
        for doc in list(self.docs.values()):
            if doc.is_dir or doc.rel in found or doc.sig is None:
                continue
            if os.path.lexists(doc.path):
                continue  # still there, only ignored now: never delete it for the others
            result = doc.observe(None)
            if result == "gone":
                gone.append(doc.rel)
            else:
                self._hot[doc.rel] = now + HOT_SECONDS
        new_dirs = sorted(dirs - self._seen_dirs)
        vanished = self._seen_dirs - dirs
        # A folder is deleted after the files in it, so the others can remove it when empty.
        going = set(gone)
        waiting = {rel for rel in vanished if any(
            d.rel.startswith(rel + "/") and d.disk is not None and d.rel not in going
            for d in self.docs.values())}
        self._seen_dirs = set(dirs) | waiting
        await self._on_changes(changed, gone, new_dirs, sorted(vanished - waiting, reverse=True))
        self._warn_skipped(skipped)

    async def _on_changes(self, changed: list, gone: list, new_dirs=(), gone_dirs=()) -> None:
        """Local changes found by a scan or by the quick check of hot files."""
        if not self.started or self.state == "ended":
            return
        # Renamed: a file vanished and a new one with the same content appeared.
        fresh = {}
        for rel in changed:
            doc = self.docs.get(rel)
            if doc is not None and doc.disk is None and doc.head is None:
                content = files.read_file(doc.path)
                if content is not None:
                    fresh.setdefault(content, doc)
        for rel in gone:
            doc = self.docs.get(rel)
            target = fresh.pop(doc.disk, None) if doc is not None and doc.disk is not None else None
            if target is not None:
                target.renamed_from = rel
        for rel in new_dirs:  # folders first, so the others can put files in them
            await self._on_dir(rel, True)
        for rel in changed:
            await self._on_local(rel, True)
        for rel in gone:
            await self._on_gone(rel)
        for rel in gone_dirs:
            await self._on_dir(rel, False)

    async def _on_apply(self, rel: str | None = None) -> None:
        if rel is not None or self.kind == "file":
            await self._find(rel).apply_pending()
            return
        docs = [d for d in self.docs.values() if d.side_files or d.pending_delete or d.conflict
                or d.base_ver != d.head_ver]
        if not docs:
            self.engine.log(f"{self.file_name}: bekleyen değişiklik yok.")
        for doc in docs:
            await doc.apply_pending()

    async def _on_action(self, action: str, rel: str | None, args: tuple, done: asyncio.Future) -> None:
        result = await getattr(self._find(rel), action)(*args)
        if not done.done():
            done.set_result(result)

    # ------------------------------------------------------------------ watch

    async def _watch(self) -> None:
        if self.kind == "folder":
            await self._watch_folder()
            return
        loop = asyncio.get_running_loop()
        doc = next(iter(self.docs.values()))
        while self.state != "ended":
            await asyncio.sleep(self.engine.poll_interval)
            result = doc.observe(files.stat_signature(self.path))
            if result == "changed":
                await self._events.put(("local", doc.rel, True))
            elif result is None and loop.time() - self._last_full_check >= FULL_CHECK_INTERVAL:
                self._last_full_check = loop.time()
                await self._events.put(("local", doc.rel))

    async def _watch_folder(self) -> None:
        """Scans the whole folder now and then; open and recently changed files more often."""
        loop = asyncio.get_running_loop()
        next_scan = loop.time() + self.engine.scan_interval
        while self.state != "ended":
            await asyncio.sleep(self.engine.poll_interval)
            if loop.time() >= next_scan:
                found, dirs, skipped = await asyncio.to_thread(self.scanner.scan, self._side_rels())
                next_scan = loop.time() + self.engine.scan_interval
                await self._events.put(("scan", found, dirs, skipped))
                continue
            now = time.monotonic()
            self._hot = {rel: t for rel, t in self._hot.items() if t > now}
            full_check = loop.time() - self._last_full_check >= FULL_CHECK_INTERVAL
            if full_check:
                self._last_full_check = loop.time()
            changed, gone = [], []
            for rel in self._open | set(self._hot):
                doc = self.docs.get(rel)
                if doc is None or doc.is_dir:
                    continue
                result = doc.observe(files.stat_signature(doc.path))
                if result == "changed":
                    changed.append(rel)
                elif result == "gone":
                    gone.append(rel)
                elif result is None and full_check and rel in self._open:
                    await self._events.put(("local", rel))
            if changed or gone:
                await self._events.put(("changes", changed, gone))

    # ----------------------------------------------------------------- status

    def _status(self) -> tuple[str, str]:
        if self.state == "ended":
            return "ended", "Oturum sona erdi" + (f": {self.end_reason}" if self.end_reason else "")
        if self.state == "connecting":
            return "connecting", "Bağlanıyor…"
        if self.state == "offline":
            return "offline", "Bağlantı koptu, yeniden bağlanılıyor…"
        if not self.started:
            what = "Klasör" if self.kind == "folder" else "Dosya"
            return "connecting", f"{what} seçilmesi bekleniyor…"
        docs = list(self.docs.values())
        conflicts = [d.label for d in docs if d.conflict]
        if conflicts:
            if self.kind == "file":
                return "conflict", "Çakışma var: işaretli yerleri düzenleyip kaydet"
            return "conflict", f"Çakışma var: {_names(conflicts)}"
        side = [os.path.basename(p) if self.kind == "file" else self.short(p)
                for d in docs for p in d.side_files.values()]
        deleted = [d.label for d in docs if d.pending_delete]
        if side or deleted:
            parts = []
            if side:
                parts.append(f"Kaydedince birleşecek: {_names(side)}")
            if deleted:
                parts.append(f"Silinmeyi bekleyen: {_names(deleted)}")
            return "pending", "; ".join(parts)
        if any(d.inflight is not None for d in docs):
            return "ok", "Gönderiliyor…"
        if self.kind == "folder":
            count = sum(1 for d in docs if not d.is_dir and d.head is not None)
            return "ok", f"Senkron · {count} dosya"
        return "ok", "Senkron"

    def _publish(self, now: bool = False) -> None:
        """Tell the UI; coalesced, folder sessions can produce many events in a row."""
        if now:
            if self._publish_handle is not None:
                self._publish_handle.cancel()
                self._publish_handle = None
            self.engine.emit("session", info=self.info())
        elif self._publish_handle is None:
            self._publish_handle = asyncio.get_running_loop().call_later(
                PUBLISH_INTERVAL, self._publish_later)

    def _publish_later(self) -> None:
        self._publish_handle = None
        if self.engine.clients.get(self.id) is self:
            self.engine.emit("session", info=self.info())
