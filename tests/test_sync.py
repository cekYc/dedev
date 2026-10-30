"""End-to-end tests (single file sessions): engines talking over real sockets on localhost."""
import asyncio
import os
import time

import pytest

from dedev import codes, editors, protocol
from dedev.sync import JoinError
from helpers import host_info, read, wait_until, write

CODE =b"def a():\n    return 1\n\ndef b():\n    return 2\n\ndef c():\n    return 3\n"


def test_share_join_and_live_updates(tmp_path, peers):
    eray, melih = peers("eray"), peers("melih")
    a = tmp_path / "eray" / "a.py"
    b = tmp_path / "melih" / "a.py"
    a.parent.mkdir()
    b.parent.mkdir()
    a.write_bytes(CODE)

    info = host_info(eray, a)
    assert info["role"] == "host" and info["file"] == "a.py"
    joined = melih.join(info, b)
    assert joined["file"] == "a.py"
    assert read(b) == CODE
    wait_until(lambda: melih.client(joined).peers == ["eray", "melih"])

    v2 = CODE.replace(b"return 1", b"return 10")
    write(a, v2)
    wait_until(lambda: read(b) == v2, message="melih güncellemeyi almadı")

    v3 = v2.replace(b"return 3", b"return 30")
    write(b, v3)
    wait_until(lambda: read(a) == v3, message="eray güncellemeyi almadı")
    assert sorted(os.listdir(b.parent)) == ["a.py"]


def test_side_file_then_merge_on_save(tmp_path, peers):
    """The scenario from the request: melih saves while eray has unsaved work."""
    melih = peers("melih")
    eray = peers("eray", policy="auto", editor_state=lambda path: editors.DIRTY)
    host_path = tmp_path / "m" / "a.py"
    my_path = tmp_path / "e" / "a.py"
    host_path.parent.mkdir()
    my_path.parent.mkdir()
    host_path.write_bytes(CODE)
    joined = eray.join(host_info(melih, host_path), my_path)

    melih_version = CODE.replace(b"return 1", b"return 'melih'")
    write(host_path, melih_version)
    side = my_path.parent / "a_melih.py"
    wait_until(lambda: read(side) == melih_version, message="a_melih.py oluşmadı")
    assert read(my_path) == CODE  # eray's file is left alone
    assert eray.client(joined).info()["level"] == "pending"

    # eray keeps working on a.py and saves.
    eray_version = CODE.replace(b"return 3", b"return 'eray'")
    write(my_path, eray_version)
    merged = CODE.replace(b"return 1", b"return 'melih'").replace(b"return 3", b"return 'eray'")
    wait_until(lambda: read(my_path) == merged, message="eray tarafında birleştirilmedi")
    wait_until(lambda: read(host_path) == merged, message="melih birleşmiş sürümü almadı")
    wait_until(lambda: not side.exists(), message="a_melih.py silinmedi")
    assert any("birleştirildi" in n for n in eray.notifications())


def test_conflict_markers_and_resolution(tmp_path, peers):
    melih = peers("melih")
    eray = peers("eray", policy="side")
    host_path = tmp_path / "m" / "a.py"
    my_path = tmp_path / "e" / "a.py"
    host_path.parent.mkdir()
    my_path.parent.mkdir()
    host_path.write_bytes(CODE)
    joined = eray.join(host_info(melih, host_path), my_path)

    theirs = CODE.replace(b"return 2", b"return 'melih'")
    write(host_path, theirs)
    wait_until(lambda: (my_path.parent / "a_melih.py").exists())

    write(my_path, CODE.replace(b"return 2", b"return 'eray'"))
    wait_until(lambda: b"<<<<<<<" in (read(my_path) or b""), message="çakışma yazılmadı")
    content = read(my_path)
    assert b"return 'eray'" in content and b"return 'melih'" in content
    assert b"<<<<<<< eray (senin)" in content and b">>>>>>> melih" in content
    assert eray.client(joined).info()["level"] == "conflict"
    time.sleep(0.3)
    assert read(host_path) == theirs  # conflicts are never sent to others

    # Saving with markers still in place does not send anything either.
    write(my_path, content + b"# not yet\n")
    time.sleep(0.3)
    assert read(host_path) == theirs

    resolved = CODE.replace(b"return 2", b"return 'ikimiz'")
    write(my_path, resolved)
    wait_until(lambda: read(host_path) == resolved, message="çözüm gönderilmedi")
    assert eray.client(joined).info()["level"] == "ok"


