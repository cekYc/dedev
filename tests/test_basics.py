import os

import pytest

from dedev import codes, editors, files
from dedev.config import Config


def test_code_generation_and_normalization():
    code = codes.generate()
    assert len(code) == codes.CODE_LENGTH
    assert codes.normalize(codes.pretty(code)) == code
    assert codes.normalize(codes.pretty(code).lower()) == code
    # look-alike characters typed on a Turkish keyboard
    assert codes.normalize("ab1o-ılİ0") == "AB10111" + "0"
    with pytest.raises(codes.InvalidCode):
        codes.normalize("ABC")
    with pytest.raises(codes.InvalidCode):
        codes.normalize("ABCD-EFGU")


def test_parse_invite():
    assert codes.parse_invite("k7qm-2xpa") == ("K7QM2XPA", None)
    assert codes.parse_invite("K7QM-2XPA@192.168.1.5:5000") == ("K7QM2XPA", [("192.168.1.5", 5000)])
    assert codes.parse_invite("K7QM-2XPA@pc.local") == ("K7QM2XPA", [("pc.local", codes.DEFAULT_PORT)])
    assert codes.parse_invite("K7QM-2XPA@192.168.1.5:47800,88.12.34.56:47801") == (
        "K7QM2XPA", [("192.168.1.5", 47800), ("88.12.34.56", 47801)])
    with pytest.raises(codes.InvalidCode):
        codes.parse_invite("K7QM-2XPA@,")


def test_derive_is_deterministic():
    key1, sid1 = codes.derive("K7QM2XPA")
    key2, sid2 = codes.derive("K7QM2XPA")
    key3, sid3 = codes.derive("K7QM2XPB")
    assert key1 == key2 and sid1 == sid2
    assert key1 != key3 and sid1 != sid3


def test_side_and_backup_paths():
    p = os.path.join("proj", "a.py")
    assert files.side_path(p, "melih") == os.path.join("proj", "a_melih.py")
    assert files.side_path(p, "melih", 2) == os.path.join("proj", "a_melih_2.py")
    assert files.side_path(os.path.join("x", "Makefile"), "ayşe") == os.path.join("x", "Makefile_ayşe")
    assert files.side_path("a.test.py", 'k:a/z"') == "a.test_k_a_z.py"
    assert files.side_path("a.py", " ..") == "a_kullanici.py"
    assert files.backup_path("a.py").startswith("a.yedek-")
    assert files.backup_path("a.py").endswith(".py")


def test_write_and_read(tmp_path):
    p = tmp_path / "a.py"
    files.write_file(str(p), b"hello\n")
    assert files.read_file(str(p)) == b"hello\n"
    files.write_file(str(p), b"bye\n")
    assert files.read_file(str(p)) == b"bye\n"
    assert files.read_file(str(tmp_path / "missing")) is None
    assert sorted(os.listdir(tmp_path)) == ["a.py"]  # no temp files left


def test_check_shareable(tmp_path):
    p = tmp_path / "a.bin"
    p.write_bytes(b"\x00\x01")
    with pytest.raises(files.FileProblem):
        files.check_shareable(str(p))
    p.write_bytes(b"print(1)\n")
    assert files.check_shareable(str(p)) == b"print(1)\n"


@pytest.mark.parametrize("title,cls,expected", [
    ("● a.py - proj - Visual Studio Code", "Chrome_WidgetWin_1", editors.DIRTY),
    ("a.py - proj - Visual Studio Code", "Chrome_WidgetWin_1", editors.CLEAN),
    ("*C:\\proj\\a.py - Notepad++", "Notepad++", editors.DIRTY),
    ("C:\\proj\\a.py - Notepad++", "Notepad++", editors.CLEAN),
    ("C:\\proj\\a.py • - Sublime Text (UNREGISTERED)", "PX_WINDOW_CLASS", editors.DIRTY),
    ("a.py + (C:\\proj) - GVIM", "Vim", editors.DIRTY),
    ("a.py (C:\\proj) - GVIM", "Vim", editors.CLEAN),
    ("proj – a.py", "SunAwtFrame", editors.OPEN),
    ("*a.py - Not Defteri", "Notepad", editors.DIRTY),
    ("a.py - Notepad", "Notepad", editors.OPEN),
    ("data.py - proj - Visual Studio Code", "Chrome_WidgetWin_1", None),
    ("a.py.bak - proj - Visual Studio Code", "Chrome_WidgetWin_1", None),
    ("a.py • cekyc/dedev - Google Chrome", "Chrome_WidgetWin_1", None),
    ("C:\\WINDOWS\\system32\\cmd.exe - python a.py", "ConsoleWindowClass", None),
])
def test_editor_classify(title, cls, expected):
    assert editors.classify([(cls, title)], "a.py") == expected


def test_editor_classify_prefers_open_and_dirty():
    wins = [("Chrome_WidgetWin_1", "a.py - p - Visual Studio Code"), ("SunAwtFrame", "p – a.py")]
    assert editors.classify(wins, "a.py") == editors.OPEN
    wins.append(("Notepad++", "*a.py - Notepad++"))
    assert editors.classify(wins, "a.py") == editors.DIRTY


def test_config_roundtrip(tmp_path, monkeypatch):
    path = tmp_path / "config.json"
    cfg = Config(name="  melih ", policy="nonsense", path=str(path))
    assert cfg.name == "melih" and cfg.policy == "auto"
    cfg.policy = "side"
    cfg.save()
    monkeypatch.setattr("dedev.config.app_dir", lambda profile="": str(tmp_path))
    loaded = Config.load()
    assert loaded.name == "melih" and loaded.policy == "side"
