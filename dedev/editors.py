"""Guess whether a file has unsaved changes in an editor (Windows only).

A file-sync tool cannot see editor buffers, but most editors show the unsaved
state in their window title: VS Code "● a.py - proj - Visual Studio Code",
Notepad++ "*C:\\x\\a.py - Notepad++", Sublime "a.py • - Sublime Text",
gVim "a.py + (C:\\x) - GVIM". This is only the fallback: with the Dedev VS
Code extension the exact state comes over the bridge (see bridge.py).
"""
from __future__ import annotations

import os
import re
import sys

DIRTY = "dirty"   # shown with an unsaved-changes marker
CLEAN = "clean"   # shown by an editor that would display such a marker
OPEN = "open"     # shown by an editor that never displays it (JetBrains, Notepad)

_DIRTY_CHARS = ("●", "•", "⬤")
_MARKER_EDITORS = re.compile(
    r"(visual studio code|vscodium|cursor|windsurf|code - oss|notepad\+\+|sublime text|- g?vim\d*)$")
_OPEN_EDITORS = re.compile(r"(- notepad|- not defteri)$")


def _editor_kind(window_class: str, title: str) -> str | None:
    title = re.sub(r"\s*\(unregistered\)$", "", title)
    if _MARKER_EDITORS.search(title):
        return CLEAN
    if window_class == "SunAwtFrame" or _OPEN_EDITORS.search(title):
        return OPEN
    return None


def _looks_dirty(title: str, match: re.Match) -> bool:
    if any(c in title for c in _DIRTY_CHARS) or title.startswith("*"):
        return True
    before = title[:match.start()].rstrip()
    after = title[match.end():].lstrip()
    return before.endswith("*") or after.startswith(("*", "+", "[+]"))


def classify(windows: list[tuple[str, str]], filename: str, ignore_apps=()) -> str | None:
    """windows: (window class, title) pairs. Returns DIRTY, OPEN, CLEAN or None.

    ignore_apps: lower-case editor names (title endings) whose windows are
    skipped, e.g. VS Code when its extension already reports the exact state.
    """
    pattern = re.compile(r"(?<![\w.\-])" + re.escape(filename.lower()) + r"(?![\w\-]|\.\w)")
    skipped = tuple(ignore_apps)
    state = None
    for window_class, title in windows:
        title = title.strip().lower()
        if skipped and title.endswith(skipped):
            continue
        match = pattern.search(title)
        if not match:
            continue
        kind = _editor_kind(window_class, title)
        if kind is None:
            continue
        if _looks_dirty(title, match):
            return DIRTY
        if kind == OPEN or state is None:
            state = kind
    return state


_api = None


def _windows_list() -> list[tuple[str, str]]:
    import ctypes
    from ctypes import wintypes

    global _api
    if _api is None:
        enum_proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.EnumWindows.argtypes = [enum_proc, wintypes.LPARAM]
        user32.IsWindowVisible.argtypes = [wintypes.HWND]
        user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
        user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        _api = user32, enum_proc
    user32, enum_proc = _api
    result: list[tuple[str, str]] = []

    @enum_proc
    def callback(hwnd, _lparam):
        if user32.IsWindowVisible(hwnd):
            length = user32.GetWindowTextLengthW(hwnd)
            if length:
                title = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(hwnd, title, length + 1)
                cls = ctypes.create_unicode_buffer(256)
                user32.GetClassNameW(hwnd, cls, 256)
                result.append((cls.value, title.value))
        return True

    user32.EnumWindows(callback, 0)
    return result


def file_state(path: str, ignore_apps=()) -> str | None:
    if sys.platform != "win32":
        return None
    try:
        return classify(_windows_list(), os.path.basename(path), ignore_apps)
    except Exception:  # never let a heuristic break syncing
        return None
