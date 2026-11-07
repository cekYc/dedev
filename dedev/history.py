"""Local time machine: copies of a file taken before Dedev changes it.

Kept in <root>/.dedev/history/<path>/<time>_<reason><ext> (the extension is
kept so the copy opens with syntax highlighting); only the newest KEEP
copies of each file survive.
"""
from __future__ import annotations

import os
import time

from . import files, workspace

KEEP = 20

MERGE = "birlestirme"           # the user's version before an automatic merge
JOIN = "katilim"                # a local file replaced when joining a session
IGNORED = "yok-sayilan"         # an incoming version the user chose to ignore
DELETED = "silinen"             # someone else's newer version of a file deleted here
ROLLBACK = "geri-almadan-once"  # the merged version replaced by an undo


def _folder(root: str, rel: str) -> str:
    return workspace.local_path(workspace.meta_dir(root, "history"), rel)


def save(root: str, rel: str, content: bytes, reason: str) -> str:
    folder = _folder(root, rel)
    now = time.time()
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(now)) + f"-{int(now * 1000) % 1000:03d}"
    ext = os.path.splitext(rel)[1]
    # Several copies within the same clock tick (Windows' clock is coarse): number them
    # whatever their reason, so the names still sort in the order they were taken.
    # After the newest number, never a free one: pruning frees the oldest numbers.
    try:
        taken = os.listdir(folder)
    except FileNotFoundError:  # the file's first copy
        taken = []
    prefix = f"{stamp}-"
    used = [int(name[len(prefix):len(prefix) + 3]) for name in taken
            if name.startswith(prefix) and name[len(prefix):len(prefix) + 3].isdigit()]
    index = max(used) + 1 if used else 0
    path = os.path.join(folder, f"{stamp}-{index:03d}_{reason}{ext}")
    files.write_file(path, content)
    for old in entries(root, rel)[:-KEEP]:
        files.remove_file(old)
    return path


def entries(root: str, rel: str) -> list[str]:
    """Copies of ``rel``, oldest first."""
    folder = workspace.local_path(os.path.join(root, workspace.META_DIR, "history"), rel)
    try:
        names = sorted(n for n in os.listdir(folder) if not n.startswith("."))
    except OSError:
        return []
    return [os.path.join(folder, n) for n in names if os.path.isfile(os.path.join(folder, n))]


def latest(root: str, rel: str, reason: str | None = None) -> str | None:
    for path in reversed(entries(root, rel)):
        if reason is None or os.path.splitext(os.path.basename(path))[0].endswith("_" + reason):
            return path
    return None
