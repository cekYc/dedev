"""Reaching the sharer from other networks without manual port forwarding.

Dedev has no server, so there is nobody to arrange real NAT hole punching.
What can be done from the sharer's side alone (only when the user turns on
"internet" sharing):
  * ask the home router to forward the session's TCP port: UPnP-IGD first,
    then NAT-PMP (RFC 6886); the mapping is renewed while sharing and removed
    afterwards,
  * IPv6 has no NAT (so no CGNAT either): ask the router's firewall to let
    connections to the port through (UPnP IGD v2 pinholes),
  * learn the public address with STUN (RFC 5389), to put it in the invite and
    to notice a carrier-grade NAT, where forwarding at home cannot help.
Plain blocking sockets in threads, like discovery.py.
"""
from __future__ import annotations

import asyncio
import ipaddress
import logging
import re
import secrets
import socket
import struct
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

from . import discovery

STUN_SERVERS = ("stun.l.google.com:19302", "stun.cloudflare.com:3478")
SSDP_ADDRESS = ("239.255.255.250", 1900)
NATPMP_PORT = 5351
LEASE = 3600            # seconds; renewed at half time
MAX_REPLY = 64 * 1024
DESCRIPTION = "Dedev"

_MAGIC = 0x2112A442
_SSDP_TARGETS = ("urn:schemas-upnp-org:device:InternetGatewayDevice:1",
                 "urn:schemas-upnp-org:device:InternetGatewayDevice:2",
                 "urn:schemas-upnp-org:service:WANIPConnection:1",
                 "urn:schemas-upnp-org:service:WANPPPConnection:1")
_CGNAT = ipaddress.ip_network("100.64.0.0/10")

log = logging.getLogger(__name__)


class NatError(Exception):
    pass


def is_public(ip: str) -> bool:
    try:
        address = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return address.is_global and address not in _CGNAT


# ----------------------------------------------------------------------- STUN

def stun_query(server: tuple[str, int], timeout: float = 1.5) -> tuple[str, int]:
    """(public ip, port) as seen by a STUN server (binding request over UDP)."""
    tid = secrets.token_bytes(12)
    request = struct.pack("!HHI", 0x0001, 0, _MAGIC) + tid
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.settimeout(timeout / 3)
        for _ in range(3):
            sock.sendto(request, server)
            try:
                data, _ = sock.recvfrom(2048)
            except (socket.timeout, OSError):
                continue
            found = _parse_stun(data, tid)
            if found:
                return found
    raise NatError(f"STUN sunucusu yanıt vermedi: {server[0]}:{server[1]}")


def _parse_stun(data: bytes, tid: bytes) -> tuple[str, int] | None:
    if len(data) < 20:
        return None
    kind, length, cookie = struct.unpack("!HHI", data[:8])
    if kind != 0x0101 or cookie != _MAGIC or data[8:20] != tid:
        return None
    pos, end, plain = 20, min(len(data), 20 + length), None
    while pos + 4 <= end:
        attr, size = struct.unpack("!HH", data[pos:pos + 4])
        value = data[pos + 4:pos + 4 + size]
        pos += 4 + size + (-size % 4)
        if len(value) < 8 or value[1] != 0x01:  # IPv4 only
            continue
        port = struct.unpack("!H", value[2:4])[0]
        raw = struct.unpack("!I", value[4:8])[0]
        if attr == 0x0020:  # XOR-MAPPED-ADDRESS
            return socket.inet_ntoa(struct.pack("!I", raw ^ _MAGIC)), port ^ (_MAGIC >> 16)
        if attr == 0x0001:  # MAPPED-ADDRESS (old servers)
            plain = socket.inet_ntoa(value[4:8]), port
    return plain


def public_address(servers=STUN_SERVERS) -> str | None:
    for server in servers:
        try:
            host, _, port = server.rpartition(":")
            ip = socket.getaddrinfo(host, int(port), socket.AF_INET, socket.SOCK_DGRAM)[0][4][0]
            return stun_query((ip, int(port)))[0]
        except (OSError, ValueError, NatError) as exc:
            log.info("STUN %s: %s", server, exc)
    return None


