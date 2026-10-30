"""File helpers: safe reads/writes and side-file names (a.py -> a_melih.py)."""
from __future__ import annotations

import os
import shutil
import tempfile
import time

MAX_FILE_SIZE = 10 * 1024 * 1024

_BAD_CHARS = set('<>:"/\\|?*')


class FileProblem(Exception):
    pass


def read_file(path: str) -> bytes | None:
    """File content, or None if it is missing / temporarily locked."""
    for attempt in range(3):
        try:
            with open(path, "rb") as f:
                return f.read()
        except FileNotFoundError:
            return None
        except PermissionError:  # Windows: another program is writing it (or it is a folder)
            if os.path.isdir(path):
                return None
            time.sleep(0.03 * (attempt + 1))
        except OSError:
            return None
    return None


def is_binary(data: bytes | None) -> bool:
    return data is not None and b"\0" in data[:8192]


def stat_signature(path: str) -> tuple[int, int] | None:
    try:
        st = os.stat(path)
    except OSError:
        return None
    return st.st_mtime_ns, st.st_size


def write_file(path: str, data: bytes) -> None:
    """Replace the file atomically so editors never see half-written content."""
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".dedev-", suffix=".tmp", dir=directory)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        try:
            shutil.copymode(path, tmp)
        except OSError:  # new file: mkstemp's 0600 would be too strict
            try:
                os.chmod(tmp, 0o644)
            except OSError:
                pass
        for attempt in range(6):
            try:
                os.replace(tmp, path)
                return
            except PermissionError:  # file briefly locked (antivirus, indexer...)
                time.sleep(0.05 * (attempt + 1))
        with open(path, "wb") as f:
            f.write(data)
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass


def remove_file(path: str) -> None:
    try:
        os.unlink(path)
    except OSError:
        pass


def check_shareable(path: str) -> bytes:
    """Read a file chosen for sharing, rejecting binaries and huge files."""
    try:
        size = os.path.getsize(path)
    except OSError as exc:
        raise FileProblem(f"Dosya okunamadı: {exc}") from exc
    if size > MAX_FILE_SIZE:
        raise FileProblem("Dosya çok büyük (en fazla 10 MB).")
    data = read_file(path)
    if data is None:
        raise FileProblem("Dosya okunamadı.")
    if is_binary(data):
        raise FileProblem("Tek dosya olarak yalnızca metin (kod) dosyaları paylaşılabilir.")
    return data


def safe_name(name: str) -> str:
    cleaned = "".join("_" if c in _BAD_CHARS or ord(c) < 32 else c for c in name.strip())
    cleaned = cleaned.replace(" ", "_").strip("._")
    return cleaned[:40] or "kullanici"


def side_path(path: str, author: str, index: int = 1) -> str:
    """a.py + 'melih' -> a_melih.py (index > 1 -> a_melih_2.py)."""
    directory, base = os.path.split(path)
    stem, ext = os.path.splitext(base)
    suffix = safe_name(author) + (f"_{index}" if index > 1 else "")
    return os.path.join(directory, f"{stem}_{suffix}{ext}")


def shadow_side_path(root: str, path: str, author: str, index: int = 1) -> str:
    """Shadow mode: <root>/src/a.py -> <root>/.dedev/gelen/src/a_melih.py.

    Kept out of the project tree so compilers, linters and test runners never
    see two copies of the same code.
    """
    rel_dir = os.path.relpath(os.path.dirname(os.path.abspath(path)), os.path.abspath(root))
    target = os.path.join(root, ".dedev", "gelen", "" if rel_dir == os.curdir else rel_dir)
    return side_path(os.path.join(target, os.path.basename(path)), author, index)


def backup_path(path: str) -> str:
    directory, base = os.path.split(path)
    stem, ext = os.path.splitext(base)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    return os.path.join(directory, f"{stem}.yedek-{stamp}{ext}")
