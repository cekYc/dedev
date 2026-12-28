"""End-to-end tests of folder sessions: engines talking over real sockets on localhost."""
import os
import time

from dedev import editors, history, protocol
from helpers import host_info, read, wait_until, write

PROJECT = {
    "main.py": b"import util\n\nprint(util.x)\n\nprint('son')\n",
    "pkg/util.py": b"x = 1\n\ny = 2\n\nz = 3\n",
    "pkg/deep/data.txt": b"veri\n",
    "logo.png": b"\x89PNG\x00\x01\x02",
    ".gitignore": b"*.log\nbuild/\n",
    "debug.log": b"log",
    "build/out.o": b"obj",
    "node_modules/x/index.js": b"x",
    "empty/": None,
}
SHARED = {k: v for k, v in PROJECT.items()
          if v is not None and k in ("main.py", "pkg/util.py", "pkg/deep/data.txt", "logo.png",
                                     ".gitignore")}


def make(root, files):
    for rel, data in files.items():
        path = os.path.join(str(root), *rel.rstrip("/").split("/"))
        if data is None:
            os.makedirs(path, exist_ok=True)
            continue
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(data)


def tree(root, dirs=False):
    """{rel: content} of the files under root (or the set of folders), without .dedev."""
    found = {}
    for dirpath, dirnames, filenames in os.walk(str(root)):
        dirnames[:] = [d for d in dirnames if d != ".dedev"]
        names = dirnames if dirs else filenames
        for name in names:
            rel = os.path.relpath(os.path.join(dirpath, name), str(root)).replace(os.sep, "/")
            found[rel] = None if dirs else read(os.path.join(dirpath, name))
    return set(found) if dirs else found


def p(root, rel):
    return os.path.join(str(root), *rel.split("/"))


def start(peers, tmp_path, *, host_kwargs=None, **guest_kwargs):
    melih = peers("melih", **(host_kwargs or {}))
    eray = peers("eray", **guest_kwargs)
    host_root = tmp_path / "melih" / "proje"
    make(host_root, PROJECT)
    my_root = tmp_path / "eray" / "proje"
    info = host_info(melih, host_root)
    joined = eray.join(info, my_root)
    return melih, eray, host_root, my_root, joined


def test_initial_snapshot_copies_the_folder_without_ignored_files(tmp_path, peers):
    melih, eray, host_root, my_root, joined = start(peers, tmp_path)
    assert joined["kind"] == "folder" and joined["file"] == "proje" and joined["count"] == 5
    assert tree(my_root) == SHARED
    assert tree(my_root, dirs=True) == {"pkg", "pkg/deep", "empty"}
    assert eray.client(joined).info()["level"] == "ok"


def test_changes_new_files_and_folders_propagate(tmp_path, peers):
    melih, eray, host_root, my_root, _ = start(peers, tmp_path)
    write(p(my_root, "pkg/util.py"), b"x = 10\n\ny = 2\n\nz = 3\n")
    wait_until(lambda: read(p(host_root, "pkg/util.py")) == b"x = 10\n\ny = 2\n\nz = 3\n",
               message="değişiklik gitmedi")

    make(host_root, {"yeni/modul.py": b"def f():\n    pass\n", "bos/": None})
    wait_until(lambda: read(p(my_root, "yeni/modul.py")) == b"def f():\n    pass\n",
               message="yeni dosya gelmedi")
    wait_until(lambda: os.path.isdir(p(my_root, "bos")), message="boş klasör gelmedi")

    write(p(my_root, "logo.png"), b"\x89PNG\x00yeni")
    wait_until(lambda: read(p(host_root, "logo.png")) == b"\x89PNG\x00yeni", message="ikili dosya gitmedi")
    ignored = ("debug.log", "build/out.o", "node_modules/x/index.js")
    wait_until(lambda: tree(my_root) == {k: v for k, v in tree(host_root).items() if k not in ignored},
               message="klasörler eşleşmedi")


def test_delete_and_rename_propagate(tmp_path, peers):
    melih, eray, host_root, my_root, _ = start(peers, tmp_path)
    os.remove(p(host_root, "pkg/deep/data.txt"))
    wait_until(lambda: not os.path.exists(p(my_root, "pkg/deep/data.txt")), message="silme gitmedi")

    os.rename(p(my_root, "main.py"), p(my_root, "app.py"))
    wait_until(lambda: read(p(host_root, "app.py")) == PROJECT["main.py"]
               and not os.path.exists(p(host_root, "main.py")), message="yeniden adlandırma gitmedi")
    wait_until(lambda: any("yeniden adlandırdı" in t for t in melih.logs()))

    import shutil
    shutil.rmtree(p(my_root, "pkg"))
    wait_until(lambda: not os.path.exists(p(host_root, "pkg")), message="klasör silinmedi")
    assert tree(host_root, dirs=True) == {"empty", "build", "node_modules", "node_modules/x"}