def test_concurrent_saves_converge(tmp_path, peers):
    eray, melih = peers("eray"), peers("melih")
    a = tmp_path / "e" / "a.py"
    b = tmp_path / "m" / "a.py"
    a.parent.mkdir()
    b.parent.mkdir()
    a.write_bytes(CODE)
    melih.join(host_info(eray, a), b)

    write(a, CODE.replace(b"return 1", b"return 'eray'"))
    write(b, CODE.replace(b"return 3", b"return 'melih'"))
    expected = CODE.replace(b"return 1", b"return 'eray'").replace(b"return 3", b"return 'melih'")
    wait_until(lambda: read(a) == expected and read(b) == expected, message="dosyalar eşleşmedi")


def test_stale_editor_save_keeps_remote_changes(tmp_path, peers):
    """Editor could not reload (unsaved buffer) and overwrote the update."""
    eray, melih = peers("eray"), peers("melih")
    a = tmp_path / "e" / "a.py"
    b = tmp_path / "m" / "a.py"
    a.parent.mkdir()
    b.parent.mkdir()
    a.write_bytes(CODE)
    melih.join(host_info(eray, a), b)

    v2 = CODE.replace(b"return 1", b"return 'eray'")
    write(a, v2)
    wait_until(lambda: read(b) == v2)
    # melih's editor still holds the old text plus his own edit and saves it.
    write(b, CODE.replace(b"return 3", b"return 'melih'"))
    expected = v2.replace(b"return 3", b"return 'melih'")
    wait_until(lambda: read(a) == expected and read(b) == expected,
               message="eray'ın değişikliği kayboldu")


def test_three_peers_and_unique_names(tmp_path, peers):
    a, b, c = (tmp_path / n / "a.py" for n in "abc")
    for p in (a, b, c):
        p.parent.mkdir()
    a.write_bytes(CODE)
    host = peers("eray")
    info = host_info(host, a)
    one, two = peers("melih"), peers("melih")
    one.join(info, b)
    j2 = two.join(info, c)
    assert two.client(j2).name == "melih_2"

    v2 = CODE.replace(b"return 2", b"return 22")
    write(c, v2)
    wait_until(lambda: read(a) == v2 and read(b) == v2)


def test_host_leaving_ends_session(tmp_path, peers):
    eray, melih = peers("eray"), peers("melih")
    a = tmp_path / "e" / "a.py"
    b = tmp_path / "m" / "a.py"
    a.parent.mkdir()
    b.parent.mkdir()
    a.write_bytes(CODE)
    info = host_info(eray, a)
    joined = melih.join(info, b)
    eray.call(eray.engine.leave(info["id"]))
    wait_until(lambda: melih.client(joined).info()["level"] == "ended")
    assert any("sona erdi" in n for n in melih.notifications())


def test_join_existing_file_makes_backup(tmp_path, peers):
    eray, melih = peers("eray"), peers("melih")
    a = tmp_path / "e" / "a.py"
    b = tmp_path / "m" / "a.py"
    a.parent.mkdir()
    b.parent.mkdir()
    a.write_bytes(CODE)
    b.write_bytes(b"old local content\n")
    melih.join(host_info(eray, a), b)
    assert read(b) == CODE
    backups = [n for n in os.listdir(b.parent) if n.startswith("a.yedek-")]
    assert len(backups) == 1
    assert read(b.parent / backups[0]) == b"old local content\n"


def test_side_file_does_not_overwrite_user_file(tmp_path, peers):
    melih = peers("melih")
    eray = peers("eray", policy="side")
    host_path = tmp_path / "m" / "a.py"
    my_path = tmp_path / "e" / "a.py"
    host_path.parent.mkdir()
    my_path.parent.mkdir()
    host_path.write_bytes(CODE)
    (my_path.parent / "a_melih.py").write_bytes(b"mine\n")
    eray.join(host_info(melih, host_path), my_path)
    write(host_path, CODE + b"# x\n")
    wait_until(lambda: read(my_path.parent / "a_melih_2.py") == CODE + b"# x\n")
    assert read(my_path.parent / "a_melih.py") == b"mine\n"


def test_apply_pending_now(tmp_path, peers):
    melih = peers("melih")
    eray = peers("eray", policy="side")
    host_path = tmp_path / "m" / "a.py"
    my_path = tmp_path / "e" / "a.py"
    host_path.parent.mkdir()
    my_path.parent.mkdir()
    host_path.write_bytes(CODE)
    joined = eray.join(host_info(melih, host_path), my_path)
    v2 = CODE + b"# yeni\n"
    write(host_path, v2)
    wait_until(lambda: (my_path.parent / "a_melih.py").exists())
    eray.call(eray.engine.apply_pending(joined["id"]))
    wait_until(lambda: read(my_path) == v2 and not (my_path.parent / "a_melih.py").exists())


