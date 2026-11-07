"""Installing the Dedev VS Code extension from Dedev itself.

Dedev.exe carries the extension (.vsix); this finds VS Code (and its forks:
Insiders, Cursor, VSCodium, Windsurf), tells whether the extension is missing
or older, and installs it with the editor's own command line.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile

from . import __version__

EXTENSION_ID = "dedev.dedev"
BUNDLED_NAME = "dedev-vscode.vsix"

# (shown name, command, usual places of the command on Windows / macOS)
_EDITORS = (
    ("VS Code", "code", (r"%LOCALAPPDATA%\Programs\Microsoft VS Code\bin\code.cmd",
                         r"%ProgramFiles%\Microsoft VS Code\bin\code.cmd",
                         "/Applications/Visual Studio Code.app/Contents/Resources/app/bin/code")),
    ("VS Code Insiders", "code-insiders",
     (r"%LOCALAPPDATA%\Programs\Microsoft VS Code Insiders\bin\code-insiders.cmd",)),
    ("Cursor", "cursor", (r"%LOCALAPPDATA%\Programs\cursor\resources\app\bin\cursor.cmd",
                          "/Applications/Cursor.app/Contents/Resources/app/bin/cursor")),
    ("VSCodium", "codium", (r"%LOCALAPPDATA%\Programs\VSCodium\bin\codium.cmd",
                            r"%ProgramFiles%\VSCodium\bin\codium.cmd")),
    ("Windsurf", "windsurf", (r"%LOCALAPPDATA%\Programs\Windsurf\bin\windsurf.cmd",)),
)


class Editor:
    def __init__(self, name: str, command: list[str]):
        self.name, self.command = name, command

    def __repr__(self) -> str:
        return f"Editor({self.name!r}, {self.command!r})"

    def _run(self, *args: str, timeout: float = 120) -> subprocess.CompletedProcess:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)  # no console flashing from Dedev.exe
        env = dict(os.environ)
        env.pop("ELECTRON_RUN_AS_NODE", None)
        return subprocess.run(self.command + list(args), capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=timeout,
                              creationflags=flags, env=env)

    def installed_version(self, *extra: str) -> str | None:
        """Version of the Dedev extension in this editor, None if it is not installed."""
        out = self._run("--list-extensions", "--show-versions", *extra, timeout=60).stdout
        match = re.search(rf"^{re.escape(EXTENSION_ID)}@(\S+)\s*$", out, re.IGNORECASE | re.MULTILINE)
        return match.group(1) if match else None

    def install(self, vsix: str, *extra: str) -> None:
        result = self._run("--install-extension", vsix, "--force", *extra)
        if result.returncode != 0:
            detail = (result.stderr or result.stdout).strip().splitlines()
            raise OSError(f"{self.name}: eklenti kurulamadı ({detail[-1] if detail else result.returncode})")


def find_editors() -> list[Editor]:
    found, seen = [], set()
    for name, command, places in _EDITORS:
        candidates = [shutil.which(command)] + [os.path.expandvars(p) for p in places]
        for path in candidates:
            if path and os.path.isfile(path) and "%" not in path:
                key = os.path.normcase(os.path.realpath(path))
                if key not in seen:
                    seen.add(key)
                    found.append(Editor(name, [path]))
                break
    return found


def _version_key(version: str) -> tuple:
    return tuple(int(p) if p.isdigit() else 0 for p in re.split(r"[.\-+]", version))


def needs_update(installed: str | None, bundled: str = __version__) -> bool:
    return installed is None or _version_key(installed) < _version_key(bundled)


def bundled_vsix() -> str:
    """The extension shipped with this Dedev (built from vscode/ when running from source)."""
    base = getattr(sys, "_MEIPASS", None)
    if base:  # inside Dedev.exe (PyInstaller)
        path = os.path.join(base, BUNDLED_NAME)
        if os.path.isfile(path):
            return path
        raise OSError("Bu Dedev sürümünde VS Code eklentisi yok.")
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    sys.path.insert(0, os.path.join(root, "tools"))
    try:
        import build_vsix
    except ImportError as exc:
        raise OSError("VS Code eklentisi bulunamadı.") from exc
    finally:
        sys.path.pop(0)
    return build_vsix.build(os.path.join(tempfile.mkdtemp(prefix="dedev-"), BUNDLED_NAME))


def install_everywhere(editors=None, vsix: str | None = None) -> list[str]:
    """Install (or update) the extension in every editor found; returns what was done."""
    editors = find_editors() if editors is None else editors
    if not editors:
        raise OSError("VS Code bulunamadı. VS Code'u kurduktan sonra tekrar dene.")
    vsix = vsix or bundled_vsix()
    done = []
    for editor in editors:
        editor.install(vsix)
        done.append(editor.name)
    return done


def missing_in(editors=None) -> list[Editor]:
    """Editors that do not have this Dedev's extension yet (or have an older one)."""
    result = []
    for editor in find_editors() if editors is None else editors:
        try:
            if needs_update(editor.installed_version()):
                result.append(editor)
        except (OSError, subprocess.SubprocessError):
            continue
    return result
