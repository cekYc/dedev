"""Which paths of a shared folder are left out (.gitignore syntax).

Rules come from built-in defaults (package and build folders, editor swap
files...), every .gitignore in the tree and .dedevignore files. A .dedevignore
uses the same syntax and is read after the .gitignore of the same folder, so
it can also bring something back (e.g. "!dist/"). As in git, the last
matching rule wins and rules of deeper folders come after those of their
parents.
"""
from __future__ import annotations

import re

IGNORE_FILES = (".gitignore", ".dedevignore")
NEVER = (".git", ".dedev")  # git internals and Dedev's own folder are never shared

DEFAULT_PATTERNS = (
    "node_modules/", "venv/", ".venv/", "__pycache__/", "target/", "dist/",
    ".pytest_cache/", ".mypy_cache/", ".tox/", "*.pyc", "*.pyo",
    # temporary files of editors and of Dedev itself
    ".dedev-*.tmp", "*.swp", "*.swo", "*~", ".#*", "*___jb_tmp___", "*___jb_old___",
    ".DS_Store", "Thumbs.db", "desktop.ini",
)


class Rule:
    __slots__ = ("regex", "negate", "dir_only")

    def __init__(self, regex: str, negate: bool, dir_only: bool):
        self.regex = re.compile(regex, re.DOTALL)
        self.negate, self.dir_only = negate, dir_only


def _translate(pattern: str) -> str:
    """Glob of a .gitignore line to a regular expression (without anchors)."""
    out, i, n = [], 0, len(pattern)
    while i < n:
        c = pattern[i]
        if c == "*":
            if pattern.startswith("**", i) and (i == 0 or pattern[i - 1] == "/") and (
                    i + 2 == n or pattern[i + 2] == "/"):
                if i + 2 == n:          # "dir/**" (or "**"): everything inside
                    out.append(".*")
                    i += 2
                else:                   # "**/": zero or more folders
                    out.append("(?:.*/)?")
                    i += 3
                continue
            while i < n and pattern[i] == "*":
                i += 1
            out.append("[^/]*")
            continue
        if c == "?":
            out.append("[^/]")
        elif c == "[":
            j = i + 1
            if j < n and pattern[j] in "!^":
                j += 1
            if j < n and pattern[j] == "]":
                j += 1
            while j < n and pattern[j] != "]":
                j += 1
            if j >= n:  # no closing bracket: a literal "["
                out.append(re.escape(c))
                i += 1
                continue
            body, negate = pattern[i + 1:j], False
            if body[:1] in ("!", "^"):
                body, negate = body[1:], True
            parts, k = [], 0
            while k < len(body):
                ch = body[k]
                if ch == "\\" and k + 1 < len(body):
                    parts.append(re.escape(body[k + 1]))
                    k += 2
                    continue
                parts.append("\\" + ch if ch in "\\^[]" else ch)
                k += 1
            out.append(("[^/" if negate else "[") + "".join(parts) + "]")
            i = j
        elif c == "\\" and i + 1 < n:
            i += 1
            out.append(re.escape(pattern[i]))
        else:
            out.append(re.escape(c))
        i += 1
    return "".join(out)


def parse(text: str, base: str = "") -> list[Rule]:
    """Rules of an ignore file in folder ``base`` ("" for the shared root)."""
    rules = []
    prefix = re.escape(base + "/") if base else ""
    for line in text.splitlines():
        if not line or line.startswith("#"):
            continue
        end = len(line)  # trailing spaces are ignored unless escaped with "\"
        while end and line[end - 1] == " " and not (end > 1 and line[end - 2] == "\\"):
            end -= 1
        line = line[:end]
        negate = line.startswith("!")
        if negate:
            line = line[1:]
        dir_only = line.endswith("/")
        line = line.rstrip("/")
        if not line:
            continue
        anchored = "/" in line  # "a/b" and "/a" are relative to the file's folder
        body = _translate(line.lstrip("/"))
        regex = "^" + prefix + ("" if anchored else "(?:.*/)?") + body + "$"
        try:
            rules.append(Rule(regex, negate, dir_only))
        except re.error:
            continue
    return rules


DEFAULT_RULES = tuple(parse("\n".join(DEFAULT_PATTERNS)))


def matches(rules, rel: str, is_dir: bool) -> bool:
    """True if ``rel`` itself is ignored (callers skip the contents of ignored folders)."""
    for rule in reversed(rules):
        if rule.dir_only and not is_dir:
            continue
        if rule.regex.match(rel):
            return not rule.negate
    return False