def test_ignored_files_stay_local_and_are_never_deleted(tmp_path, peers):
    melih, eray, host_root, my_root, joined = start(peers, tmp_path)
    make(my_root, {"yerel.log": b"x", "build/a.o": b"x", "node_modules/m/i.js": b"x"})
    write(p(my_root, ".gitignore"), PROJECT[".gitignore"] + b"pkg/deep/\n")
    wait_until(lambda: read(p(host_root, ".gitignore")) == PROJECT[".gitignore"] + b"pkg/deep/\n")
    time.sleep(0.5)  # several scans
    assert not os.path.exists(p(host_root, "yerel.log"))
    assert not os.path.exists(p(host_root, "build/a.o"))
    # Ignored now, but it must not be deleted for anybody.
    assert read(p(host_root, "pkg/deep/data.txt")) == b"veri\n"
    assert read(p(my_root, "pkg/deep/data.txt")) == b"veri\n"


def test_shadow_side_file_merge_and_undo(tmp_path, peers):
    melih, eray, host_root, my_root, joined = start(
        peers, tmp_path, policy="auto", side_mode="shadow",
        editor_state=lambda path: editors.DIRTY if path.endswith("util.py") else None)
    theirs = b"x = 'melih'\n\ny = 2\n\nz = 3\n"
    write(p(host_root, "pkg/util.py"), theirs)
    shadow = p(my_root, ".dedev/gelen/pkg/util_melih.py")
    wait_until(lambda: read(shadow) == theirs, message="gölge yan dosya oluşmadı")
    assert not os.path.exists(p(my_root, "pkg/util_melih.py"))  # nothing next to the code
    assert read(p(my_root, "pkg/util.py")) == PROJECT["pkg/util.py"]
    info = eray.client(joined).info()
    assert info["level"] == "pending"
    assert info["files"]["pkg/util.py"]["pending"][0]["path"] == shadow

    mine = b"x = 1\n\ny = 2\n\nz = 'eray'\n"
    write(p(my_root, "pkg/util.py"), mine)
    merged = b"x = 'melih'\n\ny = 2\n\nz = 'eray'\n"
    wait_until(lambda: read(p(host_root, "pkg/util.py")) == merged, message="birleşmiş sürüm gitmedi")
    wait_until(lambda: not os.path.exists(shadow))
    backups = history.entries(str(my_root), "pkg/util.py")
    assert backups and read(backups[-1]) == mine
    assert eray.client(joined).info()["files"]["pkg/util.py"]["merged"]["who"] == "melih"

    eray.call(eray.engine.action(joined["id"], "pkg/util.py", "rollback"))
    assert read(p(my_root, "pkg/util.py")) == mine
    wait_until(lambda: read(p(host_root, "pkg/util.py")) == mine, message="geri alma gitmedi")


def test_visible_side_files_are_not_shared(tmp_path, peers):
    melih, eray, host_root, my_root, joined = start(peers, tmp_path, policy="side")
    write(p(host_root, "main.py"), PROJECT["main.py"] + b"# melih\n")
    side = p(my_root, "main_melih.py")
    wait_until(lambda: os.path.exists(side), message="yan dosya oluşmadı")
    time.sleep(0.5)
    assert not os.path.exists(p(host_root, "main_melih.py"))


def test_safe_delete_asks_while_the_file_has_unsaved_changes(tmp_path, peers):
    melih, eray, host_root, my_root, joined = start(
        peers, tmp_path, policy="auto",
        editor_state=lambda path: editors.DIRTY if os.path.basename(path) in ("main.py", "util.py")
        else None)
    os.remove(p(host_root, "main.py"))
    wait_until(lambda: eray.asked(), message="soru sorulmadı")
    question = eray.asked()[0]
    assert question["rel"] == "main.py" and question["author"] == "melih"
    assert read(p(my_root, "main.py")) == PROJECT["main.py"]
    assert eray.client(joined).info()["level"] == "pending"

    eray.call(eray.engine.resolve_delete(joined["id"], "main.py", True))
    wait_until(lambda: read(p(host_root, "main.py")) == PROJECT["main.py"], message="kopya geri gelmedi")

    os.remove(p(host_root, "pkg/util.py"))
    wait_until(lambda: len(eray.asked()) == 2)
    eray.call(eray.engine.resolve_delete(joined["id"], "pkg/util.py", False))
    assert not os.path.exists(p(my_root, "pkg/util.py"))
    assert eray.client(joined).info()["level"] == "ok"