# -------------------------------------------------------------------- gateway

def default_gateway() -> str | None:
    try:
        if sys.platform == "win32":
            return _gateway_windows()
        if sys.platform.startswith("linux"):
            with open("/proc/net/route", encoding="ascii") as f:
                for line in f.readlines()[1:]:
                    fields = line.split()
                    if len(fields) > 2 and fields[1] == "00000000" and fields[2] != "00000000":
                        return socket.inet_ntoa(struct.pack("<I", int(fields[2], 16)))
        out = subprocess.run(["route", "-n", "get", "default"], capture_output=True, text=True,
                             timeout=3).stdout
        match = re.search(r"gateway:\s*(\d+\.\d+\.\d+\.\d+)", out)
        return match.group(1) if match else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def _gateway_windows() -> str | None:
    import ctypes
    row = (ctypes.c_uint32 * 14)()  # MIB_IPFORWARDROW; dwForwardNextHop is the 4th field
    dest = struct.unpack("<I", socket.inet_aton("8.8.8.8"))[0]
    if ctypes.windll.iphlpapi.GetBestRoute(dest, 0, ctypes.byref(row)) != 0:
        return None
    hop = socket.inet_ntoa(struct.pack("<I", row[3]))
    return None if hop == "0.0.0.0" else hop


def local_ip_towards(ip: str) -> str:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.connect((ip, 9))
        return s.getsockname()[0]


# ---------------------------------------------------------------------- UPnP

class Igd:
    """A router's WANIPConnection (or WANPPPConnection) service."""

    def __init__(self, control_url: str, service: str, host: str, firewall: "Igd | None" = None):
        self.control_url, self.service, self.host = control_url, service, host
        self.firewall = firewall  # its WANIPv6FirewallControl service (IGD v2), if it has one

    def _call(self, action: str, args: dict, timeout: float = 3.0) -> dict:
        body = "".join(f"<{k}>{v}</{k}>" for k, v in args.items())
        envelope = ('<?xml version="1.0"?><s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
                    's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/"><s:Body>'
                    f'<u:{action} xmlns:u="{self.service}">{body}</u:{action}></s:Body></s:Envelope>')
        request = urllib.request.Request(self.control_url, data=envelope.encode(), method="POST", headers={
            "Content-Type": 'text/xml; charset="utf-8"', "SOAPAction": f'"{self.service}#{action}"'})
        try:
            with _opener().open(request, timeout=timeout) as response:
                data = response.read(MAX_REPLY)
        except urllib.error.HTTPError as exc:  # UPnP errors come as HTTP 500
            code = re.search(rb"<errorCode>\s*(\d+)\s*</errorCode>", exc.read(MAX_REPLY) or b"")
            raise NatError(f"UPnP {action}: hata {code.group(1).decode() if code else exc.code}",
                           ) from None
        except (OSError, ValueError) as exc:
            raise NatError(f"UPnP {action}: {exc}") from exc
        try:
            root = ET.fromstring(data)
        except ET.ParseError as exc:
            raise NatError(f"UPnP {action}: anlaşılmayan yanıt ({exc})") from None
        result = {}
        for element in root.iter():
            if len(element) == 0 and element.text is not None:
                result[element.tag.rsplit("}", 1)[-1]] = element.text.strip()
        return result

    def external_ip(self) -> str | None:
        return self._call("GetExternalIPAddress", {}).get("NewExternalIPAddress") or None

    def add(self, external: int, internal: int, client: str, lease: int) -> None:
        self._call("AddPortMapping", {
            "NewRemoteHost": "", "NewExternalPort": external, "NewProtocol": "TCP",
            "NewInternalPort": internal, "NewInternalClient": client, "NewEnabled": 1,
            "NewPortMappingDescription": DESCRIPTION, "NewLeaseDuration": lease})

    def delete(self, external: int) -> None:
        self._call("DeletePortMapping", {"NewRemoteHost": "", "NewExternalPort": external,
                                         "NewProtocol": "TCP"})

    # WANIPv6FirewallControl: IPv6 has no NAT, but the router's firewall drops unasked traffic.
    def add_pinhole(self, client: str, port: int, lease: int, remote: str = "") -> str:
        return self._call("AddPinhole", {
            "RemoteHost": remote, "RemotePort": 0, "InternalClient": client,
            "InternalPort": port, "Protocol": 6, "LeaseTime": lease}).get("UniqueID", "")

    def update_pinhole(self, uid: str, lease: int) -> None:
        self._call("UpdatePinhole", {"UniqueID": uid, "NewLeaseTime": lease})

    def delete_pinhole(self, uid: str) -> None:
        self._call("DeletePinhole", {"UniqueID": uid})


