"""Packs the VS Code extension (vscode/) into a .vsix without Node.js.

    python tools/build_vsix.py            # -> dist/dedev-vscode-<version>.vsix
    python tools/build_vsix.py --kur      # ... and install it with `code --install-extension`

The extension has no npm dependencies, so this writes the same layout as
`vsce package`: [Content_Types].xml, extension.vsixmanifest and extension/.
"""
import argparse
import fnmatch
import json
import os
import shutil
import subprocess
import sys
import zipfile
from xml.sax.saxutils import escape, quoteattr

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SOURCE = os.path.join(ROOT, "vscode")
CONTENT_TYPES = {".json": "application/json", ".js": "application/javascript",
                 ".md": "text/markdown", ".svg": "image/svg+xml", ".png": "image/png",
                 ".vsixmanifest": "text/xml"}


def ignored_patterns():
    with open(os.path.join(SOURCE, ".vscodeignore"), encoding="utf-8") as f:
        patterns = [line.strip() for line in f if line.strip() and not line.startswith("#")]
    return patterns + [".vscodeignore", "node_modules/**"]


def collect():
    patterns = ignored_patterns()
    found = []
    for folder, dirs, names in os.walk(SOURCE):
        dirs.sort()
        for name in sorted(names):
            rel = os.path.relpath(os.path.join(folder, name), SOURCE).replace(os.sep, "/")
            if not any(fnmatch.fnmatch(rel, p) or fnmatch.fnmatch(rel, p.rstrip("*").rstrip("/") + "/*")
                       for p in patterns):
                found.append(rel)
    return found


def manifest(pkg):
    props = {
        "Microsoft.VisualStudio.Code.Engine": pkg["engines"]["vscode"],
        "Microsoft.VisualStudio.Code.ExtensionDependencies": "",
        "Microsoft.VisualStudio.Code.ExtensionPack": "",
        "Microsoft.VisualStudio.Code.ExtensionKind": "workspace",
        "Microsoft.VisualStudio.Code.LocalizedLanguages": "",
        "Microsoft.VisualStudio.Code.EnabledApiProposals": "",
        "Microsoft.VisualStudio.Code.ExecutesCode": "true",
        "Microsoft.VisualStudio.Services.GitHubFlavoredMarkdown": "true",
        "Microsoft.VisualStudio.Services.Content.Pricing": "Free",
    }
    properties = "\n".join(f"      <Property Id={quoteattr(k)} Value={quoteattr(v)} />"
                           for k, v in props.items())
    return f"""<?xml version="1.0" encoding="utf-8"?>
<PackageManifest Version="2.0.0" xmlns="http://schemas.microsoft.com/developer/vsx-schema/2011" xmlns:d="http://schemas.microsoft.com/developer/vsx-schema-design/2011">
  <Metadata>
    <Identity Language="en-US" Id={quoteattr(pkg["name"])} Version={quoteattr(pkg["version"])} Publisher={quoteattr(pkg["publisher"])} />
    <DisplayName>{escape(pkg["displayName"])}</DisplayName>
    <Description xml:space="preserve">{escape(pkg["description"])}</Description>
    <Tags>{escape(",".join(pkg.get("keywords", [])))}</Tags>
    <Categories>{escape(",".join(pkg.get("categories", [])))}</Categories>
    <GalleryFlags>Public</GalleryFlags>
    <Properties>
{properties}
    </Properties>
  </Metadata>
  <Installation>
    <InstallationTarget Id="Microsoft.VisualStudio.Code"/>
  </Installation>
  <Dependencies/>
  <Assets>
    <Asset Type="Microsoft.VisualStudio.Code.Manifest" Path="extension/package.json" Addressable="true" />
    <Asset Type="Microsoft.VisualStudio.Services.Content.Details" Path="extension/readme.md" Addressable="true" />
  </Assets>
</PackageManifest>
"""


def build(output=None):
    with open(os.path.join(SOURCE, "package.json"), encoding="utf-8") as f:
        pkg = json.load(f)
    files = collect()
    output = output or os.path.join(ROOT, "dist", f"dedev-vscode-{pkg['version']}.vsix")
    os.makedirs(os.path.dirname(output), exist_ok=True)
    extensions = sorted({os.path.splitext(rel)[1].lower() for rel in files} | {".vsixmanifest"})
    types = "".join(f'<Default Extension="{ext}" ContentType="{CONTENT_TYPES.get(ext, "application/octet-stream")}"/>'
                    for ext in extensions)
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as vsix:
        vsix.writestr("[Content_Types].xml", '<?xml version="1.0" encoding="utf-8"?>\n<Types xmlns='
                      f'"http://schemas.openxmlformats.org/package/2006/content-types">{types}</Types>')
        vsix.writestr("extension.vsixmanifest", manifest(pkg))
        for rel in files:
            name = "readme.md" if rel.lower() == "readme.md" else rel
            vsix.write(os.path.join(SOURCE, *rel.split("/")), f"extension/{name}")
    return output


def main():
    parser = argparse.ArgumentParser(description="Dedev VS Code eklentisini .vsix olarak paketle")
    parser.add_argument("--cikti", help="çıktı dosyası (varsayılan: dist/dedev-vscode-<sürüm>.vsix)")
    parser.add_argument("--kur", action="store_true", help="paketledikten sonra VS Code'a kur")
    parser.add_argument("--code", default="code", help="VS Code komutu (ör. code-insiders, cursor)")
    args = parser.parse_args()
    output = build(args.cikti)
    print(f"wrote {output}")  # ASCII: CI consoles may use a legacy code page
    if args.kur:
        command = shutil.which(args.code) or args.code
        return subprocess.call([command, "--install-extension", output, "--force"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
