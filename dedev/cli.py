"""Console mode: share or join without the tray UI (also handy on Linux/macOS)."""
from __future__ import annotations

import concurrent.futures
import os
import queue
import sys
import time

from . import codes
from .config import SIDE_SHADOW, SIDE_VISIBLE, Config, app_dir
from .engine import Engine
from .files import FileProblem
from .sync import JoinError

SIDE_CHOICES = {"gizli": SIDE_SHADOW, "gorunur": SIDE_VISIBLE}


def _say(text: str) -> None:
    print(time.strftime("%H:%M:%S ") + text, flush=True)


def run(args) -> int:
    for stream in (sys.stdout, sys.stderr):  # redirected output may use a legacy code page
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass
    config = Config.load(args.profil)
    if args.ad:
        config.name = args.ad
    if args.politika:
        config.policy = args.politika
    if args.yan:
        config.side_mode = SIDE_CHOICES[args.yan]
    if args.internet:
        config.internet = True
    events: queue.Queue = queue.Queue()
    bridge_dir = app_dir(args.profil) if config.editor_bridge and not args.koprusuz else None
    engine = Engine(config, lambda kind, data: events.put((kind, data)), bridge_dir=bridge_dir)
    engine.start()
    session_id = None
    try:
        if args.komut == "paylas":
            info = engine.submit(engine.share(args.yol)).result(120)
            _say(f"Kod: {info['code']}   (farklı ağdan: {info['invite']})")
        else:
            info = engine.submit(engine.join(args.kod)).result(60)
            path = args.yol or os.path.join(os.getcwd(), info["file"])
            info = engine.submit(engine.start_join(info["id"], path)).result(600)
        session_id = info["id"]
        if engine.bridge is not None:
            _say(f"VS Code köprüsü açık (port {engine.bridge.port}).")
        _say("Çıkmak için Ctrl+C.")
        last_status = None
        while True:
            try:
                kind, data = events.get(timeout=0.5)
            except queue.Empty:
                continue
            if kind == "ask":  # nobody to ask here: never lose work, keep the local copy
                _say(f"{data['author']}, {data['file']} dosyasını sildi; sendeki kopya korunuyor.")
                engine.submit(engine.resolve_delete(data["session"], data["rel"], True))
            elif kind in ("log", "notify"):
                prefix = f"{data['title']}: " if kind == "notify" else ""
                _say(prefix + data["text"])
            elif kind == "session" and data["info"]["id"] == session_id:
                info = data["info"]
                status = (info["status"], tuple(info["peers"]))
                if status != last_status:
                    last_status = status
                    _say(f"[{info['status']}] kişiler: {', '.join(info['peers'])}")
                if info["level"] == "ended":
                    return 0
    except KeyboardInterrupt:
        return 0
    except concurrent.futures.TimeoutError:  # before OSError: it is a subclass on 3.11+
        print("Hata: zaman aşımı", file=sys.stderr)
        return 1
    except (JoinError, FileProblem, codes.InvalidCode, OSError) as exc:
        print(f"Hata: {exc}", file=sys.stderr)
        return 1
    finally:
        engine.stop()
