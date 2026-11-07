"""Main window (tkinter) living next to the tray icon."""
from __future__ import annotations

import logging
import os
import queue
import threading
import time
import tkinter as tk
import tkinter.font as tkfont
from tkinter import filedialog, messagebox, ttk

from PIL import ImageTk

from . import APP_NAME, __version__, codes, discovery, icons, vscode_ext, winutil
from .config import (POLICIES, POLICY_AUTO, POLICY_DIRECT, POLICY_SIDE, SIDE_SHADOW, SIDE_VISIBLE,
                     Config, app_dir)
from .engine import Engine
from .files import FileProblem
from .sync import JoinError

log = logging.getLogger(__name__)

ROLES = {"host": "Paylaşan", "guest": "Katılımcı"}
POLICY_CHOICES = {
    POLICY_AUTO: "Otomatik (önerilen)",
    POLICY_SIDE: "Her zaman yan dosyaya yaz (a_isim.py)",
    POLICY_DIRECT: "Her zaman doğrudan güncelle",
}
POLICY_HELP = {
    POLICY_AUTO: "Biri kaydedince dosyan güncellenir; düzenleyicinde kaydedilmemiş değişikliğin "
                 "varsa gelen sürüm yan dosyaya (a_isim.py) yazılır ve sen kaydedince birleştirilir. "
                 "VS Code eklentisi varsa kaydedilmemiş değişiklik kesin olarak bilinir.",
    POLICY_SIDE: "Gelen sürümler her zaman yan dosyaya (a_isim.py) yazılır; dosyanı kaydettiğinde "
                 "(değişiklik yapmadan kaydetsen bile) birleştirilir.",
    POLICY_DIRECT: "Gelen sürümler dosyana hemen yazılır. Düzenleyicin dosyayı yeniden yükler.",
}
LEVEL_COLORS = {"ok": "#1e7d46", "pending": "#b97800", "conflict": "#c0392b",
                "offline": "#7a7f87", "ended": "#7a7f87", "connecting": "#2f6db5"}
SEVERITY = ["conflict", "pending", "offline", "connecting", "ok"]
MUTED = "#6b7280"


