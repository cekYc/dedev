"""Shared folders: which files belong to them and how they are packed.

A folder session contains every file and folder under the shared root except
ignored ones (see ignore.py). Paths in a session are relative, always use "/"
and must be valid on every platform, so a session started on Linux never
makes another peer create a file Windows cannot handle, or one outside the
shared folder.
"""
from __future__ import annotations

import io
import os
import re
import tarfile

from . import files, ignore
from .files import FileProblem

META_DIR = ".dedev"  # per-folder data: shadow side files, history, merge inputs
MAX_ENTRIES = 20000
MAX_TOTAL_SIZE = 256 * 1024 * 1024

_RESERVED = {"CON", "PRN", "AUX", "NUL"} | {f"{p}{i}" for p in ("COM", "LPT") for i in range(1, 10)}
_BAD_CHARS = set('<>:"\\|?*')

# Other names that open .git and .dedev on some disks: Windows short names (GIT~1, or
# GI7EB3~1 when many names collide) and names with invisible characters (macOS, HFS+).
_SHORT_META = re.compile(r"(?:git|gi[0-9a-f]{4}|dedev|de[0-9a-f]{4})~[0-9]+", re.IGNORECASE)
_INVISIBLE = dict.fromkeys([*range(0x200C, 0x2010), *range(0x202A, 0x202F),
                            *range(0x206A, 0x2070), 0xFEFF])


def _is_meta(part: str) -> bool:
    """``part`` names the .git or .dedev folder, also under one of its other names."""
    return part.translate(_INVISIBLE).lower() in ignore.NEVER or bool(_SHORT_META.fullmatch(part))


def valid_rel(rel) -> bool:
    """A relative session path that is safe and portable ("src/a.py")."""
    if not isinstance(rel, str) or not rel or len(rel) > 1024:
        return False
    for part in rel.split("/"):
        if not part or part in (".", "..") or part != part.rstrip(" ."):
            return False  # Windows silently drops trailing dots and spaces
        if any(c in _BAD_CHARS or ord(c) < 32 for c in part):
            return False
        if part.split(".")[0].upper() in _RESERVED or _is_meta(part):
            return False
    return True


def local_path(root: str, rel: str) -> str:
    return os.path.join(root, *rel.split("/"))


def rel_path(root: str, path: str) -> str | None:
    """Session path of ``path`` if it is inside ``root``."""
    try:
        rel = os.path.relpath(os.path.abspath(path), os.path.abspath(root))
    except ValueError:  # another drive
        return None
    if rel == os.curdir or rel == os.pardir or rel.startswith(os.pardir + os.sep):
        return None
    return rel.replace(os.sep, "/")


def is_inside(root: str, path: str) -> bool:
    """Writing ``path`` is safe: even after resolving links and short names it is inside
    ``root`` and not in a .git or .dedev folder there."""
    real_root = os.path.normcase(os.path.realpath(root))
    real = os.path.normcase(os.path.realpath(path))
    prefix = real_root.rstrip(os.sep) + os.sep
    return real.startswith(prefix) and not any(
        part.lower() in ignore.NEVER for part in real[len(prefix):].split(os.sep))


def meta_dir(root: str, *parts: str) -> str:
    """<root>/.dedev/<parts>, created on first use and hidden from git."""
    base = os.path.join(root, META_DIR)
    if not os.path.isdir(base):
        os.makedirs(base, exist_ok=True)
        try:
            with open(os.path.join(base, ".gitignore"), "w", encoding="utf-8") as f:
                f.write("# Dedev'in yerel verileri (yan dosyalar, geçmiş); paylaşılmaz.\n*\n")
        except OSError:
            pass
    path = os.path.join(base, *parts)
    os.makedirs(path, exist_ok=True)
    return path


def _is_link(entry: os.DirEntry) -> bool:
    if entry.is_symlink():
        return True
    is_junction = getattr(entry, "is_junction", None)  # Windows directory junctions (3.12+)
    return bool(is_junction and is_junction())


