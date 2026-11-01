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

    def __init__(self, external_ip=ROUTER_IP, refuse_lease=False, taken=(), location_host=None,
                 firewall=False, wildcard="::"):
        self.calls, self.mappings, self.pinholes = [], {}, {}
        router = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                body = (b'<?xml version="1.0"?><root xmlns="urn:schemas-upnp-org:device-1-0"><device>'
                        b"<deviceList><device><serviceList><service>"
                        b"<serviceType>urn:schemas-upnp-org:service:WANIPConnection:1</serviceType>"
                        b"<controlURL>/ctl/IPConn</controlURL></service>"
                        + (b"<service><serviceType>urn:schemas-upnp-org:service:"
                           b"WANIPv6FirewallControl:1</serviceType>"
                           b"<controlURL>/ctl/IP6FW</controlURL></service>" if firewall else b"")
                        + b"</serviceList></device></deviceList></device></root>")
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                data = self.rfile.read(int(self.headers["Content-Length"])).decode()
                action = self.headers["SOAPAction"].strip('"').split("#")[1]
                fields = dict(re.findall(r"<(\w+)>([^<]*)</\1>", data))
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
                elif action == "AddPinhole":  # this router only takes "::" as "any host"
                    if fields.get("RemoteHost", "") != wildcard:
                        error = 402
                    else:
                        uid = str(len(router.pinholes) + 7)
                        router.pinholes[uid] = fields
                elif action == "DeletePinhole":
                    router.pinholes.pop(fields["UniqueID"], None)
                if error:
                    body = (f"<s:Envelope {SOAP}><s:Body><s:Fault><detail><UPnPError><errorCode>{error}"
                            "</errorCode></UPnPError></detail></s:Fault></s:Body></s:Envelope>")
                    self.send_response(500)
                else:
                    extra = f"<UniqueID>{uid}</UniqueID>" if action == "AddPinhole" else ""
                    body = (f"<s:Envelope {SOAP}><s:Body><u:{action}Response {SERVICE}>"
                            f"<NewExternalIPAddress>{external_ip}</NewExternalIPAddress>{extra}"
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
    status = run(mapper.open())
    assert status["state"] == "cgnat" and mapper.address is None and "CGNAT" in status["detail"]
    assert router.mappings == {}  # useless behind CGNAT: removed at once, not kept open
    run(mapper.close())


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


def test_invite_addresses_put_virtual_networks_right_after_the_local_one(monkeypatch):
    from dedev import discovery
    monkeypatch.setattr(discovery, "local_ipv4_addresses", lambda: [
        "192.168.1.5", "172.20.0.1", "100.101.1.2", "26.1.2.3", "10.0.0.7", "10.0.0.8"])
    assert discovery.invite_addresses() == [
        "192.168.1.5", "100.101.1.2", "26.1.2.3", "172.20.0.1", "10.0.0.7"]
    assert discovery.vpn_name("100.101.1.2") == "Tailscale"
    assert discovery.vpn_name("26.1.2.3") == "Radmin VPN" and discovery.vpn_name("10.0.0.7") == ""


def test_local_addresses_skip_loopback_link_local_and_duplicates(monkeypatch):
    from dedev import discovery
    routes = {"10.255.255.255": "192.168.1.5", "100.100.100.100": "100.90.1.1"}
    monkeypatch.setattr(discovery, "_route_source", lambda target: routes.get(target, "192.168.1.5"))
    monkeypatch.setattr(discovery.socket, "getaddrinfo", lambda *a, **k: [
        (0, 0, 0, "", (ip, 0)) for ip in ("127.0.0.1", "169.254.3.4", "192.168.1.5", "172.30.0.2")])
    monkeypatch.setattr(discovery, "_interface_addresses", lambda: ["100.90.1.1"])
    assert discovery.local_ipv4_addresses() == ["192.168.1.5", "100.90.1.1", "172.30.0.2"]


def test_friend_on_a_virtual_network_joins_quickly(tmp_path, peers, monkeypatch):
    """The invite lists addresses the friend cannot reach (home network) before the one
    that works (here: localhost, standing in for a Tailscale address)."""
    from dedev import discovery
    monkeypatch.setattr(discovery, "invite_addresses",
                        lambda: ["198.51.100.1", "198.51.100.2", "127.0.0.1"])
    eray, melih, ayse = peers("eray"), peers("melih"), peers("ayşe")
    folder = tmp_path / "proje"
    folder.mkdir()
    (folder / "a.py").write_bytes(b"x = 1\n")
    shared = eray.share(folder)
    invite = eray.engine.invite(eray.engine.clients[shared["id"]].code)
    port = eray.engine.port
    assert invite.endswith(f"@198.51.100.1:{port},198.51.100.2:{port},127.0.0.1:{port}")
    for friend, target in ((melih, tmp_path / "m"), (ayse, tmp_path / "a")):
        started = time.monotonic()
        info = friend.call(friend.engine.join(invite))
        friend.call(friend.engine.start_join(info["id"], str(target)))
        assert time.monotonic() - started < 4
    (tmp_path / "m" / "a.py").write_bytes(b"x = 'melih'\n")
    wait_until(lambda: (tmp_path / "a" / "a.py").read_bytes() == b"x = 'melih'\n")
    wait_until(lambda: (folder / "a.py").read_bytes() == b"x = 'melih'\n")


def test_ipv6_addresses_in_invites():
    assert codes.parse_address("[2a00:1d34::17b6]:47801") == ("2a00:1d34::17b6", 47801)
    assert codes.parse_address("[2a00:1d34::17b6]") == ("2a00:1d34::17b6", codes.DEFAULT_PORT)
    assert codes.parse_address("2a00:1d34::17b6") == ("2a00:1d34::17b6", codes.DEFAULT_PORT)
    assert codes.format_address("2a00::1", 47800) == "[2a00::1]:47800"
    assert codes.format_address("10.0.0.1", 47800) == "10.0.0.1:47800"
    assert codes.parse_invite("K7QM-2XPA@192.168.1.5:47800,[2a00::1]:47800") == (
        "K7QM2XPA", [("192.168.1.5", 47800), ("2a00::1", 47800)])
    with pytest.raises(codes.InvalidCode):
        codes.parse_address("[2a00::1]:abc")


def test_only_public_ipv6_addresses_are_used(monkeypatch):
    from dedev import discovery
    monkeypatch.setattr(discovery.socket, "getaddrinfo", lambda *a, **k: [
        (0, 0, 0, "", (ip, 0, 0, 0)) for ip in ("fe80::1%3", "fd12::5", "::1", "2001:db8::1",
                                              "2a00:1d34:4657:b00::17b6")])
    found = discovery.global_ipv6_addresses(limit=5)
    assert "2a00:1d34:4657:b00::17b6" in found
    assert not {"fe80::1", "fd12::5", "::1", "2001:db8::1"} & set(found)  # 2001:db8 is documentation


def test_wrong_codes_from_ipv6_are_counted_per_64_prefix():
    from dedev.engine import Engine
    assert Engine._source("2a00:1d34:4657:b00:1:2:3:4") == Engine._source("2a00:1d34:4657:b00:9::1")
    assert Engine._source("2a00:1d34:4657:b00::1") != Engine._source("2a00:1d34:4657:b01::1")
    assert Engine._source("::ffff:192.168.1.5") == "192.168.1.5"
    assert Engine._source("10.0.0.1") == "10.0.0.1"


def test_radmin_and_hamachi_get_their_own_broadcast(monkeypatch):
    from dedev import discovery
    monkeypatch.setattr(discovery, "local_ipv4_addresses",
                        lambda: ["192.168.1.5", "26.12.34.56", "25.1.2.3", "100.90.1.2"])
    targets = discovery._broadcast_targets()
    assert {"192.168.1.255", "26.255.255.255", "25.255.255.255"} <= set(targets)


def test_ipv6_firewall_pinhole(servers, monkeypatch):
    monkeypatch.setattr(nat, "is_public", lambda ip: ip == PUBLIC_IP)
    router = servers(FakeRouter(external_ip="100.64.0.9", firewall=True))
    stun = servers(UdpServer(stun_reply(PUBLIC_IP, 1)))
    mapper = nat.PortMapper(47800, ipv6=["2a00:1d34::17b6"], stun_servers=(f"127.0.0.1:{stun.port}",),
                            ssdp=("127.0.0.1", router.ssdp.port), timeout=1)
    status = run(mapper.open())
    assert status["state"] == "cgnat"  # IPv4 is stuck behind CGNAT...
    assert status["ipv6_state"] == "open"  # ...but IPv6 gets through
    (uid, pinhole), = router.pinholes.items()
    assert pinhole["InternalClient"] == "2a00:1d34::17b6" and pinhole["InternalPort"] == "47800"
    assert pinhole["Protocol"] == "6" and pinhole["RemoteHost"] == "::"
    assert router.mappings == {}
    run(mapper.close())
    assert router.pinholes == {}


def test_without_firewall_control_ipv6_is_unknown(servers, monkeypatch):
    monkeypatch.setattr(nat, "is_public", lambda ip: ip == ROUTER_IP)
    router = servers(FakeRouter())
    mapper = nat.PortMapper(47800, ipv6=["2a00::1"], stun_servers=(),
                            ssdp=("127.0.0.1", router.ssdp.port), timeout=1)
    status = run(mapper.open())
    assert status["state"] == "open" and status["ipv6_state"] == "unknown"
    run(mapper.close())


def ipv6_loopback_works():
    try:
        with socket.socket(socket.AF_INET6, socket.SOCK_STREAM) as s:
            s.bind(("::1", 0))
        return True
    except OSError:
        return False


@pytest.mark.skipif(not ipv6_loopback_works(), reason="no IPv6 here")
def test_friend_joins_over_ipv6_only(tmp_path, peers, servers, monkeypatch):
    """Behind CGNAT, IPv6 is the way in: the sharer listens there too and puts it in the invite."""
    from dedev import discovery
    monkeypatch.setattr(nat, "is_public", lambda ip: ip == PUBLIC_IP)
    monkeypatch.setattr(discovery, "global_ipv6_addresses", lambda limit=2: ["::1"])
    router = servers(FakeRouter(external_ip="100.64.0.9", firewall=True))
    options = {"stun_servers": (), "ssdp": ("127.0.0.1", router.ssdp.port), "timeout": 1}
    eray, melih = peers("eray", internet=True, nat_options=options), peers("melih")
    folder = tmp_path / "proje"
    folder.mkdir()
    (folder / "a.py").write_bytes(b"x = 1\n")
    shared = eray.share(folder)
    wait_until(lambda: eray.engine.network.get("ipv6_state") == "open", message="IPv6 açılmadı")
    port = eray.engine.port
    code = eray.engine.clients[shared["id"]].code
    assert f"[::1]:{port}" in eray.engine.invite(code)
    assert any("İnternetten katılım açık (IPv6)" in t for t in eray.logs())

    info = melih.call(melih.engine.join(f"{codes.pretty(code)}@[::1]:{port}"))  # IPv6 only
    melih.call(melih.engine.start_join(info["id"], str(tmp_path / "kopya")))
    (tmp_path / "kopya" / "a.py").write_bytes(b"x = 'melih'\n")
    wait_until(lambda: (folder / "a.py").read_bytes() == b"x = 'melih'\n")

    eray.call(eray.engine.set_internet(False))  # off: IPv6 listener and pinhole are gone
    assert router.pinholes == {} and eray.engine.ipv6 == []
    with pytest.raises(OSError):
        socket.create_connection(("::1", port), timeout=1).close()
