"""Wire protocol between peers.

Frames are 4-byte length prefixed. The first messages are a plaintext
handshake in which both sides prove knowledge of the session code (HMAC
challenge/response with a key derived from the code; the code itself never
goes over the wire). Everything after that is JSON encrypted with AES-256-GCM
using per-connection keys.

Session messages (version 2), "p" is the path inside the session:
  peer -> host  hello{name, cid, role, known{p: ver}}, save{p, parent, content | dir},
                delete{p, parent}, presence{files}, ping, bye
  host -> peer  welcome{you, kind, name, peers, entries, presence, snap} followed by
                `snap` chunks of a tar.gz with the contents the peer does not know,
                update{p, ver, author, content | dir | deleted, yours}, reject{p, ver},
                peers{peers}, presence{who, files}, pong, end{reason}
"""
from __future__ import annotations

import asyncio
import base64
import binascii
import hashlib
import hmac
import json
import os
import zlib

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

PROTOCOL_VERSION = 2
MAX_FRAME = 64 * 1024 * 1024
HANDSHAKE_TIMEOUT = 15
CONNECT_TIMEOUT = 5


class ProtocolError(Exception):
    pass


class AuthError(ProtocolError):
    pass


class SessionNotFound(ProtocolError):
    pass


class VersionMismatch(ProtocolError):
    pass


_REMOTE_ERRORS = {
    "auth": (AuthError, "Kod doğrulanamadı."),
    "not_found": (SessionNotFound, "Bu kodla açık bir oturum yok (oturum kapanmış olabilir)."),
    "version": (VersionMismatch, "Dedev sürümleri uyumsuz; iki taraf da güncel sürümü kullanmalı."),
}


def pack(data: bytes) -> str:
    return base64.b64encode(zlib.compress(data, 6)).decode("ascii")


def unpack(text: str) -> bytes:
    try:
        inflater = zlib.decompressobj()
        data = inflater.decompress(base64.b64decode(text), MAX_FRAME)
    except (binascii.Error, zlib.error, TypeError) as exc:
        raise ProtocolError("bozuk içerik") from exc
    if inflater.unconsumed_tail:
        raise ProtocolError("içerik çok büyük")
    return data


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _unb64(text, size: int) -> bytes:
    try:
        data = base64.b64decode(text, validate=True)
    except (binascii.Error, TypeError, ValueError) as exc:
        raise ProtocolError("bozuk el sıkışma") from exc
    if len(data) != size:
        raise ProtocolError("bozuk el sıkışma")
    return data


def _mac(key: bytes, label: bytes, *parts: bytes) -> bytes:
    return hmac.new(key, label + b"".join(parts), hashlib.sha256).digest()


def _frame(payload: bytes) -> bytes:
    return len(payload).to_bytes(4, "big") + payload


async def _read_frame(reader: asyncio.StreamReader) -> bytes:
    size = int.from_bytes(await reader.readexactly(4), "big")
    if size > MAX_FRAME:
        raise ProtocolError("çerçeve çok büyük")
    return await reader.readexactly(size)


def _decode(data: bytes) -> dict:
    try:
        msg = json.loads(data)
    except ValueError as exc:
        raise ProtocolError("bozuk mesaj") from exc
    if not isinstance(msg, dict):
        raise ProtocolError("bozuk mesaj")
    return msg


async def _send_plain(writer: asyncio.StreamWriter, msg: dict) -> None:
    writer.write(_frame(json.dumps(msg).encode()))
    await writer.drain()


async def _recv_plain(reader: asyncio.StreamReader) -> dict:
    msg = _decode(await _read_frame(reader))
    if msg.get("t") == "error":
        cls, text = _REMOTE_ERRORS.get(msg.get("code"), (ProtocolError, "Bağlantı reddedildi."))
        raise cls(text)
    return msg


class Channel:
    """Authenticated, encrypted message stream."""

    def __init__(self, reader, writer, send_key: bytes, recv_key: bytes):
        self.reader, self.writer = reader, writer
        self._send_aead, self._recv_aead = AESGCM(send_key), AESGCM(recv_key)
        self._send_counter = self._recv_counter = 0
        self._lock = asyncio.Lock()

    @property
    def peer_ip(self) -> str:
        info = self.writer.get_extra_info("peername")
        return info[0] if info else "?"

    async def send(self, msg: dict) -> None:
        data = json.dumps(msg, separators=(",", ":")).encode()
        async with self._lock:
            nonce = self._send_counter.to_bytes(12, "big")
            self._send_counter += 1
            self.writer.write(_frame(self._send_aead.encrypt(nonce, data, None)))
            await self.writer.drain()

    async def recv(self) -> dict:
        blob = await _read_frame(self.reader)
        nonce = self._recv_counter.to_bytes(12, "big")
        self._recv_counter += 1
        try:
            return _decode(self._recv_aead.decrypt(nonce, blob, None))
        except InvalidTag as exc:
            raise ProtocolError("doğrulanamayan çerçeve") from exc

    def close(self) -> None:
        try:
            self.writer.close()
        except Exception:
            pass