def _opener():
    # Talk to the router directly: never through a configured HTTP proxy.
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def discover_igd(ssdp=SSDP_ADDRESS, timeout: float = 2.0) -> Igd | None:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
        gateway = default_gateway() if ipaddress.ip_address(ssdp[0]).is_multicast else None
        if gateway:  # Windows may otherwise send it out of a virtual adapter (Wi-Fi Direct...)
            try:
                sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF,
                                socket.inet_aton(local_ip_towards(gateway)))
            except OSError:
                pass
        sock.settimeout(timeout)
        for target in _SSDP_TARGETS:
            sock.sendto((f"M-SEARCH * HTTP/1.1\r\nHOST: {ssdp[0]}:{ssdp[1]}\r\n"
                         f'MAN: "ssdp:discover"\r\nMX: 1\r\nST: {target}\r\n\r\n').encode(), ssdp)
        seen = set()
        while True:
            try:
                data, (sender, _) = sock.recvfrom(4096)
            except (socket.timeout, OSError):
                return None
            match = re.search(rb"^location:\s*(\S+)", data, re.IGNORECASE | re.MULTILINE)
            if not match:
                continue
            location = match.group(1).decode("ascii", "replace")
            parts = urllib.parse.urlsplit(location)
            # Only the device that answered, only plain HTTP: nothing else gets fetched.
            if parts.scheme != "http" or parts.hostname != sender or location in seen:
                continue
            seen.add(location)
            try:
                igd = _read_description(location, sender)
            except (OSError, ValueError, ET.ParseError) as exc:
                log.info("UPnP açıklaması okunamadı %s: %s", location, exc)
                continue
            if igd is not None:
                return igd


def _read_description(location: str, sender: str) -> Igd | None:
    with _opener().open(location, timeout=3) as response:
        root = ET.fromstring(response.read(MAX_REPLY))
    base = location
    for element in root.iter():
        if element.tag.endswith("URLBase") and element.text:
            base = element.text.strip()
    found: dict[str, Igd] = {}
    for service in root.iter():
        if not service.tag.endswith("service"):
            continue
        fields = {child.tag.rsplit("}", 1)[-1]: (child.text or "").strip() for child in service}
        kind = fields.get("serviceType", "")
        control = urllib.parse.urljoin(base, fields.get("controlURL", ""))
        if not fields.get("controlURL") or urllib.parse.urlsplit(control).hostname != sender:
            continue
        for name in ("WANIPConnection", "WANPPPConnection", "WANIPv6FirewallControl"):
            if name in kind and name not in found:
                found[name] = Igd(control, kind, sender)
    igd = found.get("WANIPConnection") or found.get("WANPPPConnection")
    if igd is not None:
        igd.firewall = found.get("WANIPv6FirewallControl")
    return igd


# ------------------------------------------------------------------- NAT-PMP

def _natpmp(gateway: str, request: bytes, size: int, port: int = NATPMP_PORT) -> bytes:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        wait = 0.25
        for _ in range(4):
            sock.settimeout(wait)
            sock.sendto(request, (gateway, port))
            try:
                data, (sender, _) = sock.recvfrom(64)
            except (socket.timeout, OSError):
                wait *= 2
                continue
            if sender == gateway and len(data) >= size and data[1] == request[1] + 128:
                result = struct.unpack("!H", data[2:4])[0]
                if result:
                    raise NatError(f"NAT-PMP hata {result}")
                return data
    raise NatError("NAT-PMP yanıt yok")


