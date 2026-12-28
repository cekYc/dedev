import os

import pytest

from dedev import history, ignore, workspace


def ignored(patterns, rel, is_dir=False, base=""):
    return ignore.matches(ignore.parse(patterns, base), rel, is_dir)


@pytest.mark.parametrize("patterns,rel,is_dir,expected", [
    ("*.log", "a.log", False, True),
    ("*.log", "deep/er/a.log", False, True),
    ("*.log", "a.log.txt", False, False),
    ("build/", "build", True, True),
    ("build/", "build", False, False),          # only folders
    ("build/", "src/build", True, True),        # at any depth
    ("/build", "src/build", True, False),       # anchored to the file's folder
    ("/build", "build", True, True),
    ("doc/*.txt", "doc/a.txt", False, True),
    ("doc/*.txt", "doc/x/a.txt", False, False),  # * never crosses "/"
    ("doc/**/*.txt", "doc/x/y/a.txt", False, True),
    ("doc/**/*.txt", "doc/a.txt", False, True),
    ("**/cache", "a/b/cache", True, True),
    ("logs/**", "logs/a/b.txt", False, True),
    ("logs/**", "logs", True, False),
    ("a?c", "abc", False, True),
    ("a?c", "a/c", False, False),
    ("[abc].py", "b.py", False, True),
    ("[!abc].py", "b.py", False, False),
    ("[!abc].py", "d.py", False, True),
    ("\\#notes", "#notes", False, True),
    ("#comment", "#comment", False, False),
    ("*.log\n!keep.log", "keep.log", False, False),  # the last matching rule wins
    ("!keep.log\n*.log", "keep.log", False, True),
    ("foo\\ ", "foo ", False, True),             # escaped trailing space is kept
    ("foo   ", "foo", False, True),
])
def test_gitignore_patterns(patterns, rel, is_dir, expected):
    assert ignored(patterns, rel, is_dir) == expected


def test_rules_of_a_subfolder_apply_only_there():
    rules = ignore.parse("*.tmp", "sub")
    assert ignore.matches(rules, "sub/a.tmp", False)
    assert ignore.matches(rules, "sub/x/a.tmp", False)
    assert not ignore.matches(rules, "a.tmp", False)
    assert not ignore.matches(rules, "other/a.tmp", False)


@pytest.mark.parametrize("rel,ok", [
    ("a.py", True), ("src/a.py", True), (".gitignore", True), ("ayşe/çalışma.txt", True),
    ("", False), ("/a.py", False), ("a//b", False), ("../a", False), ("a/../b", False),
    ("a\\b", False), ("a:b", False), ("aux.c", False), ("COM1", False), ("a.", False),
    ("a ", False), (".git/config", False), ("x/.git/HEAD", False), (".dedev/gelen/a.py", False),
    ("a\x01b", False), (None, False), ("x" * 1100, False),
    # other names of .git and .dedev: Windows short names, invisible characters (HFS+)
    ("GIT~1/hooks/pre-commit", False), ("git~2", False), ("sub/GI7EB3~1/config", False),
    ("DEDEV~1/history", False), ("DE12AF~1/x", False), (".g\u200cit/config", False),
    ("git~1.txt", True), ("digit~1/a.py", True), ("PROGRA~1/a.py", True),
])
def test_valid_rel(rel, ok):
    assert workspace.valid_rel(rel) == ok


def make_tree(root, files):
    for rel, data in files.items():
        path = os.path.join(root, *rel.split("/"))
        if rel.endswith("/"):
            os.makedirs(path, exist_ok=True)
            continue
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(data)


def test_scanner_honours_ignore_files_and_defaults(tmp_path):
    make_tree(str(tmp_path), {
        "main.py": b"print(1)\n",
        ".gitignore": b"*.log\nsecret/\n",
        "app.log": b"x",
        "secret/key.txt": b"x",
        "node_modules/lib/index.js": b"x",
        "__pycache__/main.cpython-312.pyc": b"x",
        ".git/HEAD": b"ref",
        "src/util.py": b"u\n",
        "src/.gitignore": b"local_*.py\n",
        "src/local_x.py": b"x",
        "src/.dedevignore": b"!local_keep.py\n",
        "src/local_keep.py": b"k",
        "empty/": None,
        ".dedev/history/a.py": b"x",
        ".dedev-abc.tmp": b"partial",
    })
    found, dirs, skipped = workspace.Scanner(str(tmp_path)).scan()
    assert sorted(found) == [".gitignore", "main.py", "src/.dedevignore", "src/.gitignore",
                             "src/local_keep.py", "src/util.py"]
    assert dirs == {"src", "empty"}
    assert skipped == []


def test_scanner_notices_changed_rules(tmp_path):
    make_tree(str(tmp_path), {"a.txt": b"a", "b.txt": b"b"})
    scanner = workspace.Scanner(str(tmp_path))
    assert sorted(scanner.scan()[0]) == ["a.txt", "b.txt"]
    (tmp_path / ".gitignore").write_bytes(b"b.txt\n")
    assert sorted(scanner.scan()[0]) == [".gitignore", "a.txt"]
    assert scanner.ignored("b.txt") and not scanner.ignored("a.txt")
    assert scanner.ignored("node_modules/x/y.js")


