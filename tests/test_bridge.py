"""The local bridge used by the VS Code extension."""
import itertools
import json
import os
import socket
import threading

import pytest

from dedev import editors
from helpers import host_info, read, wait_until, write


class EditorWindow:
    """What the VS Code extension does, over a plain socket."""

    def __init__(self, bridge_dir, folders, token=None, app="Visual Studio Code"):
        with open(os.path.join(str(bridge_dir), "bridge.json"), encoding="utf-8") as f:
            info = json.load(f)
        self.sock = socket.create_connection(("127.0.0.1", info["port"]), timeout=5)
        self.stream = self.sock.makefile("rwb")
        self.messages = []
        self.closed = False
        self._ids = itertools.count(1)
        self.send({"t": "hello", "token": token or info["token"], "app": app,
                   "folders": [str(f) for f in folders]})
        threading.Thread(target=self._read, daemon=True).start()

    def send(self, msg):
        self.stream.write(json.dumps(msg).encode("utf-8") + b"\n")
        self.stream.flush()

    def _read(self):
        try:
            for line in self.stream:
                self.messages.append(json.loads(line))
        except OSError:
            pass
        self.closed = True

    def request(self, op, **fields):
        rid = next(self._ids)
        self.send(dict(fields, t="req", id=rid, op=op))
        found = []
        wait_until(lambda: found.extend(m for m in self.messages if m.get("t") == "res"
                                        and m.get("id") == rid) or found, timeout=15)
        return found[0]

    def events(self, kind):
        return [m for m in self.messages if m.get("t") == "event" and m.get("kind") == kind]

    def last_state(self):
        states = [m for m in self.messages if m.get("t") == "state"]
        return states[-1] if states else None

    def close(self):
        self.sock.close()


@pytest.fixture
def window():
    opened = []

    def make(*args, **kwargs):
        w = EditorWindow(*args, **kwargs)
        opened.append(w)
        return w

    yield make
    for w in opened:
        w.close()


def project(root):
    (root / "pkg").mkdir(parents=True)
    (root / "main.py").write_bytes(b"a = 1\n\nb = 2\n\nc = 3\n")
    (root / "pkg" / "util.py").write_bytes(b"x = 1\n")
    return root


def test_bridge_file_and_handshake(tmp_path, peers, window):
    eray = peers("eray", bridge_dir=tmp_path / "ayar")
    data = json.loads((tmp_path / "ayar" / "bridge.json").read_text(encoding="utf-8"))
    assert data["port"] == eray.engine.bridge.port and len(data["token"]) > 20

    wrong = window(tmp_path / "ayar", [tmp_path], token="yanlis")
    wait_until(lambda: wrong.closed, message="hatalı belirteç kabul edildi")
    assert wrong.messages == []

    # A web page could only send HTTP: dropped at the first line.
    sock = socket.create_connection(("127.0.0.1", data["port"]), timeout=5)
    sock.sendall(b'POST / HTTP/1.1\r\nHost: x\r\n\r\n{"t":"req","op":"share"}\n')
    assert sock.recv(100) == b""
    sock.close()

    ok = window(tmp_path / "ayar", [tmp_path])
    wait_until(lambda: ok.last_state() is not None)
    assert ok.messages[0] == {"t": "welcome", "version": ok.messages[0]["version"], "name": "eray"}
    assert ok.last_state()["sessions"] == []

    eray.engine.stop()
    assert not (tmp_path / "ayar" / "bridge.json").exists()


def test_share_and_join_through_the_bridge(tmp_path, peers, window):
    melih = peers("melih", bridge_dir=tmp_path / "m-ayar")
    peers("eray", bridge_dir=tmp_path / "e-ayar")
    host_root = project(tmp_path / "m" / "proje")
    melih_window = window(tmp_path / "m-ayar", [host_root])
    res = melih_window.request("share", path=str(host_root))
    assert res["ok"] and res["data"]["kind"] == "folder"
    wait_until(lambda: melih_window.last_state()["sessions"], message="durum gelmedi")

    my_root = tmp_path / "e" / "proje"
    eray_window = window(tmp_path / "e-ayar", [my_root.parent])
    invite = f"{res['data']['code']}@127.0.0.1:{melih.engine.port}"
    joined = eray_window.request("join", invite=invite)
    assert joined["ok"] and joined["data"]["file"] == "proje"
    started = eray_window.request("start_join", id=joined["data"]["id"], path=str(my_root))
    assert started["ok"] and read(my_root / "main.py") == b"a = 1\n\nb = 2\n\nc = 3\n"

    bad = eray_window.request("join", invite="kısa")
    assert not bad["ok"] and "Geçersiz kod" in bad["error"]


