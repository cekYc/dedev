"""Finding a session on the local network by its code (UDP broadcast).

The joiner broadcasts the session id (derived from the code, so the code is
never sent) and the host answers with its TCP port. Plain blocking sockets in
threads are used on purpose: on Windows an ICMP "port unreachable" makes the
next recvfrom() fail, which would silently stop an asyncio datagram transport.
"""
from __future__ import annotations

import asyncio
import json
import logging
import socket
import threading
import time

DISCOVERY_PORT = 47777

log = logging.getLogger(__name__)


def local_ipv4_addresses() -> list[str]:
    found = []
    try:  # address used for the default route
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            found.append(s.getsockname()[0])
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            found.append(info[4][0])
    except OSError:
        pass
    result = []
    for ip in found:
        if not ip.startswith("127.") and ip not in result:
            result.append(ip)
    return result


def _broadcast_targets() -> list[str]:
    targets = ["255.255.255.255", "127.0.0.1"]
    for ip in local_ipv4_addresses():
        subnet = ip.rsplit(".", 1)[0] + ".255"  # assumes the common /24 network
        if subnet not in targets:
            targets.append(subnet)
    return targets


class Responder:
    """Answers discovery requests for the sessions this computer hosts."""

    def __init__(self, port_for_sid, port: int = DISCOVERY_PORT):
        self._port_for_sid = port_for_sid
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        self._sock.bind(("", port))
        self._sock.settimeout(0.5)
        self._stopped = False
        self._thread = threading.Thread(target=self._run, name="dedev-discovery", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def close(self) -> None:
        self._stopped = True
        try:
            self._sock.close()
        except OSError:
            pass

    def _run(self) -> None:
        while not self._stopped:
            try:
                data, addr = self._sock.recvfrom(2048)
            except socket.timeout:
                continue
            except OSError:
                if self._stopped:
                    break
                time.sleep(0.05)
                continue
            try:
                msg = json.loads(data)
                sid = msg.get("sid") if msg.get("t") == "find" else None
            except (ValueError, AttributeError):
                continue
            port = self._port_for_sid(sid) if isinstance(sid, str) else None
            if port:
                reply = json.dumps({"t": "here", "sid": sid, "port": port}).encode()
                try:
                    self._sock.sendto(reply, addr)
                except OSError:
                    pass


def _find_blocking(sid: str, timeout: float, port: int) -> list[tuple[str, int]]:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    sock.bind(("", 0))
    sock.settimeout(0.2)
    payload = json.dumps({"t": "find", "sid": sid}).encode()
    targets = _broadcast_targets()
    found: list[tuple[str, int]] = []
    deadline = time.monotonic() + timeout
    next_send = 0.0
    first_answer = None
    try:
        while time.monotonic() < deadline:
            now = time.monotonic()
            if first_answer is not None and now - first_answer > 0.4:
                break  # give other interfaces a moment to answer, then stop
            if now >= next_send:
                for target in targets:
                    try:
                        sock.sendto(payload, (target, port))
                    except OSError:
                        pass
                next_send = now + 0.6
            try:
                data, addr = sock.recvfrom(2048)
            except socket.timeout:
                continue
            except OSError:  # e.g. WSAECONNRESET caused by ICMP on Windows
                continue
            try:
                msg = json.loads(data)
                ok = msg.get("t") == "here" and msg.get("sid") == sid
                answer = (addr[0], int(msg["port"]))
            except (ValueError, AttributeError, KeyError, TypeError):
                continue
            if ok and answer not in found:
                found.append(answer)
                if first_answer is None:
                    first_answer = time.monotonic()
    finally:
        sock.close()
    # Same machine answers last: prefer real network addresses for other peers.
    found.sort(key=lambda a: a[0].startswith("127."))
    return found


async def find(sid: str, timeout: float = 3.0, port: int = DISCOVERY_PORT) -> list[tuple[str, int]]:
    return await asyncio.to_thread(_find_blocking, sid, timeout, port)
