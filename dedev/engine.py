"""Runs all sessions on an asyncio loop in a background thread.

The UI calls ``submit(engine.share(...))`` etc. and receives events through
the ``on_event(kind, data)`` callback (called from the engine thread):
  session         data["info"]: session snapshot (see SyncClient.info)
  session_removed data["id"]
  code            data["code"]: the next one-time code to show
  log             data["text"], data["level"]
  notify          data["title"], data["text"], data["path"], data["kind_of"], data["actions"],
                  data["editor"] (True if an editor extension shows it as well)
  ask             data["session"], data["rel"], data["file"], data["author"]: somebody
                  deleted a file that may have unsaved changes here; answer with
                  resolve_delete()
  network         data: internet reachability while sharing (see nat.PortMapper.status)
  activity, remote_change, conflict: details for editor extensions (see bridge.py)
"""
from __future__ import annotations

import asyncio
import concurrent.futures
import ipaddress
import logging
import os
import threading
import time

from . import codes, discovery, editors, files, nat, protocol, workspace
from .bridge import BRIDGE_PORT, Bridge
from .host import MAX_PRESENCE_FILES, HostSession
from .sync import POLL_INTERVAL, JoinError, SyncClient, spawn

MAX_AUTH_FAILURES = 10
SCAN_FACTOR = 4  # a shared folder is scanned every SCAN_FACTOR poll intervals

log = logging.getLogger(__name__)


def _contains(folder: str, path: str) -> bool:
    return path.startswith(folder.rstrip(os.sep) + os.sep)