def test_conflict_writes_merge_editor_inputs(tmp_path, peers):
    melih, eray, host_root, my_root, joined = start(peers, tmp_path, policy="side")
    write(p(host_root, "main.py"), PROJECT["main.py"].replace(b"util.x", b"util.melih"))
    wait_until(lambda: os.path.exists(p(my_root, "main_melih.py")))
    write(p(my_root, "main.py"), PROJECT["main.py"].replace(b"util.x", b"util.eray"))
    wait_until(lambda: b"<<<<<<<" in (read(p(my_root, "main.py")) or b""), message="çakışma yok")
    wait_until(lambda: any(k == "conflict" for k, _ in eray.events), message="çakışma olayı yok")
    conflict = [d for k, d in eray.events if k == "conflict"]
    assert conflict[0]["path"] == p(my_root, "main.py")
    inputs = conflict[0]["merge"]
    assert read(inputs["base"]) == PROJECT["main.py"]
    assert b"util.eray" in read(inputs["ours"]) and b"util.melih" in read(inputs["theirs"])
    assert inputs["theirs_label"] == "melih"

    write(p(my_root, "main.py"), PROJECT["main.py"].replace(b"util.x", b"util.ikimiz"))
    wait_until(lambda: b"util.ikimiz" in (read(p(host_root, "main.py")) or b""))
    assert not os.path.exists(inputs["base"])


def test_join_into_an_existing_folder(tmp_path, peers):
    melih, eray = peers("melih"), peers("eray")
    host_root = tmp_path / "m"
    make(host_root, PROJECT)
    my_root = tmp_path / "e"
    make(my_root, {"main.py": b"benim eski halim\n", "notlar.txt": b"sadece bende\n"})
    eray.join(host_info(melih, host_root), my_root)
    assert read(p(my_root, "main.py")) == PROJECT["main.py"]
    backups = history.entries(str(my_root), "main.py")
    assert len(backups) == 1 and read(backups[0]) == b"benim eski halim\n"
    wait_until(lambda: read(p(host_root, "notlar.txt")) == b"sadece bende\n",
               message="yerel dosya paylaşılmadı")


def test_ignore_incoming_version(tmp_path, peers):
    melih, eray, host_root, my_root, joined = start(peers, tmp_path, policy="side")
    write(p(host_root, "pkg/util.py"), b"x = 'melih'\n\ny = 2\n\nz = 3\n")
    wait_until(lambda: os.path.exists(p(my_root, "pkg/util_melih.py")))
    eray.call(eray.engine.action(joined["id"], "pkg/util.py", "ignore_incoming"))
    wait_until(lambda: read(p(host_root, "pkg/util.py")) == PROJECT["pkg/util.py"],
               message="eray'ın sürümü geçerli olmadı")
    assert not os.path.exists(p(my_root, "pkg/util_melih.py"))
    kept = history.latest(str(my_root), "pkg/util.py", history.IGNORED)
    assert read(kept) == b"x = 'melih'\n\ny = 2\n\nz = 3\n"


def test_merge_into_unsaved_editor_text(tmp_path, peers):
    melih, eray, host_root, my_root, joined = start(peers, tmp_path, policy="side")
    write(p(host_root, "pkg/util.py"), b"x = 'melih'\n\ny = 2\n\nz = 3\n")
    wait_until(lambda: os.path.exists(p(my_root, "pkg/util_melih.py")))
    result = eray.call(eray.engine.action(joined["id"], "pkg/util.py", "merge_buffer",
                                          "x = 1\n\ny = 2\n\nz = 'eray'\n"))
    assert result == {"text": "x = 'melih'\n\ny = 2\n\nz = 'eray'\n", "conflicts": 0, "changed": True}
    assert read(p(my_root, "pkg/util.py")) == PROJECT["pkg/util.py"]  # the editor saves it
    write(p(my_root, "pkg/util.py"), b"x = 'melih'\n\ny = 2\n\nz = 'eray'\n# kaydedildi\n")
    wait_until(lambda: read(p(host_root, "pkg/util.py")) ==
               b"x = 'melih'\n\ny = 2\n\nz = 'eray'\n# kaydedildi\n")


