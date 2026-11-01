"""Reaching the sharer from other networks: STUN, UPnP-IGD and NAT-PMP against fakes on localhost."""
import asyncio
import re
import socket
import struct
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from dedev import codes, nat, protocol
from helpers import free_udp_port, wait_until

ROUTER_IP = "198.51.100.20"  # documentation addresses: never reachable for real
PUBLIC_IP = "203.0.113.7"
SOAP = 'xmlns:s="http://schemas.xmlsoap.org/soap/envelope/"'
SERVICE = 'xmlns:u="urn:schemas-upnp-org:service:WANIPConnection:1"'


class UdpServer:
    """Answers each datagram with handler(data) (None: no answer)."""

    def __init__(self, handler):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.settimeout(0.1)
        self.port = self.sock.getsockname()[1]
        self.handler, self.received, self.stopped = handler, [], False
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        while not self.stopped:
            try:
                data, addr = self.sock.recvfrom(4096)
            except (socket.timeout, OSError):
                continue
            self.received.append(data)
            reply = self.handler(data)
            if reply:
                self.sock.sendto(reply, addr)

    def close(self):
        self.stopped = True
        self.sock.close()


def stun_reply(ip, port, xor=True, tid=None):
    def handler(data):
        request_tid = tid or data[8:20]
        raw = struct.unpack("!I", socket.inet_aton(ip))[0]
        if xor:
            value = struct.pack("!BBHI", 0, 1, port ^ 0x2112, raw ^ 0x2112A442)
            attr = struct.pack("!HH", 0x0020, len(value)) + value
        else:
            value = struct.pack("!BBH", 0, 1, port) + socket.inet_aton(ip)
            attr = struct.pack("!HH", 0x0001, len(value)) + value
        software = b"fake"
        extra = struct.pack("!HH", 0x8022, len(software)) + software  # unknown attribute first
        body = extra + attr
        return struct.pack("!HHI", 0x0101, len(body), 0x2112A442) + request_tid + body
    return handler


class FakeRouter:
    """An UPnP internet gateway: SSDP answers + description + SOAP control."""

    def __init__(self, external_ip=ROUTER_IP, refuse_lease=False, taken=(), location_host=None):
        self.calls, self.mappings = [], {}
        router = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                body = (b'<?xml version="1.0"?><root xmlns="urn:schemas-upnp-org:device-1-0"><device>'
                        b"<deviceList><device><serviceList><service>"
                        b"<serviceType>urn:schemas-upnp-org:service:WANIPConnection:1</serviceType>"
                        b"<controlURL>/ctl/IPConn</controlURL></service></serviceList></device>"
                        b"</deviceList></device></root>")
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                data = self.rfile.read(int(self.headers["Content-Length"])).decode()
                action = self.headers["SOAPAction"].strip('"').split("#")[1]
                fields = dict(re.findall(r"<(New\w+)>([^<]*)</\1>", data))
                router.calls.append((action, fields))
                error = None
                if action == "AddPortMapping":
                    port, lease = int(fields["NewExternalPort"]), int(fields["NewLeaseDuration"])
                    if port in taken:
                        error = 718
                    elif refuse_lease and lease:
                        error = 725
                    else:
                        router.mappings[port] = fields
                elif action == "DeletePortMapping":
                    router.mappings.pop(int(fields["NewExternalPort"]), None)
                if error:
                    body = (f"<s:Envelope {SOAP}><s:Body><s:Fault><detail><UPnPError><errorCode>{error}"
                            "</errorCode></UPnPError></detail></s:Fault></s:Body></s:Envelope>")
                    self.send_response(500)
                else:
                    body = (f"<s:Envelope {SOAP}><s:Body><u:{action}Response {SERVICE}>"
                            f"<NewExternalIPAddress>{external_ip}</NewExternalIPAddress>"
                            f"</u:{action}Response></s:Body></s:Envelope>")
                    self.send_response(200)
                payload = body.encode()
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

        self.http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.http.serve_forever, daemon=True).start()
        host = location_host or "127.0.0.1"
        location = f"http://{host}:{self.http.server_address[1]}/desc.xml"
        self.ssdp = UdpServer(lambda data: b"HTTP/1.1 200 OK\r\nLOCATION: " + location.encode()
                              + b"\r\nST: urn:schemas-upnp-org:device:InternetGatewayDevice:1\r\n\r\n")

    def close(self):
        self.ssdp.close()
        self.http.shutdown()