def test_join_by_discovery(tmp_path, peers):
    eray, melih = peers("eray"), peers("melih")
    melih.engine.discovery_port = eray.engine.discovery_port
    a = tmp_path / "e" / "a.py"
    b = tmp_path / "m" / "a.py"
    a.parent.mkdir()
    b.parent.mkdir()
    a.write_bytes(CODE)
    info = host_info(eray, a)
    joined = melih.join(info, b, via_address=False)
    assert read(b) == CODE
    assert melih.client(joined).state == "online"


def test_wrong_code_is_rejected(tmp_path, peers):
    eray, melih = peers("eray"), peers("melih")
    a = tmp_path / "a.py"
    a.write_bytes(CODE)
    info = host_info(eray, a)
    other = codes.pretty(codes.generate())
    with pytest.raises(JoinError):
        melih.call(melih.engine.join(f"{other}@127.0.0.1:{info['_port']}"))
    with pytest.raises(JoinError):
        melih.call(melih.engine.join("kısa"))
    assert melih.engine.clients == {}


def test_reconnect_after_connection_drop(tmp_path, peers):
    eray, melih = peers("eray"), peers("melih")
    a = tmp_path / "e" / "a.py"
    b = tmp_path / "m" / "a.py"
    a.parent.mkdir()
    b.parent.mkdir()
    a.write_bytes(CODE)
    joined = melih.join(host_info(eray, a), b)
    client = melih.client(joined)
    melih.engine.loop.call_soon_threadsafe(client._channel.close)
    wait_until(lambda: client.state == "online" and client._channel is not None, timeout=10)
    v2 = CODE.replace(b"return 1", b"return 'yeniden'")
    write(a, v2)
    wait_until(lambda: read(b) == v2)


def test_protocol_rejects_wrong_key():
    async def scenario():
        good, _ = codes.derive("AAAABBBB")
        bad, _ = codes.derive("AAAABBBC")
        result = {}

        async def handle(reader, writer):
            try:
                await protocol.server_handshake(reader, writer, lambda sid: (good, "s"))
            except protocol.AuthError:
                result["server"] = "auth"
            writer.close()

        server = await asyncio.start_server(handle, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        with pytest.raises(protocol.AuthError):
            await protocol.connect([("127.0.0.1", port)], "sid", bad)
        channel, _ = await protocol.connect([("127.0.0.1", port)], "sid", good)
        channel.close()
        server.close()
        return result

    assert asyncio.run(scenario()) == {"server": "auth"}


def test_saving_unchanged_file_takes_pending_versions(tmp_path, peers):
    melih = peers("melih")
    eray = peers("eray", policy="side")
    host_path = tmp_path / "m" / "a.py"
    my_path = tmp_path / "e" / "a.py"
    host_path.parent.mkdir()
    my_path.parent.mkdir()
    host_path.write_bytes(CODE)
    eray.join(host_info(melih, host_path), my_path)
    v2 = CODE + b"# melih\n"
    write(host_path, v2)
    side = my_path.parent / "a_melih.py"
    wait_until(side.exists)
    time.sleep(0.05)
    write(my_path, CODE)  # Ctrl+S without changes
    wait_until(lambda: read(my_path) == v2 and not side.exists())


def test_same_file_cannot_be_used_twice(tmp_path, peers):
    eray, melih = peers("eray"), peers("melih")
    a = tmp_path / "a.py"
    a.write_bytes(CODE)
    info = host_info(eray, a)
    with pytest.raises(Exception, match="zaten"):
        eray.share(a)
    joined = melih.call(melih.engine.join(f"{info['code']}@127.0.0.1:{info['_port']}"))
    b = tmp_path / "b.py"
    melih.call(melih.engine.start_join(joined["id"], str(b)))
    second = melih.call(melih.engine.join(f"{info['code']}@127.0.0.1:{info['_port']}"))
    with pytest.raises(JoinError, match="zaten"):
        melih.call(melih.engine.start_join(second["id"], str(b)))
    assert second["id"] not in melih.engine.clients


def test_hostile_file_name_is_reduced_to_basename(tmp_path, peers):
    eray, melih = peers("eray"), peers("melih")
    a = tmp_path / "a.py"
    a.write_bytes(CODE)
    info = host_info(eray, a)
    eray.engine.hosted[next(iter(eray.engine.hosted))].name = "..\\../../evil.py"
    joined = melih.call(melih.engine.join(f"{info['code']}@127.0.0.1:{info['_port']}"))
    assert joined["file"] == "evil.py"