def natpmp_external_ip(gateway: str, port: int = NATPMP_PORT) -> str:
    return socket.inet_ntoa(_natpmp(gateway, b"\x00\x00", 12, port)[8:12])


def natpmp_map(gateway: str, internal: int, external: int, lifetime: int,
               port: int = NATPMP_PORT) -> int:
    data = _natpmp(gateway, struct.pack("!BBHHHI", 0, 2, 0, internal, external, lifetime), 16, port)
    return struct.unpack("!H", data[10:12])[0]


# --------------------------------------------------------------------- mapper

class PortMapper:
    """Keeps the sharer's TCP port reachable from the internet while it shares.

    IPv4: a port mapping on the router (UPnP, else NAT-PMP). IPv6 (``ipv6`` lists
    this computer's public addresses): a pinhole in the router's firewall when it
    supports that (UPnP IGD v2); otherwise it depends on the router's settings.
    """

    def __init__(self, port: int, *, ipv6=(), stun_servers=STUN_SERVERS, ssdp=SSDP_ADDRESS,
                 gateway: str | None = None, natpmp_port: int = NATPMP_PORT,
                 lease: int = LEASE, timeout: float = 2.0):
        self.port, self.ipv6 = port, list(ipv6)
        self.stun_servers, self.ssdp, self.gateway = stun_servers, ssdp, gateway
        self.natpmp_port, self.lease, self.timeout = natpmp_port, lease, timeout
        self.status = {"state": "working", "address": "", "method": "", "detail": "",
                       "ipv6": [], "ipv6_state": ""}
        self._found: Igd | None = None
        self._igd: Igd | None = None
        self._external_port = 0
        self._lease_used = 0
        self._natpmp_gateway = ""
        self._pinholes: list[tuple[Igd, str]] = []
        self._renewer: asyncio.Task | None = None

    @property
    def address(self) -> tuple[str, int] | None:
        """Where others on the internet can reach us over IPv4, if anywhere."""
        if self.status["state"] in ("open", "direct") and self.status["address"]:
            host, _, port = self.status["address"].rpartition(":")
            return host, int(port)
        return None

    async def open(self) -> dict:
        self.status = await asyncio.to_thread(self._open)
        if self.status["state"] != "open":  # a mapping that does not help (CGNAT): undo it
            await asyncio.to_thread(self._remove_ipv4)
        if self._igd is not None or self._natpmp_gateway or self._pinholes:
            self._renewer = asyncio.get_running_loop().create_task(self._renew())
        return self.status

    async def close(self) -> None:
        if self._renewer is not None:
            self._renewer.cancel()
            self._renewer = None
        await asyncio.to_thread(self._remove_ipv4)
        await asyncio.to_thread(self._remove_ipv6)
        self.status = dict(self.status, state="off", ipv6_state="")

    def _open(self) -> dict:
        try:
            self._found = discover_igd(self.ssdp, self.timeout)
        except (OSError, ValueError) as exc:
            log.info("UPnP: %s", exc)
        status = self._open_ipv4()
        status.update(self._open_ipv6())
        return status

    def _open_ipv4(self) -> dict:
        public = None
        if self.stun_servers:
            public = public_address(self.stun_servers)
        mapped, method = None, ""
        for name, attempt in (("UPnP", self._map_upnp), ("NAT-PMP", self._map_natpmp)):
            try:
                mapped, method = attempt(), name
                break
            except (NatError, OSError, ValueError) as exc:  # routers answer all sorts of things
                log.info("%s: %s", name, exc)
        if mapped is not None:
            ip, port = mapped
            if ip and not is_public(ip) and public and public != ip:
                return {"state": "cgnat", "address": "", "method": method,
                        "detail": f"Yönlendiricinin dış adresi ({ip}) bile özel bir adres; internet "
                                  "sağlayıcın ikinci bir NAT kullanıyor (CGNAT), IPv4 ile port açmak "
                                  "işe yaramaz."}
            ip = ip if ip and is_public(ip) else public
            if ip:
                return {"state": "open", "address": f"{ip}:{port}", "method": method,
                        "detail": f"Yönlendiricide {method} ile port açıldı."}
            return {"state": "failed", "address": "", "method": method,
                    "detail": "Port açıldı ama genel adres öğrenilemedi."}
        local = discovery.local_ipv4_addresses()
        if public and public in local:  # no NAT at all: reachable unless a firewall blocks it
            return {"state": "direct", "address": f"{public}:{self.port}", "method": "doğrudan",
                    "detail": "Bu bilgisayar doğrudan internete bağlı."}
        return {"state": "failed", "address": "", "method": "",
                "detail": "Yönlendirici otomatik port açmaya izin vermedi (UPnP/NAT-PMP kapalı "
                          "olabilir)." + (f" Genel adresin: {public}." if public else "")}

    def _open_ipv6(self) -> dict:
        if not self.ipv6:
            return {"ipv6": [], "ipv6_state": ""}
        firewall = self._found.firewall if self._found is not None else None
        opened = []
        for ip in self.ipv6 if firewall is not None else []:
            for remote in ("", "::"):  # "any remote host", as different routers spell it
                try:
                    uid = firewall.add_pinhole(ip, self.port, self.lease, remote)
                except NatError as exc:
                    log.info("IPv6 güvenlik duvarı (%s): %s", ip, exc)
                    continue
                self._pinholes.append((firewall, uid))
                opened.append(ip)
                break
        return {"ipv6": list(self.ipv6), "ipv6_state": "open" if opened else "unknown"}

    def _map_upnp(self) -> tuple[str | None, int]:
        igd = self._found
        if igd is None:
            raise NatError("UPnP yönlendirici bulunamadı")
        client = local_ip_towards(igd.host)
        for external in [self.port + i for i in range(5)]:
            for lease in (self.lease, 0):  # some routers only take permanent mappings
                try:
                    igd.add(external, self.port, client, lease)
                except NatError as exc:
                    if "725" in str(exc):
                        continue
                    if "718" in str(exc):  # port taken by another computer
                        break
                    raise
                self._igd, self._external_port, self._lease_used = igd, external, lease
                try:
                    ip = igd.external_ip()
                except NatError:
                    ip = None
                return ip, external
        raise NatError("UPnP: uygun dış port yok")

    def _map_natpmp(self) -> tuple[str | None, int]:
        gateway = self.gateway or default_gateway()
        if not gateway:
            raise NatError("ağ geçidi bulunamadı")
        external = natpmp_map(gateway, self.port, self.port, self.lease, self.natpmp_port)
        self._natpmp_gateway, self._external_port = gateway, external
        try:
            ip = natpmp_external_ip(gateway, self.natpmp_port)
        except NatError:
            ip = None
        return ip, external

    def _remove_ipv4(self) -> None:
        try:
            if self._igd is not None:
                self._igd.delete(self._external_port)
            elif self._natpmp_gateway:
                natpmp_map(self._natpmp_gateway, self.port, 0, 0, self.natpmp_port)
        except (NatError, OSError) as exc:
            log.info("Port eşlemesi kaldırılamadı: %s", exc)
        self._igd, self._natpmp_gateway = None, ""

    def _remove_ipv6(self) -> None:
        for firewall, uid in self._pinholes:
            try:
                firewall.delete_pinhole(uid)
            except (NatError, OSError) as exc:
                log.info("IPv6 güvenlik duvarı kuralı kaldırılamadı: %s", exc)
        self._pinholes = []

    async def _renew(self) -> None:
        while True:
            await asyncio.sleep(max(self.lease / 2, 1))
            try:
                if self._igd is not None:
                    if self._lease_used:
                        await asyncio.to_thread(self._igd.add, self._external_port, self.port,
                                                local_ip_towards(self._igd.host), self._lease_used)
                elif self._natpmp_gateway:
                    await asyncio.to_thread(natpmp_map, self._natpmp_gateway, self.port,
                                            self._external_port, self.lease, self.natpmp_port)
                for firewall, uid in self._pinholes:
                    await asyncio.to_thread(firewall.update_pinhole, uid, self.lease)
            except (NatError, OSError) as exc:
                log.warning("Port eşlemesi yenilenemedi: %s", exc)