async def client_handshake(reader, writer, sid: str, key: bytes) -> Channel:
    nc = os.urandom(16)
    await _send_plain(writer, {"t": "hi", "v": PROTOCOL_VERSION, "sid": sid, "nc": _b64(nc)})
    msg = await _recv_plain(reader)
    if msg.get("t") != "challenge":
        raise ProtocolError("beklenmeyen yanıt")
    ns = _unb64(msg.get("ns"), 16)
    await _send_plain(writer, {"t": "proof", "mac": _b64(_mac(key, b"dedev/client", ns, nc))})
    msg = await _recv_plain(reader)
    if msg.get("t") != "ok" or not hmac.compare_digest(
            _unb64(msg.get("mac"), 32), _mac(key, b"dedev/server", nc, ns)):
        raise AuthError("Karşı taraf doğrulanamadı.")
    return Channel(reader, writer, _mac(key, b"dedev/c2s", nc, ns), _mac(key, b"dedev/s2c", nc, ns))


async def server_handshake(reader, writer, lookup):
    """lookup(sid) -> (key, session) or None. Returns (Channel, session)."""
    msg = await _recv_plain(reader)
    if msg.get("t") != "hi":
        raise ProtocolError("beklenmeyen mesaj")
    if msg.get("v") != PROTOCOL_VERSION:
        await _send_plain(writer, {"t": "error", "code": "version"})
        raise VersionMismatch("sürüm uyumsuz")
    found = lookup(msg.get("sid"))
    if found is None:
        await _send_plain(writer, {"t": "error", "code": "not_found"})
        raise SessionNotFound("oturum yok")
    key, session = found
    nc = _unb64(msg.get("nc"), 16)
    ns = os.urandom(16)
    await _send_plain(writer, {"t": "challenge", "ns": _b64(ns)})
    msg = await _recv_plain(reader)
    if msg.get("t") != "proof" or not hmac.compare_digest(
            _unb64(msg.get("mac"), 32), _mac(key, b"dedev/client", ns, nc)):
        await _send_plain(writer, {"t": "error", "code": "auth"})
        raise AuthError("hatalı kod")
    await _send_plain(writer, {"t": "ok", "mac": _b64(_mac(key, b"dedev/server", nc, ns))})
    channel = Channel(reader, writer, _mac(key, b"dedev/s2c", nc, ns), _mac(key, b"dedev/c2s", nc, ns))
    return channel, session


CONNECT_STAGGER = 0.3


async def connect(addresses, sid: str, key: bytes):
    """Return (Channel, address) of the first (host, port) that works.

    Addresses are tried in order but without waiting for each to time out: the
    next one starts CONNECT_STAGGER seconds later (an invite lists the local and
    the public address; from another network the local one never answers).
    """
    addresses = list(addresses)
    errors = []

    async def attempt(address, delay):
        await asyncio.sleep(delay)
        writer = None
        try:
            reader, writer = await asyncio.wait_for(asyncio.open_connection(*address), CONNECT_TIMEOUT)
            channel = await asyncio.wait_for(client_handshake(reader, writer, sid, key), HANDSHAKE_TIMEOUT)
            return channel, address
        except (OSError, asyncio.TimeoutError, asyncio.IncompleteReadError, ProtocolError) as exc:
            errors.append(exc)
            if writer is not None:
                writer.close()
            raise

    tasks = [asyncio.ensure_future(attempt(a, i * CONNECT_STAGGER)) for i, a in enumerate(addresses)]
    winner = None
    try:
        for next_done in asyncio.as_completed(tasks):
            try:
                winner = await next_done
                break
            except (OSError, asyncio.TimeoutError, asyncio.IncompleteReadError, ProtocolError):
                continue
    finally:
        for task in tasks:
            task.cancel()
        for result in await asyncio.gather(*tasks, return_exceptions=True):
            if isinstance(result, tuple) and result is not winner:
                result[0].close()  # a second address that worked too
    if winner is not None:
        return winner
    # Prefer the most meaningful error (wrong code beats "connection refused").
    for cls in (AuthError, VersionMismatch, SessionNotFound, ProtocolError):
        for exc in errors:
            if isinstance(exc, cls):
                raise exc
    where = ", ".join(f"[{h}]:{p}" if ":" in h else f"{h}:{p}" for h, p in addresses)
    raise ConnectionError(f"Paylaşan bilgisayara bağlanılamadı ({where}).") from (errors[-1] if errors else None)