def test_exact_dirty_state_presence_and_remote_events(tmp_path, peers, window):
    melih = peers("melih")
    # The title heuristic would always say "unsaved": the bridge must win where it knows better.
    eray = peers("eray", policy="auto", side_mode="shadow", bridge_dir=tmp_path / "ayar",
                 editor_state=lambda path: editors.DIRTY)
    host_root = project(tmp_path / "m")
    my_root = tmp_path / "e"
    eray.join(host_info(melih, host_root), my_root)
    w = window(tmp_path / "ayar", [my_root])
    main = str(my_root / "main.py")
    w.send({"t": "editors", "files": [{"path": main, "dirty": False, "active": True, "lines": [[2, 2]]}]})
    wait_until(lambda: eray.engine.file_state(main) == editors.CLEAN)

    # Open but saved: updated in place, the window gets the changed lines to highlight.
    write(host_root / "main.py", b"a = 1\n\nb = 'melih'\n\nc = 3\n")
    wait_until(lambda: read(my_root / "main.py") == b"a = 1\n\nb = 'melih'\n\nc = 3\n")
    wait_until(lambda: w.events("remote"), message="değişiklik olayı gelmedi")
    remote = w.events("remote")[-1]
    assert remote["path"] == main and remote["author"] == "melih" and remote["ranges"] == [[2, 2]]
    assert w.events("activity")[-1]["author"] == "melih"

    # Presence reaches the other side as session paths.
    host_client = next(iter(melih.engine.clients.values()))
    wait_until(lambda: host_client.info()["presence"].get("eray"), message="varlık bilgisi gelmedi")
    assert host_client.info()["presence"]["eray"][0]["p"] == "main.py"

    # Unsaved changes in the editor: the incoming version waits in a shadow side file.
    w.send({"t": "editors", "files": [{"path": main, "dirty": True, "active": True, "lines": []}]})
    wait_until(lambda: eray.engine.file_state(main) == editors.DIRTY)
    write(host_root / "main.py", b"a = 'melih'\n\nb = 'melih'\n\nc = 3\n")
    wait_until(lambda: (my_root / ".dedev" / "gelen" / "main_melih.py").exists())
    wait_until(lambda: (w.last_state()["sessions"][0]["files"].get("main.py") or {}).get("pending"))
    assert w.events("notify")[-1]["title"] == "melih kaydetti"

    # "Merge now without saving": the editor's unsaved text is merged.
    res = w.request("merge_buffer", path=main, text="a = 1\n\nb = 'melih'\n\nc = 'eray'\n")
    assert res["ok"] and res["data"]["text"] == "a = 'melih'\n\nb = 'melih'\n\nc = 'eray'\n"

    # The extension tells about the save at once.
    write(my_root / "main.py", b"a = 'melih'\n\nb = 'melih'\n\nc = 'eray'\n")
    w.send({"t": "saved", "path": main})
    wait_until(lambda: read(host_root / "main.py") == b"a = 'melih'\n\nb = 'melih'\n\nc = 'eray'\n")

    unknown = w.request("rollback", path=str(tmp_path / "baska.py"))
    assert not unknown["ok"]


def test_delete_question_goes_to_the_editor(tmp_path, peers, window):
    melih = peers("melih")
    eray = peers("eray", policy="auto", bridge_dir=tmp_path / "ayar")
    host_root = project(tmp_path / "m")
    my_root = tmp_path / "e"
    eray.join(host_info(melih, host_root), my_root)
    w = window(tmp_path / "ayar", [my_root])
    util = str(my_root / "pkg" / "util.py")
    w.send({"t": "editors", "files": [{"path": util, "dirty": True, "active": False, "lines": []}]})
    wait_until(lambda: eray.engine.file_state(util) == editors.DIRTY)
    os.remove(host_root / "pkg" / "util.py")
    wait_until(lambda: w.events("ask_delete"), message="silme sorusu gelmedi")
    assert w.events("ask_delete")[0]["author"] == "melih" and eray.asked() == []
    res = w.request("resolve_delete", path=util, keep=True)
    assert res["ok"]
    wait_until(lambda: read(host_root / "pkg" / "util.py") == b"x = 1\n", message="kopya geri gelmedi")