class Engine:
    def __init__(self, config, on_event=None, *, editor_state=editors.file_state,
                 poll_interval: float = POLL_INTERVAL, tcp_port: int = codes.DEFAULT_PORT,
                 discovery_port: int = discovery.DISCOVERY_PORT, bridge_dir: str | None = None,
                 bridge_port: int = BRIDGE_PORT, nat_options: dict | None = None):
        self.config = config
        self.on_event = on_event or (lambda kind, data: None)
        self.editor_state = editor_state
        self.poll_interval = poll_interval
        self.scan_interval = poll_interval * SCAN_FACTOR
        self.tcp_port = tcp_port
        self.discovery_port = discovery_port
        self.bridge_dir = bridge_dir  # None: no editor bridge
        self.bridge_port = bridge_port
        self.nat_options = nat_options or {}  # PortMapper arguments (tests use fake routers)

        self.loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self.hosted: dict[str, HostSession] = {}
        self.clients: dict[int, SyncClient] = {}
        self.bridge: Bridge | None = None
        self.mapper: nat.PortMapper | None = None
        self._map_task: asyncio.Task | None = None
        self.network = {"state": "off", "address": "", "method": "", "detail": "", "ipv6": [],
                        "ipv6_state": ""}
        self.ipv6: list[str] = []  # public IPv6 addresses we listen on (internet sharing only)
        self._server6: asyncio.AbstractServer | None = None
        self.port: int | None = None
        self._server: asyncio.AbstractServer | None = None
        self._responder: discovery.Responder | None = None
        self._auth_failures: dict[str, list[float]] = {}
        self._addresses: list[str] = []
        self._addresses_checked = -1e9
        self.next_code = codes.generate()

    # ---------------------------------------------------------------- thread

    def start(self) -> None:
        self.loop = asyncio.new_event_loop()
        ready = threading.Event()

        def run():
            asyncio.set_event_loop(self.loop)
            self.loop.call_soon(ready.set)
            try:
                self.loop.run_forever()
            finally:  # let cancelled tasks finish before closing the loop
                pending = asyncio.all_tasks(self.loop)
                for task in pending:
                    task.cancel()
                self.loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
                self.loop.run_until_complete(self.loop.shutdown_default_executor())
                self.loop.close()

        self._thread = threading.Thread(target=run, name="dedev-engine", daemon=True)
        self._thread.start()
        ready.wait()
        if self.bridge_dir:
            try:
                self.submit(self._start_bridge()).result(10)
            except Exception:
                log.exception("Düzenleyici köprüsü başlatılamadı")

    def submit(self, coro) -> concurrent.futures.Future:
        return asyncio.run_coroutine_threadsafe(coro, self.loop)

    def stop(self, timeout: float = 5.0) -> None:
        if self.loop is None or self.loop.is_closed() or not self._thread.is_alive():
            return
        try:
            self.submit(self.shutdown()).result(timeout)
        except Exception:
            log.exception("Kapatma sırasında hata")
        self.loop.call_soon_threadsafe(self.loop.stop)
        self._thread.join(timeout)

    async def _start_bridge(self) -> None:
        bridge = Bridge(self, self.bridge_dir, self.bridge_port)
        try:
            await bridge.start()
        except OSError as exc:
            self.log(f"VS Code köprüsü başlatılamadı: {exc}", "warn")
            return
        self.bridge = bridge

    # ---------------------------------------------------------------- events

    def emit(self, kind: str, **data) -> None:
        try:
            self.on_event(kind, data)
        except Exception:
            log.exception("Olay iletilemedi")
        bridge = self.bridge
        if bridge is not None:
            if threading.current_thread() is self._thread:
                bridge.on_event(kind, data)
            else:
                self.loop.call_soon_threadsafe(bridge.on_event, kind, data)

    def log(self, text: str, level: str = "info") -> None:
        getattr(log, "warning" if level == "warn" else level, log.info)(text)
        self.emit("log", text=text, level=level)

    def notify(self, title: str, text: str, *, path: str | None = None, kind: str = "",
               actions=None) -> None:
        """kind tells editors what it is about: side, merged, conflict, markers, ..."""
        log.info("%s: %s", title, text)
        editor = bool(path and self.bridge is not None and self.bridge.covers(path))
        self.emit("notify", title=title, text=text, path=path, kind_of=kind, actions=actions or [],
                  editor=editor)

    def invite(self, code: str) -> str:
        """Invite with explicit addresses, for peers outside the local network:
        KOD@local:port, then virtual network addresses (Tailscale...), plus, with internet
        sharing on, the public IPv6 and IPv4 addresses. Joiners try them all at once."""
        now = time.monotonic()
        if now - self._addresses_checked > 30:
            self._addresses = discovery.invite_addresses()
            self._addresses_checked = now
        if not self.port:
            return codes.pretty(code)
        targets = [f"{ip}:{self.port}" for ip in self._addresses]
        targets += [codes.format_address(ip, self.port) for ip in self.ipv6]
        public = self.mapper.address if self.mapper is not None else None
        if public is not None:
            targets.append(f"{public[0]}:{public[1]}")
        return f"{codes.pretty(code)}@{','.join(targets)}" if targets else codes.pretty(code)

    # --------------------------------------------------------- editor state

    def file_state(self, path: str) -> str | None:
        """Unsaved changes in an editor? Exact over the bridge, else the title heuristic."""
        bridge = self.bridge
        if bridge is not None:
            state = bridge.file_state(path)
            if state is not None:
                return state
            if bridge.covers(path) and self.editor_state is editors.file_state:
                # The extension's windows report exactly; only look at other editors.
                return editors.file_state(path, ignore_apps=bridge.apps())
        return self.editor_state(path)

    def editors_changed(self) -> None:
        """Editor windows reported their open files: update presence and hot files."""
        open_files = self.bridge.open_files() if self.bridge is not None else []
        for client in list(self.clients.values()):
            if not client.started or client.state == "ended":
                continue
            mine, rels = [], set()
            for item in open_files:
                rel = client.rel_for(item["path"])
                if rel is not None:
                    rels.add(rel)
                    mine.append({"p": rel, "dirty": item["dirty"], "active": item["active"],
                                 "lines": item["lines"]})
            client.set_open(rels)
            client.set_presence(mine[:MAX_PRESENCE_FILES])

    def poke(self, path: str) -> None:
        """An editor saved ``path``: sync it right away."""
        for client in list(self.clients.values()):
            rel = client.rel_for(path) if client.state != "ended" else None
            if rel is not None:
                client.poke(rel)

    def ask_delete(self, client: SyncClient, doc) -> None:
        data = {"session": client.id, "rel": doc.rel, "path": doc.path, "file": doc.label,
                "author": doc.pending_delete}
        if self.bridge is not None and self.bridge.covers(doc.path):
            self.bridge.ask_delete(data)
        else:
            self.emit("ask", **data)

    # ------------------------------------------------------------ operations

    def _in_use(self, path: str) -> bool:
        """Already part of a session (the same file, or one folder inside the other)."""
        key = os.path.normcase(os.path.abspath(path))
        for client in self.clients.values():
            if not client.path or client.state == "ended":
                continue
            other = os.path.normcase(client.path)
            if key == other or _contains(other, key) or _contains(key, other):
                return True
        return False

    async def share(self, path: str) -> dict:
        path = os.path.abspath(path)
        if self._in_use(path):
            raise files.FileProblem("Bu dosya ya da klasör zaten bir oturumda kullanılıyor.")
        if os.path.isdir(path):
            tree = await asyncio.to_thread(workspace.read_tree, path)
            kind, name = "folder", os.path.basename(path.rstrip("\\/")) or "klasor"
        else:
            content = await asyncio.to_thread(files.check_shareable, path)
            kind, name = "file", os.path.basename(path)
            rel = name if workspace.valid_rel(name) else "paylasilan" + os.path.splitext(name)[1]
            tree = workspace.Tree()
            tree.files[rel], tree.sigs[rel] = content, files.stat_signature(path)
        code = self.next_code
        self.next_code = codes.generate()
        self.emit("code", code=self.next_code)
        key, sid = await asyncio.to_thread(codes.derive, code)
        await self._ensure_listening()
        host = HostSession(self, code, key, sid, kind, name, tree.files, self.config.name, tree.dirs)
        self.hosted[sid] = host
        client = SyncClient(self, code=code, key=key, sid=sid, role="host",
                            addresses=[("127.0.0.1", self.port)], name=self.config.name,
                            preload=tree)
        self.clients[client.id] = client
        try:
            await client.connect()
            await client.start(path)
        except Exception:
            await self._forget(client)
            raise
        if kind == "folder":
            self.log(f"{name} klasörü paylaşılıyor ({len(tree.files)} dosya). "
                     f"Kod: {codes.pretty(code)}")
            if tree.too_big:
                self.log("10 MB'tan büyük oldukları için paylaşılmadı: " + ", ".join(tree.too_big[:5]),
                         "warn")
        else:
            self.log(f"{name} paylaşılıyor. Kod: {codes.pretty(code)}")
        return client.info()

    async def join(self, invite: str) -> dict:
        """Find and connect to a session. Then call start_join() with a local path."""
        try:
            code, given = codes.parse_invite(invite)
        except codes.InvalidCode as exc:
            raise JoinError(str(exc)) from exc
        key, sid = await asyncio.to_thread(codes.derive, code)
        if sid in self.hosted:
            raise JoinError("Bu oturumu zaten sen paylaşıyorsun.")
        if given is not None:
            addresses = given
        else:
            addresses = await discovery.find(sid, port=self.discovery_port)
            if not addresses:
                raise JoinError(
                    "Bu koda ait bir oturum bulunamadı. Kodu kontrol et ve paylaşan kişiyle aynı "
                    "ağda olduğundan emin ol. Farklı ağdaysanız daveti KOD@ip:port "
                    "biçiminde gir.")
        client = SyncClient(self, code=code, key=key, sid=sid, role="guest",
                            addresses=addresses, name=self.config.name,
                            rediscover=given is None)
        self.clients[client.id] = client
        try:
            await client.connect()
        except Exception:
            await self._forget(client)
            raise
        return client.info()

    async def start_join(self, client_id: int, path: str, backup: bool = True) -> dict:
        """path: the local file (file sessions) or folder (folder sessions)."""
        client = self.clients[client_id]
        try:
            if self._in_use(path):
                raise JoinError("Bu dosya ya da klasör zaten başka bir oturumda kullanılıyor.")
            await client.start(path, backup)
        except Exception:
            await self._forget(client)
            raise
        self.log(f"{client.file_name} oturumuna katıldın: {path}")
        self.editors_changed()
        return client.info()

    async def leave(self, client_id: int) -> None:
        client = self.clients.get(client_id)
        if client is not None:
            await self._forget(client)
            if client.path:
                self.log(f"{client.file_name} oturumundan ayrıldın.")

    async def apply_pending(self, client_id: int, rel: str | None = None) -> None:
        client = self.clients.get(client_id)
        if client is not None:
            await client.apply_pending(rel)

    async def action(self, client_id: int, rel: str | None, action: str, *args):
        """ignore_incoming, rollback, resolve_delete(keep), merge_buffer(text) on a file."""
        return await self.clients[client_id].run(action, rel, *args)

    async def resolve_delete(self, client_id: int, rel: str, keep: bool) -> None:
        await self.action(client_id, rel, "resolve_delete", keep)

    def locate(self, path: str) -> tuple[SyncClient, str]:
        for client in self.clients.values():
            rel = client.rel_for(path) if client.state != "ended" else None
            if rel is not None and rel in client.docs:
                return client, rel
        raise ValueError("Bu dosya bir Dedev oturumunda değil.")

    async def file_action(self, path: str, action: str, *args):
        client, rel = self.locate(path)
        return await client.run(action, rel, *args)

    async def shutdown(self) -> None:
        for client in list(self.clients.values()):
            await self._forget(client)
        await self._stop_listening()
        if self.bridge is not None:
            await self.bridge.stop()
            self.bridge = None

    async def _forget(self, client: SyncClient) -> None:
        self.clients.pop(client.id, None)
        await client.close()
        if client.role == "host":
            host = self.hosted.pop(client.sid, None)
            if host is not None:
                host.close("Paylaşan kişi oturumu kapattı.")
        self.emit("session_removed", id=client.id)
        if not self.hosted:
            await self._stop_listening()

    # --------------------------------------------------------------- network

    async def _ensure_listening(self) -> None:
        if self._server is not None:
            return
        error = None
        for port in [self.tcp_port + i for i in range(20)] + [0]:
            try:
                self._server = await asyncio.start_server(self._handle_connection, "0.0.0.0", port)
                break
            except OSError as exc:
                error = exc
        else:
            raise error
        self.port = self._server.sockets[0].getsockname()[1]

        def port_for(sid):
            host = self.hosted.get(sid)
            return self.port if host is not None and not host.closed else None

        try:
            self._responder = discovery.Responder(port_for, self.discovery_port)
            self._responder.start()
        except OSError as exc:
            self._responder = None
            self.log(f"Ağda keşif başlatılamadı ({exc}); katılımcılar daveti "
                     "KOD@ip:port biçiminde girebilir.", "warn")
        if self.config.internet:
            await self._open_to_internet()

    async def _stop_listening(self) -> None:
        await self._close_to_internet()
        if self._responder is not None:
            self._responder.close()
            self._responder = None
        if self._server is not None:
            self._server.close()
            self._server = None
            self.port = None

    # -------------------------------------------------------------- internet

    async def set_internet(self, enabled: bool) -> None:
        """Turn internet sharing on or off (takes effect at once while sharing)."""
        self.config.internet = enabled
        if enabled and self._server is not None and self.mapper is None:
            await self._open_to_internet()
        elif not enabled:
            await self._close_to_internet()

    async def _open_to_internet(self) -> None:
        # IPv6 has no NAT, so no CGNAT either: listen there too (only while this is on).
        if self._server6 is None:
            try:
                self._server6 = await asyncio.start_server(self._handle_connection, "::", self.port)
            except OSError as exc:  # no IPv6 on this computer, or the port is taken there
                log.info("IPv6 dinlenemiyor: %s", exc)
        self.ipv6 = discovery.global_ipv6_addresses() if self._server6 is not None else []
        self.mapper = nat.PortMapper(self.port, ipv6=self.ipv6, **self.nat_options)
        self._set_network(dict(self.mapper.status))
        self._map_task = spawn(self._map_port(self.mapper))

    async def _map_port(self, mapper: nat.PortMapper) -> None:
        status = await mapper.open()  # in threads: several seconds at worst
        if self.mapper is not mapper:  # stopped sharing meanwhile
            await mapper.close()
            return
        self._set_network(status)
        if status["state"] in ("open", "direct"):
            self.log(f"İnternetten katılım açık (IPv4): {status['address']} ({status['detail']})")
        elif not status["ipv6"]:
            self.log(f"İnternetten katılım hazırlanamadı: {status['detail']}", "warn")
        if status["ipv6_state"] == "open":
            self.log(f"İnternetten katılım açık (IPv6): {', '.join(status['ipv6'])}; modemin "
                     "güvenlik duvarında bu port için izin verildi.")
        elif status["ipv6"]:
            self.log(f"IPv6 adresin davete eklendi ({', '.join(status['ipv6'])}). Modem dışarıdan "
                     "gelen IPv6 bağlantılarına izin veriyorsa uzaktaki arkadaşların doğrudan "
                     "bağlanır; aynı ağda değilseniz bir arkadaşınla deneyin.")
        if status["state"] in ("open", "direct") or status["ipv6"]:
            for client in self.clients.values():
                if client.role == "host" and client.state != "ended":
                    self.log(f"{client.file_name} için davet: {self.invite(client.code)}")
                    client._publish(now=True)

    async def _close_to_internet(self) -> None:
        mapper, self.mapper = self.mapper, None
        server6, self._server6 = self._server6, None
        self.ipv6 = []
        if server6 is not None:
            server6.close()
        if mapper is None:
            return
        task = self._map_task
        if task is not None and not task.done():
            # Still asking the router: _map_port removes the mapping itself once it is made.
            await asyncio.wait({task}, timeout=10)
        else:
            await mapper.close()
        self._set_network({"state": "off", "address": "", "method": "", "detail": "",
                           "ipv6": [], "ipv6_state": ""})

    def _set_network(self, status: dict) -> None:
        self.network = status
        self.emit("network", **status)

    def _lookup(self, sid):
        host = self.hosted.get(sid) if isinstance(sid, str) else None
        return (host.key, host) if host is not None and not host.closed else None

    @staticmethod
    def _source(ip: str) -> str:
        """Who to block after wrong codes: an IPv6 host owns a whole /64."""
        try:
            address = ipaddress.ip_address(ip.split("%", 1)[0])
        except ValueError:
            return ip
        if address.version == 6:
            if address.ipv4_mapped:
                return str(address.ipv4_mapped)
            return str(ipaddress.ip_network(f"{address}/64", strict=False))
        return str(address)

    def _blocked(self, ip: str) -> bool:
        now = time.monotonic()
        key = self._source(ip)
        recent = [t for t in self._auth_failures.get(key, []) if now - t < 60]
        self._auth_failures[key] = recent
        return len(recent) >= MAX_AUTH_FAILURES

    async def _handle_connection(self, reader, writer) -> None:
        info = writer.get_extra_info("peername")
        ip = info[0] if info else "?"
        try:
            if self._blocked(ip):
                return
            channel, host = await asyncio.wait_for(
                protocol.server_handshake(reader, writer, self._lookup), protocol.HANDSHAKE_TIMEOUT)
            hello = await asyncio.wait_for(channel.recv(), protocol.HANDSHAKE_TIMEOUT)
            if hello.get("t") != "hello":
                raise protocol.ProtocolError("beklenmeyen mesaj")
            await host.serve(channel, hello)
        except protocol.AuthError:
            self._auth_failures.setdefault(self._source(ip), []).append(time.monotonic())
            self.log(f"{ip} adresinden hatalı kodla bağlanma denemesi.", "warn")
        except (protocol.ProtocolError, asyncio.TimeoutError, asyncio.IncompleteReadError,
                ConnectionError, OSError):
            pass
        except Exception:
            log.exception("Bağlantı işlenemedi")
        finally:
            writer.close()
