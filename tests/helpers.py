"""Shared helpers for the end-to-end tests: real engines talking over localhost."""
import socket
import time

from dedev.config import Config
from dedev.engine import Engine


def wait_until(condition, timeout=8.0, message="koşul gerçekleşmedi"):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return
        time.sleep(0.02)
    raise AssertionError(message)


def _retry(action):
    # Windows: the file may be replaced by the engine at this very moment.
    for attempt in range(20):
        try:
            return action()
        except PermissionError:
            if attempt == 19:
                raise
            time.sleep(0.02)


def read(path):
    def attempt():
        try:
            with open(path, "rb") as f:
                return f.read()
        except FileNotFoundError:
            return None
    return _retry(attempt)


def write(path, data):
    # Mimic an editor: write the whole file in place.
    def attempt():
        with open(path, "wb") as f:
            f.write(data)
    _retry(attempt)


def free_udp_port():
    # Let the OS choose: avoids ranges Windows reserves (e.g. for Hyper-V).
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.bind(("", 0))
        return s.getsockname()[1]


class Peer:
    def __init__(self, name, policy="direct", editor_state=None, side_mode="visible",
                 bridge_dir=None, internet=False, nat_options=None):
        self.config = Config(name=name, policy=policy, side_mode=side_mode, internet=internet)
        self.events = []
        self.engine = Engine(
            self.config, lambda kind, data: self.events.append((kind, data)),
            editor_state=editor_state or (lambda path: None), poll_interval=0.03,
            tcp_port=0, discovery_port=free_udp_port(),
            bridge_dir=str(bridge_dir) if bridge_dir else None, bridge_port=0,
            nat_options=nat_options)
        self.engine.start()

    def call(self, coro, timeout=15):
        return self.engine.submit(coro).result(timeout)

    def share(self, path):
        return self.call(self.engine.share(str(path)))

    def join(self, host_info, path, backup=True, via_address=True):
        invite = host_info["code"]
        if via_address:
            invite += f"@127.0.0.1:{host_info['_port']}"
        info = self.call(self.engine.join(invite))
        return self.call(self.engine.start_join(info["id"], str(path), backup))

    def client(self, info):
        return self.engine.clients[info["id"]]

    def notifications(self):
        return [d["title"] + ": " + d["text"] for k, d in self.events if k == "notify"]

    def logs(self):
        return [d["text"] for k, d in self.events if k == "log"]

    def asked(self):
        return [d for k, d in self.events if k == "ask"]


def host_info(peer, path):
    info = peer.share(path)
    info["_port"] = peer.engine.port
    return info
