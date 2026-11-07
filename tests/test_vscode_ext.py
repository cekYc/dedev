"""Installing the VS Code extension from Dedev, against a fake editor command line."""
import json
import os
import sys
import zipfile

import pytest

from dedev import __version__, vscode_ext

FAKE_CLI = r'''
import json, sys, zipfile
state = sys.argv[1]
args = sys.argv[2:]
with open(state, encoding="utf-8") as f:
    installed = json.load(f)
if args[:2] == ["--list-extensions", "--show-versions"]:
    print("ms-python.python@2025.1.0")
    for ext, version in installed.items():
        print(f"{ext}@{version}")
elif args[0] == "--install-extension":
    with zipfile.ZipFile(args[1]) as vsix:
        package = json.loads(vsix.read("extension/package.json"))
    if package["name"] == "bozuk":
        print("Error: corrupt package", file=sys.stderr)
        sys.exit(1)
    installed[package["publisher"] + "." + package["name"]] = package["version"]
    with open(state, "w", encoding="utf-8") as f:
        json.dump(installed, f)
'''


def fake_editor(tmp_path, name="VS Code", installed=None):
    script = tmp_path / "fake_code.py"
    script.write_text(FAKE_CLI, encoding="utf-8")
    state = tmp_path / f"{name}.json"
    state.write_text(json.dumps(installed or {}), encoding="utf-8")
    return vscode_ext.Editor(name, [sys.executable, str(script), str(state)])


def make_vsix(path, name="dedev", version=__version__):
    with zipfile.ZipFile(path, "w") as vsix:
        vsix.writestr("extension/package.json",
                      json.dumps({"publisher": "dedev", "name": name, "version": version}))
    return str(path)


def test_versions():
    assert vscode_ext.needs_update(None)
    assert vscode_ext.needs_update("1.9.9", "2.0.0")
    assert not vscode_ext.needs_update("2.0.0", "2.0.0")
    assert not vscode_ext.needs_update("2.0.1", "2.0.0")
    assert vscode_ext.needs_update("2.0.0", "2.0.10")


def test_install_and_detect(tmp_path):
    editor = fake_editor(tmp_path)
    assert editor.installed_version() is None
    assert vscode_ext.missing_in([editor]) == [editor]
    vsix = make_vsix(tmp_path / "x.vsix")
    assert vscode_ext.install_everywhere([editor], vsix) == ["VS Code"]
    assert editor.installed_version() == __version__
    assert vscode_ext.missing_in([editor]) == []


def test_old_extension_is_updated(tmp_path):
    editor = fake_editor(tmp_path, installed={"dedev.dedev": "1.0.0"})
    assert editor.installed_version() == "1.0.0"
    assert vscode_ext.missing_in([editor]) == [editor]


def test_failures_are_reported(tmp_path):
    editor = fake_editor(tmp_path, name="Cursor")
    with pytest.raises(OSError, match="Cursor: eklenti kurulamadı.*corrupt"):
        vscode_ext.install_everywhere([editor], make_vsix(tmp_path / "b.vsix", name="bozuk"))
    with pytest.raises(OSError, match="VS Code bulunamadı"):
        vscode_ext.install_everywhere([], "x.vsix")
    broken = vscode_ext.Editor("Yok", [str(tmp_path / "olmayan.exe")])
    assert vscode_ext.missing_in([broken]) == []  # an editor that cannot run is skipped


def test_find_editors(tmp_path, monkeypatch):
    code = tmp_path / "code.cmd"
    code.write_text("")
    monkeypatch.setattr(vscode_ext.shutil, "which", lambda cmd: str(code) if cmd == "code" else None)
    monkeypatch.setattr(vscode_ext, "_EDITORS", vscode_ext._EDITORS[:1] + (
        ("Cursor", "cursor", (str(tmp_path / "yok" / "cursor.cmd"),)),))
    found = vscode_ext.find_editors()
    assert [(e.name, e.command) for e in found] == [("VS Code", [str(code)])]


def test_bundled_extension_from_source_and_from_the_exe(tmp_path, monkeypatch):
    vsix = vscode_ext.bundled_vsix()  # running from source: built from vscode/
    with zipfile.ZipFile(vsix) as archive:
        package = json.loads(archive.read("extension/package.json"))
        assert "extension/extension.js" in archive.namelist()
    assert package["version"] == __version__  # the extension and the app ship together

    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    with pytest.raises(OSError):
        vscode_ext.bundled_vsix()
    (tmp_path / vscode_ext.BUNDLED_NAME).write_bytes(b"x")
    assert vscode_ext.bundled_vsix() == os.path.join(str(tmp_path), vscode_ext.BUNDLED_NAME)
