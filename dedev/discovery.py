"""Finding a session on the local network by its code (UDP broadcast).

The joiner broadcasts the session id (derived from the code, so the code is
never sent) and the host answers with its TCP port. Plain blocking sockets in
threads are used on purpose: on Windows an ICMP "port unreachable" makes the
next recvfrom() fail, which would silently stop an asyncio datagram transport.
"""
from __future__ import annotations

import asyncio
import ipaddress
import json
import logging
import socket
import struct
import sys
import threading
import time

DISCOVERY_PORT = 47777

log = logging.getLogger(__name__)


# Virtual networks friends use to reach each other: (name, range, an address inside it).
VPNS = (("Tailscale", ipaddress.ip_network("100.64.0.0/10"), "100.100.100.100"),
        ("Radmin VPN", ipaddress.ip_network("26.0.0.0/8"), "26.0.0.1"),
        ("Hamachi", ipaddress.ip_network("25.0.0.0/8"), "25.0.0.1"))
MAX_INVITE_ADDRESSES = 5


def _route_source(target: str) -> str | None:
    """Local address the system would use towards ``target`` (UDP connect sends nothing)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect((target, 1))
            return s.getsockname()[0]
    except OSError:
        return None


def _interface_addresses() -> list[str]:
    """Linux: every interface's address (getaddrinfo usually only knows 127.0.1.1 there)."""
    if not sys.platform.startswith("linux"):
        return []
    import fcntl
    found = []
    for _, name in socket.if_nameindex():
        if name.startswith(("lo", "docker", "br-", "veth", "virbr")):
            continue
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            try:  # SIOCGIFADDR
                packed = fcntl.ioctl(s.fileno(), 0x8915, struct.pack("256s", name[:15].encode()))
            except OSError:
                continue
        found.append(socket.inet_ntoa(packed[20:24]))
    return found


def local_ipv4_addresses() -> list[str]:
    """This computer's IPv4 addresses, the one of the default route first."""
    found = [_route_source("10.255.255.255")]
    found += [_route_source(probe) for _, _, probe in VPNS]
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            found.append(info[4][0])
    except OSError:
        pass
    found += _interface_addresses()
    result = []
    for ip in found:
        if ip and not ip.startswith(("127.", "169.254.", "0.")) and ip not in result:
            result.append(ip)
    return result


def vpn_name(ip: str) -> str:
    address = ipaddress.ip_address(ip)
    return next((name for name, network, _ in VPNS if address in network), "")


def invite_addresses() -> list[str]:
    """Addresses worth putting in an invite: the local network's first, then virtual
    networks (Tailscale, Radmin VPN, Hamachi), then any other adapter."""
    addresses = local_ipv4_addresses()
    first, rest = addresses[:1], addresses[1:]
    rest.sort(key=lambda ip: not vpn_name(ip))  # stable: keeps the system's order otherwise
    return (first + rest)[:MAX_INVITE_ADDRESSES]


def global_ipv6_addresses(limit: int = 2) -> list[str]:
    """Public IPv6 addresses of this computer (no NAT there, so no CGNAT either)."""
    found = []
    try:  # the address used towards the internet (on Windows the temporary one)
        with socket.socket(socket.AF_INET6, socket.SOCK_DGRAM) as s:
            s.connect(("2001:4860:4860::8888", 1))
            found.append(s.getsockname()[0])
    except OSError:
        pass
    try:
        found += [info[4][0] for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET6)]
    except OSError:
        pass
    result = []
    for ip in found:
        ip = ip.split("%", 1)[0]
        try:
            public = ipaddress.ip_address(ip).is_global
        except ValueError:
            continue
        if public and ip not in result:
            result.append(ip)
    return result[:limit]


def _broadcast_targets() -> list[str]:
    targets = ["255.255.255.255", "127.0.0.1"]
    for ip in local_ipv4_addresses():
        vpn = next((network for _, network, _ in VPNS if ipaddress.ip_address(ip) in network), None)
        if vpn is not None:  # Radmin VPN and Hamachi carry broadcasts like a real LAN
            subnet = str(vpn.broadcast_address)
        else:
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