def natpmp_handler(external_ip, mapped_port=None):
    def handler(data):
        if data[:2] == b"\x00\x00":
            return struct.pack("!BBHI", 0, 128, 0, 1) + socket.inet_aton(external_ip)
        _, op, _, internal, suggested, lifetime = struct.unpack("!BBHHHI", data)
        port = 0 if lifetime == 0 else (mapped_port or suggested)
        return struct.pack("!BBHIHHI", 0, 130, 0, 1, internal, port, lifetime)
    return handler


@pytest.fixture
def servers():
    made = []

    def keep(server):
        made.append(server)
        return server
    yield keep
    for server in made:
        server.close()


def no_ssdp():
    return ("127.0.0.1", free_udp_port())  # nobody answers there


def test_stun_query_and_old_servers(servers):
    stun = servers(UdpServer(stun_reply(PUBLIC_IP, 40001)))
    assert nat.stun_query(("127.0.0.1", stun.port)) == (PUBLIC_IP, 40001)
    old = servers(UdpServer(stun_reply(PUBLIC_IP, 40002, xor=False)))
    assert nat.stun_query(("127.0.0.1", old.port)) == (PUBLIC_IP, 40002)
    forged = servers(UdpServer(stun_reply(PUBLIC_IP, 1, tid=b"x" * 12)))  # not our request
    with pytest.raises(nat.NatError):
        nat.stun_query(("127.0.0.1", forged.port), timeout=0.6)
    assert nat.public_address([f"127.0.0.1:{stun.port}"]) == PUBLIC_IP
    assert nat.public_address([f"127.0.0.1:{free_udp_port()}"]) is None


def test_is_public():
    assert nat.is_public("203.0.113.7") is False  # documentation range
    assert nat.is_public("8.8.8.8")
    assert not nat.is_public("192.168.1.5") and not nat.is_public("100.64.3.4")
    assert not nat.is_public("nonsense")


def run(coro):
    return asyncio.run(coro)


async def open_and_close(mapper):
    status = await mapper.open()
    address = mapper.address
    await mapper.close()
    return status, address


def test_upnp_mapping(servers, monkeypatch):
    monkeypatch.setattr(nat, "is_public", lambda ip: ip in (ROUTER_IP, PUBLIC_IP))
    router = servers(FakeRouter())
    mapper = nat.PortMapper(47800, stun_servers=(), ssdp=("127.0.0.1", router.ssdp.port), timeout=1)
    status, address = run(open_and_close(mapper))
    assert status["state"] == "open" and status["method"] == "UPnP"
    assert address == (ROUTER_IP, 47800)
    add = next(f for a, f in router.calls if a == "AddPortMapping")
    assert add["NewInternalPort"] == "47800" and add["NewInternalClient"] == "127.0.0.1"
    assert add["NewLeaseDuration"] == str(nat.LEASE) and add["NewPortMappingDescription"] == "Dedev"
    assert router.mappings == {}  # removed on close
    assert ("DeletePortMapping", {"NewRemoteHost": "", "NewExternalPort": "47800",
                                  "NewProtocol": "TCP"}) in router.calls


def test_upnp_permanent_only_and_taken_port(servers, monkeypatch):
    monkeypatch.setattr(nat, "is_public", lambda ip: ip == ROUTER_IP)
    router = servers(FakeRouter(refuse_lease=True, taken=(47800,)))
    mapper = nat.PortMapper(47800, stun_servers=(), ssdp=("127.0.0.1", router.ssdp.port), timeout=1)
    status = run(mapper.open())
    assert status["address"] == f"{ROUTER_IP}:47801"
    assert router.mappings[47801]["NewLeaseDuration"] == "0"
    run(mapper.close())


def test_broken_router_answers_do_not_crash(servers):
    router = servers(FakeRouter(external_ip="<<kırık"))
    mapper = nat.PortMapper(47800, stun_servers=(), ssdp=("127.0.0.1", router.ssdp.port),
                            gateway="127.0.0.1", natpmp_port=free_udp_port(), timeout=0.5)
    status = run(mapper.open())
    assert status["state"] == "failed"
    run(mapper.close())


def test_ssdp_answer_pointing_elsewhere_is_ignored(servers):
    router = servers(FakeRouter(location_host="10.9.9.9"))
    assert nat.discover_igd(("127.0.0.1", router.ssdp.port), timeout=0.5) is None
    assert router.calls == []


