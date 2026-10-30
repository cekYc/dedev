"""Writes the application icon (.ico) used by the Windows build."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dedev.icons import save_ico  # noqa: E402

if __name__ == "__main__":
    target = sys.argv[1] if len(sys.argv) > 1 else "dedev.ico"
    save_ico(target)
    print(f"wrote {target}")  # ASCII: CI consoles may use a legacy code page
