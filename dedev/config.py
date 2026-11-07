"""User settings stored as JSON in the per-user application data folder."""
from __future__ import annotations

import getpass
import json
import os
import sys
from dataclasses import asdict, dataclass, fields

POLICY_AUTO = "auto"      # side file only when the editor shows unsaved changes
POLICY_SIDE = "side"      # always write incoming saves to a_<name>.py
POLICY_DIRECT = "direct"  # always update the file itself
POLICIES = (POLICY_AUTO, POLICY_SIDE, POLICY_DIRECT)

SIDE_SHADOW = "shadow"    # side files go to .dedev/gelen/ (compilers and linters never see them)
SIDE_VISIBLE = "visible"  # side files are written next to the file (a_melih.py)
SIDE_MODES = (SIDE_SHADOW, SIDE_VISIBLE)


def _default_name() -> str:
    try:
        return getpass.getuser()
    except Exception:
        return "kullanici"


def app_dir(profile: str = "") -> str:
    if sys.platform == "win32":
        root = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "Dedev")
    else:
        root = os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "dedev")
    return os.path.join(root, profile) if profile else root


@dataclass
class Config:
    name: str = ""
    policy: str = POLICY_AUTO
    side_mode: str = SIDE_SHADOW
    notifications: bool = True
    editor_bridge: bool = True  # local bridge for the VS Code extension
    internet: bool = False      # while sharing: open the port on the router (UPnP/NAT-PMP) + STUN
    vscode_offered: str = ""    # Dedev version for which installing the VS Code extension was offered
    path: str = ""

    def __post_init__(self):
        self.name = self.name.strip() or _default_name()
        if self.policy not in POLICIES:
            self.policy = POLICY_AUTO
        if self.side_mode not in SIDE_MODES:
            self.side_mode = SIDE_SHADOW

    @classmethod
    def load(cls, profile: str = "") -> "Config":
        path = os.path.join(app_dir(profile), "config.json")
        known = {f.name for f in fields(cls)} - {"path"}
        try:
            with open(path, encoding="utf-8") as f:
                data = {k: v for k, v in json.load(f).items() if k in known}
        except (OSError, ValueError, AttributeError):
            data = {}
        return cls(path=path, **data)

    def save(self) -> None:
        if not self.path:
            return
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        data = {k: v for k, v in asdict(self).items() if k != "path"}
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
