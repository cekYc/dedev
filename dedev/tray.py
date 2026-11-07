"""System tray icon (pystray). Menu actions are forwarded to the UI thread."""
from __future__ import annotations

import logging
import os
import sys
import threading

try:
    import pystray
except Exception:
    # Linux: pystray only falls back on ImportError; a broken AppIndicator/GTK
    # setup raises ValueError instead. Use the plain X11 backend then.
    if not sys.platform.startswith("linux") or "PYSTRAY_BACKEND" in os.environ:
        raise
    os.environ["PYSTRAY_BACKEND"] = "xorg"
    import pystray
from pystray import Menu, MenuItem as Item

from . import icons, winutil
from .config import POLICY_AUTO, POLICY_DIRECT, POLICY_SIDE, SIDE_SHADOW

POLICY_LABELS = [
    (POLICY_AUTO, "Otomatik (düzenleyicide kaydedilmemiş değişiklik varsa yan dosya)"),
    (POLICY_SIDE, "Her zaman yan dosyaya yaz (a_isim.py)"),
    (POLICY_DIRECT, "Her zaman dosyayı doğrudan güncelle"),
]

log = logging.getLogger(__name__)

# pystray's X11 backend can only show Latin-1 window titles.
_ASCII = str.maketrans("ğĞıİşŞ", "gGiIsS")


def _title(text: str) -> str:
    return text if winutil.IS_WINDOWS else text.translate(_ASCII)


class Tray:
    def __init__(self, app):
        self.app = app
        self._level = "idle"
        self.icon = pystray.Icon("dedev", icons.make("idle"), _title("Dedev"), menu=self._menu())

    def _post(self, action: str, *args):
        return lambda: self.app.post("tray", action=action, args=args)

    def _menu(self) -> Menu:
        config = self.app.config

        def policy_item(policy, label):
            return Item(label, self._post("policy", policy), radio=True,
                        checked=lambda item: config.policy == policy)

        return Menu(
            Item("Dedev'i göster", self._post("show"), default=True),
            Menu.SEPARATOR,
            Item("Klasör paylaş…", self._post("share_folder")),
            Item("Dosya paylaş…", self._post("share")),
            Item("Koda katıl…", self._post("join")),
            Menu.SEPARATOR,
            Item("Gelen değişiklikler", Menu(*[policy_item(p, l) for p, l in POLICY_LABELS])),
            Item("Yan dosyaları .dedev/gelen içinde tut", self._post("side_mode"),
                 checked=lambda item: config.side_mode == SIDE_SHADOW),
            Item("İnternetten katılıma izin ver (port aç)", self._post("internet"),
                 checked=lambda item: config.internet),
            Item("Bildirimleri göster", self._post("notifications"),
                 checked=lambda item: config.notifications),
            Item("VS Code eklentisini kur", self._post("vscode")),
            Item("Windows ile başlat", self._post("autostart"),
                 checked=lambda item: winutil.autostart_enabled(self.app.profile),
                 visible=winutil.IS_WINDOWS),
            Menu.SEPARATOR,
            Item("Çıkış", self._post("quit")),
        )

    def start(self) -> None:
        try:
            self.icon.run_detached()  # Windows: runs its own message loop thread
        except NotImplementedError:
            threading.Thread(target=self.icon.run, name="dedev-tray", daemon=True).start()

    def refresh_menu(self) -> None:
        try:
            self.icon.update_menu()
        except Exception:
            log.debug("Menü güncellenemedi", exc_info=True)

    def set_state(self, level: str, tooltip: str) -> None:
        try:
            if level != self._level:
                self._level = level
                self.icon.icon = icons.make(level)
            self.icon.title = _title(tooltip[:120])
        except Exception:
            log.debug("Simge güncellenemedi", exc_info=True)

    def notify(self, title: str, text: str) -> None:
        try:
            self.icon.notify(text[:250], title[:60])
        except Exception:
            log.debug("Bildirim gösterilemedi", exc_info=True)

    def stop(self) -> None:
        try:
            self.icon.stop()
        except Exception:
            pass
