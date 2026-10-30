"""Two real Dedev engines for the VS Code integration test (see run.js).

melih shares a folder; eray has joined it, and the VS Code under test talks
to eray's engine over its bridge. Paths go to <work>/ready.json, the state of
both sides to <work>/host_state.json; the test sends commands by dropping JSON
files into <work>/commands/. Stops when <work>/stop appears.
"""
import json
import os
import socket
import sys
import time

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..")))

from dedev.config import Config  # noqa: E402
from dedev.engine import Engine  # noqa: E402

MAIN = "a = 1\n\nb = 2\n\nc = 3\n"


def free_udp_port():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.bind(("", 0))
        return s.getsockname()[1]


def dump(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(tmp, path)


def main(work):
    def printer(name):
        def on_event(kind, data):
            if kind in ("log", "notify"):
                print(f"[{name}] {data.get('title', '')} {data['text']}", flush=True)
        return on_event

    # Both people are on this machine: window titles of the tested VS Code must not count for melih.
    melih = Engine(Config(name="melih"), printer("melih"), editor_state=lambda path: None,
                   poll_interval=0.1, tcp_port=0, discovery_port=free_udp_port())
    eray = Engine(Config(name="eray", policy="auto", side_mode="shadow"), printer("eray"),
                  editor_state=lambda path: None,  # only what VS Code reports counts here
                  poll_interval=0.1, tcp_port=0, discovery_port=free_udp_port(),
                  bridge_dir=os.path.join(work, "appdata", "Dedev", "itest"), bridge_port=0)
    melih.start()
    eray.start()
    host_root = os.path.join(work, "melih", "proje")
    os.makedirs(os.path.join(host_root, "pkg"))
    with open(os.path.join(host_root, "main.py"), "w", newline="\n") as f:
        f.write(MAIN)
    with open(os.path.join(host_root, "pkg", "util.py"), "w", newline="\n") as f:
        f.write("x = 1\n")
    guest_root = os.path.join(work, "eray", "proje")
    shared = melih.submit(melih.share(host_root)).result(30)
    joined = eray.submit(eray.join(f"{shared['code']}@127.0.0.1:{melih.port}")).result(30)
    eray.submit(eray.start_join(joined["id"], guest_root)).result(60)
    host_client = melih.clients[shared["id"]]
    commands = os.path.join(work, "commands")
    os.makedirs(commands)
    dump(os.path.join(work, "ready.json"), {"host_root": host_root, "guest_root": guest_root,
                                            "code": shared["code"], "main": MAIN})
    print("[harness] hazır", flush=True)
    deadline = time.monotonic() + 600
    try:
        while time.monotonic() < deadline and not os.path.exists(os.path.join(work, "stop")):
            states = {rel: eray.file_state(os.path.join(guest_root, *rel.split("/")))
                      for rel in ("main.py", "pkg/util.py")}
            dump(os.path.join(work, "host_state.json"),
                 {"presence": host_client.info()["presence"], "guest_states": states})
            for name in sorted(os.listdir(commands)):
                path = os.path.join(commands, name)
                with open(path, encoding="utf-8") as f:
                    command = json.load(f)
                os.remove(path)
                if command["op"] == "presence":
                    melih.loop.call_soon_threadsafe(host_client.set_presence, command["files"])
            time.sleep(0.1)
    finally:
        eray.stop()
        melih.stop()
        print("[harness] durdu", flush=True)


if __name__ == "__main__":
    main(sys.argv[1])