def test_host_refuses_hostile_paths(tmp_path, peers):
    melih, eray, host_root, my_root, joined = start(peers, tmp_path)
    client = eray.client(joined)
    for bad in ("../kacak.py", "/etc/passwd", ".git/hooks/pre-commit", "a\\..\\b.py"):
        eray.call(client.send({"t": "save", "p": bad, "parent": 0, "content": protocol.pack(b"x")}))
    time.sleep(0.3)
    assert not os.path.exists(tmp_path / "melih" / "kacak.py")
    host = next(iter(melih.engine.hosted.values()))
    assert all(workspace_ok(rel) for rel in host.entries)


GIT_HOOKS = (".git/hooks/pre-commit", "GIT~1/hooks/pre-commit", "git~1/hooks/post-checkout")


def test_guest_cannot_write_into_the_hosts_git_folder(tmp_path, peers):
    melih, eray, host_root, my_root, joined = start(peers, tmp_path)
    make(host_root, {".git/hooks": None})
    client = eray.client(joined)

    async def ignore_update(msg):  # a hostile guest does not report the file as deleted
        pass
    client._on_update = ignore_update
    for rel in GIT_HOOKS + ("son.txt",):
        eray.call(client.send({"t": "save", "p": rel, "parent": 0, "content": protocol.pack(b"x")}))
    wait_until(lambda: read(p(host_root, "son.txt")) == b"x")  # sent last: the others were handled
    assert os.listdir(p(host_root, ".git/hooks")) == []
    assert not os.path.exists(p(host_root, "GIT~1/hooks/pre-commit"))
    host = next(iter(melih.engine.hosted.values()))
    assert not set(GIT_HOOKS) & set(host.entries)


def test_host_cannot_write_into_a_guests_git_folder(tmp_path, peers):
    melih, eray, host_root, my_root, joined = start(peers, tmp_path)
    make(my_root, {".git/hooks": None})
    host = next(iter(melih.engine.hosted.values()))
    guest = next(peer for cid, peer in host.peers.items() if cid != host.owner_cid)
    for rel in GIT_HOOKS + ("son.txt",):
        melih.engine.loop.call_soon_threadsafe(guest.send, {
            "t": "update", "p": rel, "ver": 1, "parent": 0, "author": "melih",
            "content": protocol.pack(b"x"), "yours": False})
    wait_until(lambda: read(p(my_root, "son.txt")) == b"x")
    assert os.listdir(p(my_root, ".git/hooks")) == []
    assert not os.path.exists(p(my_root, "GIT~1/hooks/pre-commit"))


def workspace_ok(rel):
    from dedev.workspace import valid_rel
    return valid_rel(rel)


def test_presence_is_relayed(tmp_path, peers):
    melih, eray, host_root, my_root, joined = start(peers, tmp_path)
    client = eray.client(joined)
    eray.engine.loop.call_soon_threadsafe(
        client.set_presence, [{"p": "pkg/util.py", "dirty": True, "active": True, "lines": [[2, 4]]}])
    host_client = next(c for c in melih.engine.clients.values())
    wait_until(lambda: host_client.info()["presence"].get("eray"), message="varlık bilgisi gelmedi")
    seen = host_client.info()["presence"]["eray"][0]
    assert seen["path"] == p(host_root, "pkg/util.py") and seen["dirty"] and seen["lines"] == [[2, 4]]
    eray.call(eray.engine.leave(joined["id"]))
    wait_until(lambda: not host_client.info()["presence"].get("eray"))


def test_reconnect_keeps_folder_in_sync(tmp_path, peers):
    melih, eray, host_root, my_root, joined = start(peers, tmp_path)
    client = eray.client(joined)
    eray.engine.loop.call_soon_threadsafe(client._channel.close)
    wait_until(lambda: client.state == "online" and client._channel is not None, timeout=10)
    make(host_root, {"sonra.txt": b"yeniden baglaninca\n"})
    wait_until(lambda: read(p(my_root, "sonra.txt")) == b"yeniden baglaninca\n")
    write(p(my_root, "main.py"), b"print('eray')\n")
    wait_until(lambda: read(p(host_root, "main.py")) == b"print('eray')\n")
