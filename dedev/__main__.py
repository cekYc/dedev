"""Entry point: `python -m dedev` (tray app) or `python -m dedev paylas|katil ...` (console)."""
from __future__ import annotations

import argparse
import logging
import logging.handlers
import os
import sys

from . import APP_NAME, __version__
from .config import POLICIES, app_dir

_ALIASES = {"share": "paylas", "join": "katil"}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="dedev", description=f"{APP_NAME}: eşler arası canlı dosya ve klasör paylaşımı")
    parser.add_argument("--profil", default="", help="ayrı ayarlarla ikinci bir kopya çalıştır")
    parser.add_argument("--gizli", action="store_true", help="pencereyi açmadan tepside başlat")
    parser.add_argument("--surum", action="version", version=f"{APP_NAME} {__version__}")
    parser.add_argument("--eklenti-kur", action="store_true",
                        help="VS Code eklentisini (Dedev ile gelen sürümü) kur ve çık")
    parser.add_argument("--selftest", nargs="?", const="", default=None, help=argparse.SUPPRESS)
    commands = parser.add_subparsers(dest="komut", metavar="{paylas,katil}")
    share = commands.add_parser("paylas", aliases=["share"],
                                help="klasörü ya da dosyayı paylaş (konsol modu)")
    share.add_argument("yol", help="paylaşılacak proje klasörü veya dosya")
    join = commands.add_parser("katil", aliases=["join"], help="koda katıl (konsol modu)")
    join.add_argument("kod", help="ör. K7QM-2XPA veya K7QM-2XPA@192.168.1.20:47800")
    join.add_argument("yol", nargs="?",
                      help="yerel klasör ya da dosya (varsayılan: bu klasörde aynı ad)")
    for sub in (share, join):
        sub.add_argument("--ad", help="diğerlerinin göreceği adın")
        sub.add_argument("--politika", choices=POLICIES, help="gelen değişiklikler: auto, side, direct")
        sub.add_argument("--yan", choices=("gizli", "gorunur"),
                         help="yan dosyalar: gizli (.dedev/gelen, varsayılan) ya da gorunur (a_isim.py)")
        sub.add_argument("--koprusuz", action="store_true", help="VS Code köprüsünü açma")
        sub.add_argument("--internet", action="store_true",
                         help="paylaşırken yönlendiricide port aç (UPnP/NAT-PMP) ve genel adresi "
                              "STUN ile öğren")
        sub.add_argument("--profil", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    return parser


def setup_logging(profile: str, console: bool) -> None:
    handlers: list[logging.Handler] = []
    try:
        directory = app_dir(profile)
        os.makedirs(directory, exist_ok=True)
        handlers.append(logging.handlers.RotatingFileHandler(
            os.path.join(directory, "dedev.log"), maxBytes=1_000_000, backupCount=2, encoding="utf-8"))
    except OSError:
        pass
    if console and sys.stderr is not None:  # windowed builds have no stderr
        stream = logging.StreamHandler()
        stream.setLevel(logging.WARNING)
        handlers.append(stream)
    logging.basicConfig(level=logging.INFO, handlers=handlers,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")


def selftest(output: str) -> int:
    """Used by the build to check that the packaged app has everything it needs."""
    import traceback
    try:
        import tkinter

        from PIL import ImageTk

        from . import app, bridge, codes, icons, merge, protocol, tray, vscode_ext, workspace
        assert app.App and tray.Tray and bridge.Bridge
        if getattr(sys, "frozen", False):  # Dedev.exe must carry the VS Code extension
            assert os.path.getsize(vscode_ext.bundled_vsix()) > 1000
        root = tkinter.Tk()
        root.withdraw()
        ImageTk.PhotoImage(icons.make("ok"))
        root.destroy()
        assert merge.merge3(b"a\nb\n", b"A\nb\n", b"a\nB\n").content == b"A\nB\n"
        assert protocol.unpack(protocol.pack(b"x")) == b"x"
        assert workspace.unpack_snapshot(workspace.pack_snapshot([("a/b.py", b"x")])) == {"a/b.py": b"x"}
        codes.derive(codes.generate())
        result, status = "ok\n", 0
    except Exception:
        result, status = traceback.format_exc(), 1
    if output:
        with open(output, "w", encoding="utf-8") as f:
            f.write(result)
    elif sys.stdout is not None:
        print(result, end="")
    return status


def install_extension() -> int:
    """`Dedev.exe --eklenti-kur`: install the VS Code extension without opening the app."""
    from . import vscode_ext
    try:
        done = vscode_ext.install_everywhere()
        text, status = f"Dedev eklentisi kuruldu: {', '.join(done)}. VS Code açıksa yeniden başlat.", 0
    except OSError as exc:
        text, status = str(exc), 1
    if sys.stdout is not None:
        print(text)
    else:  # windowed build: no console to print to
        import tkinter
        from tkinter import messagebox
        root = tkinter.Tk()
        root.withdraw()
        (messagebox.showinfo if status == 0 else messagebox.showerror)(APP_NAME, text)
        root.destroy()
    return status


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    if args.selftest is not None:
        return selftest(args.selftest)
    if args.eklenti_kur:
        return install_extension()
    if args.komut:
        args.komut = _ALIASES.get(args.komut, args.komut)
        setup_logging(args.profil, console=True)
        from . import cli
        return cli.run(args)

    setup_logging(args.profil, console=False)
    from . import winutil
    winutil.enable_dpi_awareness()
    if not winutil.acquire_single_instance(args.profil):
        import tkinter
        from tkinter import messagebox
        root = tkinter.Tk()
        root.withdraw()
        messagebox.showinfo(APP_NAME, "Dedev zaten çalışıyor; sistem tepsisindeki simgeye tıklayın.")
        root.destroy()
        return 0
    from .app import App
    App(profile=args.profil, hidden=args.gizli).run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
