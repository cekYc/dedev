"""Launcher used for running from source and for the PyInstaller build."""
import sys

from dedev.__main__ import main

if __name__ == "__main__":
    sys.exit(main())