def test_natpmp_when_there_is_no_upnp(servers, monkeypatch):
    monkeypatch.setattr(nat, "is_public", lambda ip: ip == ROUTER_IP)
    gateway = servers(UdpServer(natpmp_handler(ROUTER_IP, mapped_port=50000)))
    mapper = nat.PortMapper(47800, stun_servers=(), ssdp=no_ssdp(), gateway="127.0.0.1",
                            natpmp_port=gateway.port, timeout=0.3)
    status, address = run(open_and_close(mapper))
    assert status["method"] == "NAT-PMP" and address == (ROUTER_IP, 50000)
    _, op, _, internal, external, lifetime = struct.unpack("!BBHHHI", gateway.received[-1])
    assert (op, internal, lifetime) == (2, 47800, 0)  # mapping removed


def test_carrier_grade_nat_is_detected(servers, monkeypatch):
    monkeypatch.setattr(nat, "is_public", lambda ip: ip == PUBLIC_IP)
    router = servers(FakeRouter(external_ip="100.64.0.9"))
    stun = servers(UdpServer(stun_reply(PUBLIC_IP, 1)))
    mapper = nat.PortMapper(47800, stun_servers=(f"127.0.0.1:{stun.port}",),
                            ssdp=("127.0.0.1", router.ssdp.port), timeout=1)
    status, address = run(open_and_close(mapper))
    assert status["state"] == "cgnat" and address is None and "CGNAT" in status["detail"]


def test_nothing_works(servers):
    stun = servers(UdpServer(stun_reply(PUBLIC_IP, 1)))
    mapper = nat.PortMapper(47800, stun_servers=(f"127.0.0.1:{stun.port}",), ssdp=no_ssdp(),
                            gateway="127.0.0.1", natpmp_port=free_udp_port(), timeout=0.3)
    status, address = run(open_and_close(mapper))
    assert status["state"] == "failed" and address is None and PUBLIC_IP in status["detail"]


def test_connect_does_not_wait_for_an_unreachable_first_address():
    async def scenario():
        key, _ = codes.derive("AAAABBBB")

        async def handle(reader, writer):
            try:
                await protocol.server_handshake(reader, writer, lambda sid: (key, "s"))
            except protocol.ProtocolError:
                pass

        server = await asyncio.start_server(handle, "127.0.0.1", 0)
        good = ("127.0.0.1", server.sockets[0].getsockname()[1])
        started = time.monotonic()
        channel, address = await protocol.connect([("198.51.100.1", 9), good], "sid", key)
        elapsed = time.monotonic() - started
        channel.close()
        server.close()
        return address, elapsed

    address, elapsed = asyncio.run(scenario())
    assert address[0] == "127.0.0.1" and elapsed < protocol.CONNECT_TIMEOUT / 2


def test_engine_opens_and_closes_the_port_while_sharing(tmp_path, peers, servers, monkeypatch):
    from dedev import discovery
    if not discovery.local_ipv4_addresses():
        pytest.skip("no network address")
    monkeypatch.setattr(nat, "is_public", lambda ip: ip == ROUTER_IP)
    router = servers(FakeRouter())
    options = {"stun_servers": (), "ssdp": ("127.0.0.1", router.ssdp.port), "timeout": 1}
    eray = peers("eray", internet=True, nat_options=options)
    melih = peers("melih")
    folder = tmp_path / "proje"
    folder.mkdir()
    (folder / "a.py").write_bytes(b"print(1)\n")
    shared = eray.share(folder)
    wait_until(lambda: eray.engine.network["state"] == "open", message="port açılmadı")
    port = eray.engine.port
    invite = eray.engine.invite(eray.engine.clients[shared["id"]].code)
    assert invite.endswith(f",{ROUTER_IP}:{port}")
    assert any("İnternetten katılım açık" in t for t in eray.logs())
    assert any(k == "network" and d["state"] == "open" for k, d in eray.events)

    # The invite works with both addresses: the unreachable public one does not slow it down.
    info = melih.call(melih.engine.join(invite))
    joined = melih.call(melih.engine.start_join(info["id"], str(tmp_path / "kopya")))
    assert (tmp_path / "kopya" / "a.py").read_bytes() == b"print(1)\n"
    assert joined["kind"] == "folder"

    eray.call(eray.engine.set_internet(False))
    assert router.mappings == {} and eray.engine.network["state"] == "off"
    eray.call(eray.engine.set_internet(True))
    wait_until(lambda: router.mappings, message="yeniden açılmadı")
    eray.call(eray.engine.leave(shared["id"]))
    assert router.mappings == {}