class App:
    def __init__(self, profile: str = "", hidden: bool = False, use_tray: bool = True):
        self.profile = profile
        self.hidden = hidden
        self.config = Config.load(profile)
        self.events: queue.Queue = queue.Queue()
        self.engine = Engine(self.config, lambda kind, data: self.post(kind, **data),
                             bridge_dir=app_dir(profile) if self.config.editor_bridge else None)
        self.sessions: dict[int, dict] = {}
        self.shown_session: int | None = None
        self._share_text = ""
        self._save_job = None
        self._hide_hint_shown = False
        self._closing = False

        self.root = tk.Tk()
        self.root.withdraw()
        self.root.report_callback_exception = self._on_tk_error
        self._build()

        self.tray = None
        if use_tray:
            try:
                from .tray import Tray
                self.tray = Tray(self)
            except Exception:  # e.g. no tray support on this desktop
                log.exception("Sistem tepsisi kullanılamıyor")

    # ------------------------------------------------------------------ setup

    def post(self, kind: str, **data) -> None:
        """Thread-safe: queue something for the UI thread."""
        self.events.put((kind, data))

    def run(self) -> None:
        self.engine.start()
        self._show_footer()
        if self.tray is not None:
            try:
                self.tray.start()
            except Exception:
                log.exception("Sistem tepsisi başlatılamadı")
                self.tray = None
        if not self.hidden or self.tray is None:
            self.show()
        self.root.after(100, self._drain)
        if self.config.vscode_offered != __version__:
            threading.Thread(target=self._check_vscode, name="dedev-vscode-check", daemon=True).start()
        try:
            self.root.mainloop()
        finally:  # the tray thread would otherwise keep the process alive
            if self.tray is not None:
                self.tray.stop()

    def _build(self) -> None:
        root = self.root
        root.title(f"{APP_NAME} · canlı kod paylaşımı")
        root.geometry("800x760")
        root.minsize(680, 640)
        self._window_icon = ImageTk.PhotoImage(icons.make("ok", 64))
        root.iconphoto(True, self._window_icon)
        root.protocol("WM_DELETE_WINDOW", self.hide)

        style = ttk.Style(root)
        if "vista" not in style.theme_names() and "clam" in style.theme_names():
            style.theme_use("clam")
        base = tkfont.nametofont("TkDefaultFont")
        size = abs(base.cget("size")) or 9
        title_font = base.copy()
        title_font.configure(size=size + 7, weight="bold")
        code_font = tkfont.nametofont("TkFixedFont").copy()
        code_font.configure(size=size + 13, weight="bold")
        entry_font = tkfont.nametofont("TkFixedFont").copy()
        entry_font.configure(size=size + 4)
        if winutil.IS_WINDOWS:
            code_font.configure(family="Consolas")
            entry_font.configure(family="Consolas")
        self._fonts = (title_font, code_font, entry_font)

        outer = ttk.Frame(root, padding=14)
        outer.pack(fill="both", expand=True)

        header = ttk.Frame(outer)
        header.pack(fill="x")
        ttk.Label(header, text=APP_NAME, font=title_font).pack(side="left")
        ttk.Label(header, text="geliştiriciler için eşler arası canlı dosya ve klasör paylaşımı",
                  foreground=MUTED).pack(side="left", padx=(10, 0), pady=(8, 0))
        self.vscode_button = ttk.Button(header, text="VS Code eklentisini kur",
                                        command=self.install_vscode_extension)
        self.vscode_button.pack(side="right")

        settings = ttk.Frame(outer)
        settings.pack(fill="x", pady=(12, 2))
        ttk.Label(settings, text="Adın:").grid(row=0, column=0, sticky="w")
        self.name_var = tk.StringVar(value=self.config.name)
        ttk.Entry(settings, textvariable=self.name_var, width=16).grid(row=0, column=1, padx=(6, 18))
        self.name_var.trace_add("write", lambda *_: self._schedule_save())
        ttk.Label(settings, text="Gelen değişiklikler:").grid(row=0, column=2, sticky="w")
        self.policy_var = tk.StringVar(value=POLICY_CHOICES[self.config.policy])
        policy_box = ttk.Combobox(settings, textvariable=self.policy_var, state="readonly",
                                  values=[POLICY_CHOICES[p] for p in POLICIES])
        policy_box.grid(row=0, column=3, sticky="ew", padx=(6, 0))
        policy_box.bind("<<ComboboxSelected>>", lambda _e: self.set_policy(
            next(p for p, label in POLICY_CHOICES.items() if label == self.policy_var.get())))
        settings.columnconfigure(3, weight=1)
        self.shadow_var = tk.BooleanVar(value=self.config.side_mode == SIDE_SHADOW)
        ttk.Checkbutton(
            outer, variable=self.shadow_var, command=lambda: self.set_side_mode(
                SIDE_SHADOW if self.shadow_var.get() else SIDE_VISIBLE),
            text="Yan dosyaları proje dışında tut (.dedev/gelen): derleyici ve linter'lar görmez"
        ).pack(anchor="w", pady=(6, 0))
        self.internet_var = tk.BooleanVar(value=self.config.internet)
        ttk.Checkbutton(
            outer, variable=self.internet_var,
            command=lambda: self.set_internet(self.internet_var.get()),
            text="İnternetten katılıma izin ver: paylaşırken yönlendiricide port aç (UPnP/NAT-PMP) "
                 "ve genel adresini öğren (STUN)"
        ).pack(anchor="w")
        self.policy_help = ttk.Label(outer, foreground=MUTED, wraplength=720, justify="left")
        self.policy_help.pack(fill="x", pady=(2, 6))
        self._show_policy_help()

        row = ttk.Frame(outer)
        row.pack(fill="x", pady=(4, 0))
        row.columnconfigure(0, weight=1, uniform="half")
        row.columnconfigure(1, weight=1, uniform="half")

        share = ttk.LabelFrame(row, text=" Paylaş ", padding=12)
        share.grid(row=0, column=0, sticky="nsew", padx=(0, 6))
        self.code_caption = ttk.Label(share, foreground=MUTED)
        self.code_caption.grid(row=0, column=0, columnspan=2, sticky="w")
        self.code_label = ttk.Label(share, font=code_font, foreground="#1f5fa8")
        self.code_label.grid(row=1, column=0, sticky="w")
        ttk.Button(share, text="Kopyala", width=9, command=self.copy_shown_code).grid(
            row=1, column=1, sticky="e")
        self.share_folder_button = ttk.Button(share, command=self.share_folder)
        self.share_folder_button.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(8, 0), ipady=3)
        self.share_button = ttk.Button(share, command=self.share_file)
        self.share_button.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(4, 0))
        self.share_hint = ttk.Label(share, foreground=MUTED, wraplength=330, justify="left")
        self.share_hint.grid(row=4, column=0, columnspan=2, sticky="w", pady=(6, 0))
        share.columnconfigure(0, weight=1)

        join = ttk.LabelFrame(row, text=" Koda katıl ", padding=12)
        join.grid(row=0, column=1, sticky="nsew", padx=(6, 0))
        ttk.Label(join, text="Arkadaşının kodu", foreground=MUTED).grid(row=0, column=0, sticky="w")
        self.code_var = tk.StringVar()
        self.code_entry = ttk.Entry(join, textvariable=self.code_var, font=entry_font)
        self.code_entry.grid(row=1, column=0, sticky="ew", pady=(4, 0), ipady=3)
        self.code_entry.bind("<Return>", lambda _e: self.join())
        self.join_button = ttk.Button(join, text="Katıl", command=self.join)
        self.join_button.grid(row=2, column=0, sticky="ew", pady=(8, 0), ipady=3)
        ttk.Label(join, foreground=MUTED, wraplength=330, justify="left",
                  text="Ardından paylaşılan dosyanın ya da klasörün bilgisayarında nereye "
                       "aktarılacağını seçersin. Aynı ağda (Radmin VPN dahil) genelde kod yeter; "
                       "bulunamazsa paylaşanın gönderdiği daveti (KOD@adres) yapıştır."
                  ).grid(row=3, column=0, sticky="w", pady=(6, 0))
        join.columnconfigure(0, weight=1)
        self._show_code(None)

        self.footer = ttk.Label(outer, foreground=MUTED)
        self.footer.pack(side="bottom", anchor="w")

        box = ttk.LabelFrame(outer, text=" Oturumlar ", padding=12)
        box.pack(fill="both", expand=True, pady=6)
        columns = (("file", "Paylaşılan", 120, False), ("code", "Kod", 105, False),
                   ("role", "Rol", 80, False), ("peers", "Kişiler", 150, True),
                   ("status", "Durum", 230, True))
        self.tree = ttk.Treeview(box, columns=[c[0] for c in columns], show="headings",
                                 height=4, selectmode="browse")
        for key, text, width, stretch in columns:
            self.tree.heading(key, text=text, anchor="w")
            self.tree.column(key, width=width, minwidth=60, stretch=stretch, anchor="w")
        for level, color in LEVEL_COLORS.items():
            self.tree.tag_configure(level, foreground=color)
        self.tree.grid(row=0, column=0, sticky="nsew")
        self.tree.bind("<<TreeviewSelect>>", lambda _e: self._update_buttons())
        self.tree.bind("<Double-1>", lambda _e: self.reveal())
        buttons = ttk.Frame(box)
        buttons.grid(row=1, column=0, sticky="ew", pady=(10, 0))
        self.apply_button = ttk.Button(buttons, text="Bekleyenleri şimdi uygula", command=self.apply_pending)
        self.apply_button.pack(side="left")
        self.reveal_button = ttk.Button(buttons, text="Klasörde göster", command=self.reveal)
        self.reveal_button.pack(side="left", padx=6)
        self.copy_button = ttk.Button(buttons, text="Daveti kopyala", command=self.copy_code)
        self.copy_button.pack(side="left")
        self.undo_button = ttk.Button(buttons, text="Birleştirmeyi geri al", command=self.rollback)
        self.undo_button.pack(side="left", padx=6)
        self.leave_button = ttk.Button(buttons, text="Ayrıl", command=self.leave)
        self.leave_button.pack(side="right")
        box.columnconfigure(0, weight=1)
        box.rowconfigure(0, weight=1)

        logbox = ttk.LabelFrame(outer, text=" Etkinlik ", padding=(12, 8))
        logbox.pack(side="bottom", fill="x", pady=(2, 4))  # shrinks first
        self.log_text = tk.Text(logbox, height=5, wrap="word", state="disabled", relief="flat",
                                borderwidth=0, font=base, background=root.cget("background"))
        scroll = ttk.Scrollbar(logbox, command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=scroll.set)
        self.log_text.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        for level, color in (("warn", "#b97800"), ("error", "#c0392b"), ("notify", "#1f5fa8")):
            self.log_text.tag_configure(level, foreground=color)
        self.log_text.tag_configure("time", foreground=MUTED)

        self._update_buttons()

    # ---------------------------------------------------------------- events

    def _drain(self) -> None:
        try:
            while True:
                kind, data = self.events.get_nowait()
                handler = getattr(self, "_on_" + kind, None)
                if handler is not None:
                    handler(**data)
        except queue.Empty:
            pass
        if not self._closing:
            self.root.after(100, self._drain)

    def _on_session(self, info: dict) -> None:
        self.sessions[info["id"]] = info
        iid = str(info["id"])
        shared = (info["file"] or "…") + ("/" if info.get("kind") == "folder" else "")
        values = (shared, info["code"], ROLES.get(info["role"], info["role"]),
                  ", ".join(info["peers"]), info["status"])
        if self.tree.exists(iid):
            self.tree.item(iid, values=values, tags=(info["level"],))
        else:
            self.tree.insert("", "end", iid=iid, values=values, tags=(info["level"],))
            self.tree.selection_set(iid)
        self._update_buttons()
        self._update_tray()

    def _on_session_removed(self, id: int) -> None:
        self.sessions.pop(id, None)
        if id == self.shown_session:
            self._show_code(None)
        if self.tree.exists(str(id)):
            self.tree.delete(str(id))
        self._update_buttons()
        self._update_tray()

    def _on_code(self, code: str) -> None:
        if self.shown_session is None:
            self.code_label.configure(text=codes.pretty(code))

    def _on_log(self, text: str, level: str = "info") -> None:
        self._append_log(text, level)

    def _on_network(self, **_status) -> None:
        self._show_footer()

    def _on_notify(self, title: str, text: str, editor: bool = False, **_details) -> None:
        self._append_log(f"{title}: {text}", "notify")
        # Shown inside VS Code already when its extension covers the file.
        if self.config.notifications and self.tray is not None and not editor:
            self.tray.notify(title, text)

    def _on_ask(self, session: int, rel: str, file: str, author: str, **_details) -> None:
        self.show()
        keep = messagebox.askyesno(
            "Dosya silindi", f"{author}, {file} dosyasını sildi. Sende kaydedilmemiş değişiklikler "
            "olabilir.\n\nKendi kopyanı korumak istiyor musun? (Evet: dosya senin sürümünle geri "
            "getirilir. Hayır: dosya sende de silinir.)", parent=self.root)
        self._run(self.engine.resolve_delete(session, rel, keep))

    def _on_done(self, callback, future) -> None:
        callback(future)

    def _on_tray(self, action: str, args: tuple) -> None:
        if action == "show":
            self.show()
        elif action == "share":
            self.share_file()
        elif action == "share_folder":
            self.share_folder()
        elif action == "join":
            self.show()
            self.code_entry.focus_set()
        elif action == "policy":
            self.set_policy(args[0])
        elif action == "vscode":
            self.install_vscode_extension()
        elif action == "internet":
            self.set_internet(not self.config.internet)
        elif action == "side_mode":
            self.set_side_mode(SIDE_VISIBLE if self.config.side_mode == SIDE_SHADOW else SIDE_SHADOW)
        elif action == "notifications":
            self.config.notifications = not self.config.notifications
            self.config.save()
            self.tray.refresh_menu()
        elif action == "autostart":
            try:
                winutil.set_autostart(not winutil.autostart_enabled(self.profile), self.profile)
            except OSError as exc:
                messagebox.showerror(APP_NAME, f"Ayar değiştirilemedi: {exc}")
            self.tray.refresh_menu()
        elif action == "quit":
            self.quit()

    def _on_tk_error(self, exc_type, exc, tb) -> None:
        log.error("Arayüz hatası", exc_info=(exc_type, exc, tb))
        self._append_log(f"Beklenmeyen hata: {exc}", "error")

    # --------------------------------------------------------------- actions

    def _run(self, coro, callback=None):
        future = self.engine.submit(coro)
        if callback is not None:
            future.add_done_callback(lambda f: self.post("done", callback=callback, future=f))
        return future

    def share_file(self) -> None:
        self.show()
        path = filedialog.askopenfilename(parent=self.root, title="Paylaşılacak dosyayı seç")
        if not path:
            return
        self._busy(self.share_button, "Paylaşılıyor…")
        self._run(self.engine.share(path), self._shared)

    def share_folder(self) -> None:
        self.show()
        path = filedialog.askdirectory(parent=self.root, mustexist=True,
                                       title="Paylaşılacak proje klasörünü seç")
        if not path:
            return
        self._busy(self.share_folder_button, "Klasör okunuyor…")
        self._run(self.engine.share(path), self._shared)

    def _shared(self, future) -> None:
        self._idle(self.share_button, self._share_text)
        self._idle(self.share_folder_button, self._share_folder_text)
        try:
            info = future.result()
        except FileProblem as exc:
            messagebox.showerror("Paylaşılamadı", str(exc), parent=self.root)
            return
        except Exception as exc:
            log.exception("Paylaşım başarısız")
            messagebox.showerror("Paylaşılamadı", str(exc) or exc.__class__.__name__, parent=self.root)
            return
        self._show_code(info)
        # The invite carries the code and the addresses (local network, Radmin...): it works
        # where finding the session by its code alone does not.
        self._copy(info["invite"] or info["code"])
        self._append_log(f"{info['file']} paylaşıldı (kod {info['code']}). Arkadaşlarına gönder, "
                         f"panoya kopyalandı: {info['invite'] or info['code']}", "notify")
        if self.tray is not None and self.config.notifications:
            self.tray.notify("Paylaşım başladı",
                             f"{info['file']} · kod: {info['code']} (davet panoya kopyalandı)")

    def join(self) -> None:
        text = self.code_var.get().strip()
        if not text:
            self.code_entry.focus_set()
            return
        self._busy(self.join_button, "Aranıyor…")
        self._run(self.engine.join(text), self._joined)

    def _joined(self, future) -> None:
        self._idle(self.join_button, "Katıl")
        try:
            info = future.result()
        except JoinError as exc:
            messagebox.showerror("Katılınamadı", str(exc), parent=self.root)
            return
        except Exception as exc:
            log.exception("Katılım başarısız")
            messagebox.showerror("Katılınamadı", str(exc) or exc.__class__.__name__, parent=self.root)
            return
        self.show()
        name = info["file"]
        path = self._ask_folder(name) if info.get("kind") == "folder" else self._ask_file(name)
        if not path:
            self._run(self.engine.leave(info["id"]))
            self._append_log("Katılım iptal edildi.")
            return
        self.code_var.set("")
        self._run(self.engine.start_join(info["id"], path), self._started)

    def _ask_file(self, name: str) -> str:
        ext = os.path.splitext(name)[1]
        types = ([(f"{ext} dosyaları", f"*{ext}")] if ext else []) + [("Tüm dosyalar", "*.*")]
        path = filedialog.asksaveasfilename(
            parent=self.root, title=f"Oturumdaki '{name}' bilgisayarında hangi dosyaya aktarılsın?",
            initialfile=name, filetypes=types, defaultextension=ext, confirmoverwrite=False)
        if path and os.path.exists(path) and not messagebox.askokcancel(
                "Dosya zaten var",
                f"{os.path.basename(path)} zaten var. Oturumdaki içerik bu dosyaya yazılacak; "
                "içerik farklıysa mevcut hâlinin bir yedeği (.yedek-…) alınacak.\n\nDevam edilsin mi?",
                parent=self.root):
            return ""
        return path

    def _ask_folder(self, name: str) -> str:
        parent = filedialog.askdirectory(
            parent=self.root, title=f"Oturumdaki '{name}' klasörü hangi klasörün içine aktarılsın?")
        if not parent:
            return ""
        path = os.path.join(parent, name)
        if os.path.isdir(path) and os.listdir(path) and not messagebox.askokcancel(
                "Klasör boş değil",
                f"{path} zaten var ve içinde dosyalar var. Oturumdaki dosyalar buraya yazılacak "
                "(içeriği farklı olanların önceki hâli .dedev/history içine yedeklenir). Burada olup "
                "oturumda olmayan dosyalar da diğerleriyle paylaşılacak.\n\nDevam edilsin mi?",
                parent=self.root):
            return ""
        return path

    def _started(self, future) -> None:
        try:
            info = future.result()
        except Exception as exc:
            log.exception("Dosya hazırlanamadı")
            messagebox.showerror("Katılınamadı", f"Dosya hazırlanamadı: {exc}", parent=self.root)
            return
        if self.tray is not None and self.config.notifications:
            self.tray.notify("Oturuma katıldın", f"{info['file']} → {info['path']}")

    def _selected(self) -> dict | None:
        selection = self.tree.selection()
        if selection:
            return self.sessions.get(int(selection[0]))
        if len(self.sessions) == 1:
            return next(iter(self.sessions.values()))
        return None

    def apply_pending(self) -> None:
        info = self._selected()
        if info is not None:
            self._run(self.engine.apply_pending(info["id"]))

    def rollback(self) -> None:
        """Undo the newest automatic merge of the selected session."""
        info = self._selected()
        merged = sorted(((d["merged"]["time"], rel) for rel, d in (info or {}).get("files", {}).items()
                         if d.get("merged")), reverse=True)
        if not merged:
            return
        rel = merged[0][1]
        if not messagebox.askokcancel(
                "Birleştirmeyi geri al", f"{rel} birleştirmeden önceki hâline döndürülecek ve bu "
                "sürüm herkese gönderilecek. Birleştirilmiş hâli .dedev/history içinde kalır."
                "\n\nDevam edilsin mi?", parent=self.root):
            return
        self._run(self.engine.action(info["id"], rel, "rollback"), self._rolled_back)

    def _rolled_back(self, future) -> None:
        try:
            future.result()
        except Exception as exc:
            messagebox.showerror("Geri alınamadı", str(exc) or exc.__class__.__name__, parent=self.root)

    def reveal(self) -> None:
        info = self._selected()
        if info is not None and info.get("path"):
            try:
                winutil.reveal_in_folder(info["path"])
            except OSError as exc:
                self._append_log(f"Klasör açılamadı: {exc}", "error")

    def copy_shown_code(self) -> None:
        self._copy(self.code_label.cget("text"))
        self._append_log(f"Kod panoya kopyalandı: {self.code_label.cget('text')}")

    def copy_code(self) -> None:
        info = self._selected()
        if info is not None:
            text = info.get("invite") or info["code"]
            self._copy(text)
            self._append_log(f"Davet panoya kopyalandı: {text}")

    def leave(self) -> None:
        info = self._selected()
        if info is None:
            return
        if info["role"] == "host" and info["level"] != "ended" and not messagebox.askokcancel(
                "Paylaşımı bitir", f"{info['file']} paylaşımı herkes için sona erecek. Devam edilsin mi?",
                parent=self.root):
            return
        self._run(self.engine.leave(info["id"]))

    def set_policy(self, policy: str) -> None:
        if policy not in POLICIES:
            return
        self.config.policy = policy
        self.config.save()
        self.policy_var.set(POLICY_CHOICES[policy])
        self._show_policy_help()
        if self.tray is not None:
            self.tray.refresh_menu()

    # ------------------------------------------------------------ VS Code

    def _check_vscode(self) -> None:
        """Runs in a thread: is there a VS Code without (this version of) the extension?"""
        try:
            missing = vscode_ext.missing_in()
        except Exception:
            log.exception("VS Code kontrol edilemedi")
            return
        if missing:
            self.post("vscode_offer", names=[e.name for e in missing])

    def _on_vscode_offer(self, names: list) -> None:
        self.config.vscode_offered = __version__  # ask once per Dedev version
        self.config.save()
        if messagebox.askyesno(
                "VS Code eklentisi", f"{', '.join(names)} bulundu ama Dedev eklentisi kurulu değil "
                "(ya da eski).\n\nEklenti kimin hangi dosyada olduğunu, gelen değişiklikleri ve "
                "çakışmaları VS Code içinde gösterir. Şimdi kurulsun mu?", parent=self.root):
            self.install_vscode_extension()

    def install_vscode_extension(self) -> None:
        self._busy(self.vscode_button, "Kuruluyor…")

        def work():
            try:
                done = vscode_ext.install_everywhere()
            except Exception as exc:  # shown to the user
                log.exception("VS Code eklentisi kurulamadı")
                self.post("vscode_installed", names=[], error=str(exc) or exc.__class__.__name__)
            else:
                self.post("vscode_installed", names=done, error="")
        threading.Thread(target=work, name="dedev-vscode-install", daemon=True).start()

    def _on_vscode_installed(self, names: list, error: str) -> None:
        self._idle(self.vscode_button, "VS Code eklentisini kur")
        if error:
            messagebox.showerror("VS Code eklentisi", error, parent=self.root)
            return
        self._append_log(f"VS Code eklentisi kuruldu: {', '.join(names)}.", "notify")
        messagebox.showinfo("VS Code eklentisi", f"Dedev eklentisi kuruldu: {', '.join(names)}."
                            "\n\nVS Code açıksa kapatıp yeniden aç. Durum çubuğunda 'Dedev' "
                            "görünecek.", parent=self.root)

    def set_internet(self, enabled: bool) -> None:
        self.config.internet = enabled
        self.config.save()
        self.internet_var.set(enabled)
        self._run(self.engine.set_internet(enabled))
        if self.tray is not None:
            self.tray.refresh_menu()

    def set_side_mode(self, mode: str) -> None:
        self.config.side_mode = mode
        self.config.save()
        self.shadow_var.set(mode == SIDE_SHADOW)
        if self.tray is not None:
            self.tray.refresh_menu()

    # ---------------------------------------------------------------- window

    def show(self) -> None:
        self.root.deiconify()
        self.root.lift()
        try:
            self.root.attributes("-topmost", True)
            self.root.after(300, lambda: self.root.attributes("-topmost", False))
        except tk.TclError:
            pass
        self.root.focus_force()

    def hide(self) -> None:
        if self.tray is None:
            self.quit()
            return
        self.root.withdraw()
        if not self._hide_hint_shown:
            self._hide_hint_shown = True
            self.tray.notify(APP_NAME, "Dedev sistem tepsisinde çalışmaya devam ediyor.")

    def quit(self) -> None:
        hosting = [s for s in self.sessions.values() if s["role"] == "host" and s["level"] != "ended"]
        if hosting:
            self.show()
            if not messagebox.askokcancel("Çıkış", "Paylaştığın oturumlar herkes için kapanacak. "
                                          "Çıkılsın mı?", parent=self.root):
                return
        self._closing = True
        self.root.withdraw()
        self.engine.stop()
        if self.tray is not None:
            self.tray.stop()
        self.root.quit()
        self.root.destroy()

    # --------------------------------------------------------------- helpers

    def _append_log(self, text: str, level: str = "info") -> None:
        widget = self.log_text
        widget.configure(state="normal")
        widget.insert("end", time.strftime("%H:%M:%S  "), ("time",))
        widget.insert("end", text + "\n", (level,))
        lines = int(widget.index("end-1c").split(".")[0])
        if lines > 500:
            widget.delete("1.0", f"{lines - 500}.0")
        widget.configure(state="disabled")
        widget.see("end")

    def _copy(self, text: str) -> None:
        self.root.clipboard_clear()
        self.root.clipboard_append(text)
        self.root.update_idletasks()

    def _busy(self, button: ttk.Button, text: str) -> None:
        button.configure(text=text)
        button.state(["disabled"])

    def _idle(self, button: ttk.Button, text: str) -> None:
        button.configure(text=text)
        button.state(["!disabled"])

    def _update_buttons(self) -> None:
        info = self._selected()
        state = ["!disabled"] if info is not None else ["disabled"]
        for button in (self.reveal_button, self.copy_button, self.leave_button):
            button.state(state)
        pending = info is not None and info["level"] == "pending"
        self.apply_button.state(["!disabled"] if pending else ["disabled"])
        merged = info is not None and any(d.get("merged") for d in info.get("files", {}).values())
        self.undo_button.state(["!disabled"] if merged else ["disabled"])
        if info is not None and info["level"] == "ended":
            self.leave_button.configure(text="Listeden kaldır")
        elif info is not None and info["role"] == "host":
            self.leave_button.configure(text="Paylaşımı bitir")
        else:
            self.leave_button.configure(text="Ayrıl")

    def _update_tray(self) -> None:
        if self.tray is None:
            return
        active = [s for s in self.sessions.values() if s["level"] != "ended"]
        levels = {s["level"] for s in active}
        level = next((lvl for lvl in SEVERITY if lvl in levels), "idle")
        tooltip = f"{APP_NAME} · {len(active)} oturum" if active else f"{APP_NAME} · boşta"
        if level in ("conflict", "pending"):
            tooltip += " · çakışma var" if level == "conflict" else " · bekleyen değişiklik"
        self.tray.set_state(level, tooltip)

    def _show_code(self, info: dict | None) -> None:
        """Big code: the pending one-time code, or the code of the last share."""
        if info is None:
            self.shown_session = None
            self.code_label.configure(text=codes.pretty(self.engine.next_code))
            self.code_caption.configure(text="Tek seferlik kodun")
            self.share_hint.configure(text="Kodu paylaşmak için birlikte çalışacağınız proje "
                                           "klasörünü (ya da tek bir dosyayı) seç. Kod yalnızca o "
                                           "oturumda geçerlidir.")
            self._share_folder_text, self._share_text = "Klasör seç ve paylaş…", "Tek dosya paylaş…"
        else:
            self.shown_session = info["id"]
            self.code_label.configure(text=info["code"])
            self.code_caption.configure(text=f"Kodun · {info['file']} için etkin")
            self.share_hint.configure(text="Davet (kod ve adresler) panoya kopyalandı, "
                                           "arkadaşlarına gönder. Her yeni paylaşım için yeni kod "
                                           "üretilir.")
            self._share_folder_text, self._share_text = "Başka bir klasör paylaş…", "Tek dosya paylaş…"
        self.share_folder_button.configure(text=self._share_folder_text)
        self.share_button.configure(text=self._share_text)

    def _show_footer(self) -> None:
        addresses = discovery.local_ipv4_addresses()
        footer = f"Sürüm {__version__}"
        if addresses:
            footer += f"  ·  Bu bilgisayarın ağ adresi: {addresses[0]}"
        for ip in addresses[1:]:
            if discovery.vpn_name(ip):
                footer += f"  ·  {discovery.vpn_name(ip)}: {ip}"
        bridge = self.engine.bridge
        footer += (f"  ·  VS Code köprüsü: açık (port {bridge.port})" if bridge is not None
                   else "  ·  VS Code köprüsü: kapalı")
        network = self.engine.network
        footer += {
            "working": "  ·  İnternet: port açılıyor…",
            "open": f"  ·  İnternet: açık ({network['address']}, {network['method']})",
            "direct": f"  ·  İnternet: doğrudan ({network['address']})",
            "failed": "  ·  İnternet: port açılamadı",
            "cgnat": "  ·  İnternet: operatör NAT'ı (CGNAT)",
        }.get(network["state"], "")
        if network.get("ipv6"):
            footer += ("  ·  IPv6: açık (modem izin verdi)" if network.get("ipv6_state") == "open"
                       else "  ·  IPv6: davette (modem izin veriyorsa çalışır)")
        self.footer.configure(text=footer)

    def _show_policy_help(self) -> None:
        self.policy_help.configure(text=POLICY_HELP[self.config.policy])

    def _schedule_save(self) -> None:
        if self._save_job is not None:
            self.root.after_cancel(self._save_job)
        self._save_job = self.root.after(600, self._save_name)

    def _save_name(self) -> None:
        self._save_job = None
        name = " ".join(self.name_var.get().split())
        if name and name != self.config.name:
            self.config.name = name
            self.config.save()
            self._append_log(f"Adın '{name}' olarak kaydedildi (yeni oturumlarda geçerli).")