class Scanner:
    """Lists the files of a shared folder, honouring the ignore rules.

    Parsed ignore files and decisions are cached; both are dropped when an
    ignore file changes. Links are never followed.
    """

    def __init__(self, root: str):
        self.root = root
        self._dir_rules: dict[str, tuple[tuple, list]] = {}
        self._decisions: dict[tuple[str, bool], bool] = {}

    def ignored(self, rel: str, is_dir: bool = False) -> bool:
        """For a single path (e.g. reported by an editor): also checks its folders."""
        rules = list(ignore.DEFAULT_RULES)
        parts = rel.split("/")
        for depth in range(len(parts)):
            folder = "/".join(parts[:depth])
            cached = self._dir_rules.get(folder)
            if cached:
                rules += cached[1]
            sub = "/".join(parts[:depth + 1])
            sub_is_dir = is_dir or depth < len(parts) - 1
            if parts[depth].lower() in ignore.NEVER or ignore.matches(rules, sub, sub_is_dir):
                return True
        return False

    def _rules_for(self, rel_dir: str, entries: list, inherited: list) -> list:
        present = []
        for name in ignore.IGNORE_FILES:  # .gitignore first: .dedevignore may override it
            entry = next((e for e in entries if e.name == name), None)
            if entry is not None and entry.is_file(follow_symlinks=False):
                try:
                    st = entry.stat(follow_symlinks=False)
                except OSError:
                    continue
                present.append((name, st.st_mtime_ns, st.st_size))
        signature = tuple(present)
        cached = self._dir_rules.get(rel_dir)
        if cached is None or cached[0] != signature:
            own = []
            for name, _, _ in present:
                data = files.read_file(os.path.join(local_path(self.root, rel_dir) if rel_dir
                                                    else self.root, name))
                if data:
                    own += ignore.parse(data.decode("utf-8", "replace"), rel_dir)
            if cached is not None or own:
                self._decisions.clear()  # rules changed: decide again
            cached = (signature, own)
            self._dir_rules[rel_dir] = cached
        return inherited + cached[1] if cached[1] else inherited

    def _is_ignored(self, rel: str, is_dir: bool, rules: list) -> bool:
        key = (rel, is_dir)
        decision = self._decisions.get(key)
        if decision is None:
            decision = self._decisions[key] = ignore.matches(rules, rel, is_dir)
        return decision

    def scan(self, exclude=frozenset()):
        """-> ({rel: (mtime_ns, size)} of files, {rel} of folders, [rel] of unusable names)."""
        found: dict[str, tuple[int, int]] = {}
        dirs: set[str] = set()
        skipped: list[str] = []
        stack = [("", list(ignore.DEFAULT_RULES))]
        while stack:
            rel_dir, rules = stack.pop()
            try:
                with os.scandir(local_path(self.root, rel_dir) if rel_dir else self.root) as it:
                    entries = list(it)
            except OSError:
                continue
            rules = self._rules_for(rel_dir, entries, rules)
            for entry in entries:
                if entry.name.lower() in ignore.NEVER:
                    continue
                rel = f"{rel_dir}/{entry.name}" if rel_dir else entry.name
                try:
                    if _is_link(entry):
                        continue
                    is_dir = entry.is_dir(follow_symlinks=False)
                except OSError:
                    continue
                if rel in exclude or self._is_ignored(rel, is_dir, rules):
                    continue
                if not valid_rel(rel):
                    skipped.append(rel)
                    continue
                if is_dir:
                    dirs.add(rel)
                    stack.append((rel, rules))
                    continue
                try:
                    if entry.is_file(follow_symlinks=False):
                        st = entry.stat(follow_symlinks=False)
                        found[rel] = (st.st_mtime_ns, st.st_size)
                except OSError:
                    continue
        return found, dirs, skipped


class Tree:
    """Contents of a folder read for sharing."""

    def __init__(self):
        self.files: dict[str, bytes] = {}
        self.sigs: dict[str, tuple[int, int]] = {}
        self.dirs: set[str] = set()
        self.too_big: list[str] = []
        self.skipped: list[str] = []


def read_tree(root: str, scanner: Scanner | None = None) -> Tree:
    if not os.path.isdir(root):
        raise FileProblem("Klasör bulunamadı.")
    found, dirs, skipped = (scanner or Scanner(root)).scan()
    if len(found) + len(dirs) > MAX_ENTRIES:
        raise FileProblem(f"Klasörde çok fazla dosya var (en fazla {MAX_ENTRIES}). Gereksiz "
                          "klasörleri .gitignore veya .dedevignore dosyasıyla dışarıda bırak.")
    tree = Tree()
    tree.dirs, tree.skipped = dirs, skipped
    total = 0
    for rel, sig in sorted(found.items()):
        if sig[1] > files.MAX_FILE_SIZE:
            tree.too_big.append(rel)
            continue
        data = files.read_file(local_path(root, rel))
        if data is None:
            continue
        total += len(data)
        if total > MAX_TOTAL_SIZE:
            raise FileProblem("Klasör çok büyük (en fazla 256 MB). Gereksiz klasörleri "
                              ".gitignore veya .dedevignore dosyasıyla dışarıda bırak.")
        tree.files[rel], tree.sigs[rel] = data, sig
    return tree


# ------------------------------------------------------------------ snapshot

def pack_snapshot(items) -> bytes:
    """[(rel, content)] as a gzip compressed tar stream (the initial download)."""
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz", compresslevel=6, format=tarfile.PAX_FORMAT) as tar:
        for rel, content in items:
            info = tarfile.TarInfo(rel)
            info.size = len(content)
            tar.addfile(info, io.BytesIO(content))
    return buffer.getvalue()


def unpack_snapshot(data: bytes) -> dict[str, bytes]:
    """Reads a snapshot without ever touching the disk; rejects anything odd."""
    result: dict[str, bytes] = {}
    total = 0
    try:
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
            for member in tar:
                if not member.isfile() or not valid_rel(member.name) or member.size > files.MAX_FILE_SIZE:
                    raise ValueError(f"geçersiz kayıt: {member.name!r}")
                total += member.size
                if total > MAX_TOTAL_SIZE:
                    raise ValueError("paket çok büyük")
                stream = tar.extractfile(member)
                result[member.name] = stream.read() if stream is not None else b""
    except (tarfile.TarError, OSError, EOFError) as exc:
        raise ValueError(f"bozuk paket: {exc}") from exc
    return result
