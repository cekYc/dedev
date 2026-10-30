"""Windows integration: start with Windows, single instance, DPI awareness."""
from __future__ import annotations

import os
import sys

IS_WINDOWS = sys.platform == "win32"
_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
_RUN_VALUE = "Dedev"
_mutex = None


def enable_dpi_awareness() -> None:
    if not IS_WINDOWS:
        return
    import ctypes
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def acquire_single_instance(profile: str = "") -> bool:
    """False if Dedev (same profile) is already running."""
    global _mutex
    if not IS_WINDOWS:
        return True
    import ctypes
    from ctypes import wintypes
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    _mutex = kernel32.CreateMutexW(None, False, f"Local\\Dedev-{profile or 'default'}")
    return ctypes.get_last_error() != 183  # ERROR_ALREADY_EXISTS


def _autostart_command(profile: str) -> str:
    extra = f' --profil "{profile}"' if profile else ""
    if getattr(sys, "frozen", False):  # PyInstaller exe
        return f'"{sys.executable}" --gizli{extra}'
    pythonw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    python = pythonw if os.path.exists(pythonw) else sys.executable
    launcher = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "run_dedev.py")
    if os.path.exists(launcher):
        return f'"{python}" "{launcher}" --gizli{extra}'
    return f'"{python}" -m dedev --gizli{extra}'


def _run_value(profile: str) -> str:
    return f"{_RUN_VALUE}-{profile}" if profile else _RUN_VALUE


def autostart_enabled(profile: str = "") -> bool:
    if not IS_WINDOWS:
        return False
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY) as key:
            winreg.QueryValueEx(key, _run_value(profile))
        return True
    except OSError:
        return False


def set_autostart(enabled: bool, profile: str = "") -> None:
    if not IS_WINDOWS:
        return
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
        if enabled:
            winreg.SetValueEx(key, _run_value(profile), 0, winreg.REG_SZ, _autostart_command(profile))
        else:
            try:
                winreg.DeleteValue(key, _run_value(profile))
            except FileNotFoundError:
                pass


def reveal_in_folder(path: str) -> None:
    """Open the file's folder with the file selected."""
    import subprocess
    if IS_WINDOWS:
        subprocess.Popen(f'explorer /select,"{os.path.normpath(path)}"')
    elif sys.platform == "darwin":
        subprocess.Popen(["open", "-R", path])
    else:
        subprocess.Popen(["xdg-open", os.path.dirname(path)])