def test_scanner_skips_links(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "x.txt").write_bytes(b"x")
    root = tmp_path / "root"
    root.mkdir()
    (root / "a.txt").write_bytes(b"a")
    try:
        os.symlink(str(outside), str(root / "link"), target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are not available")
    found, dirs, _ = workspace.Scanner(str(root)).scan()
    assert sorted(found) == ["a.txt"] and dirs == set()
    assert not workspace.is_inside(str(root), str(root / "link" / "x.txt"))
    assert workspace.is_inside(str(root), str(root / "new" / "x.txt"))


def test_nothing_is_written_into_git_or_dedev_folders(tmp_path):
    root = str(tmp_path)
    make_tree(root, {".git/hooks/": None, ".dedev/history/": None, "src/": None})
    for rel in (".git/hooks/pre-commit", ".git/config", ".dedev/history/x"):
        assert not workspace.is_inside(root, workspace.local_path(root, rel))
    for rel in ("src/a.py", ".gitignore", ".github/ci.yml", "git/config"):
        assert workspace.is_inside(root, workspace.local_path(root, rel))
    for alias in ("GIT~1", "DEDEV~1"):  # only where the disk makes short names
        if os.path.isdir(os.path.join(root, alias)):
            assert not workspace.is_inside(root, os.path.join(root, alias, "x"))


def test_unportable_names_are_skipped(tmp_path):
    if os.name == "nt":
        pytest.skip("such names cannot even be created on Windows")
    make_tree(str(tmp_path), {"ok.txt": b"x", "a:b.txt": b"x", "aux.c": b"x"})
    found, _, skipped = workspace.Scanner(str(tmp_path)).scan()
    assert sorted(found) == ["ok.txt"] and sorted(skipped) == ["a:b.txt", "aux.c"]


def test_read_tree(tmp_path, monkeypatch):
    make_tree(str(tmp_path), {"a.py": b"a", "sub/b.bin": b"\x00\x01", "big.txt": b"x" * 50, "e/": None})
    monkeypatch.setattr("dedev.files.MAX_FILE_SIZE", 40)
    tree = workspace.read_tree(str(tmp_path))
    assert tree.files == {"a.py": b"a", "sub/b.bin": b"\x00\x01"}
    assert tree.dirs == {"sub", "e"} and tree.too_big == ["big.txt"]
    monkeypatch.setattr("dedev.workspace.MAX_ENTRIES", 2)
    with pytest.raises(workspace.FileProblem):
        workspace.read_tree(str(tmp_path))


def test_snapshot_roundtrip_and_rejects():
    items = [("a.py", b"print(1)\n"), ("src/ç/b.txt", b"\x00bin"), ("empty.txt", b"")]
    assert workspace.unpack_snapshot(workspace.pack_snapshot(items)) == dict(items)
    for bad in ("../evil", "/abs", "a\\b", ".git/config", "GIT~1/config"):
        with pytest.raises(ValueError):
            workspace.unpack_snapshot(workspace.pack_snapshot([(bad, b"x")]))
    with pytest.raises(ValueError):
        workspace.unpack_snapshot(b"not a tarball")


def test_meta_dir_is_hidden_from_git(tmp_path):
    path = workspace.meta_dir(str(tmp_path), "gelen")
    assert os.path.isdir(path)
    assert (tmp_path / ".dedev" / ".gitignore").read_text(encoding="utf-8").strip().endswith("*")


def test_history_order_within_one_clock_tick(tmp_path, monkeypatch):
    monkeypatch.setattr(history.time, "time", lambda: 1_700_000_000.0)  # a coarse clock
    root = str(tmp_path)
    for i, reason in enumerate([history.MERGE, history.JOIN, history.MERGE, history.IGNORED] * 3):
        history.save(root, "a.py", f"v{i}".encode(), reason)
    copies = [open(p, "rb").read() for p in history.entries(root, "a.py")]
    assert copies == [f"v{i}".encode() for i in range(12)]
    assert open(history.latest(root, "a.py", history.MERGE), "rb").read() == b"v10"

    # Pruning the oldest must not make room for the next copy at the front.
    monkeypatch.setattr(history, "KEEP", 3)
    for i in range(12, 18):
        history.save(root, "b.py", f"v{i}".encode(), history.MERGE)
    assert [open(p, "rb").read() for p in history.entries(root, "b.py")] == [b"v15", b"v16", b"v17"]


def test_history_keeps_newest_copies(tmp_path, monkeypatch):
    monkeypatch.setattr(history, "KEEP", 3)
    root = str(tmp_path)
    for i in range(5):
        history.save(root, "src/a.py", f"v{i}".encode(), history.MERGE if i % 2 == 0 else history.JOIN)
    copies = history.entries(root, "src/a.py")
    assert [open(p, "rb").read() for p in copies] == [b"v2", b"v3", b"v4"]
    assert all(p.endswith(".py") for p in copies)
    assert open(history.latest(root, "src/a.py", history.JOIN), "rb").read() == b"v3"
    assert history.latest(root, "src/b.py") is None
