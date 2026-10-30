"""Three-way, line based merge of text files.

Works on raw bytes so any ASCII compatible encoding (UTF-8, cp1254, ...) is
merged without decoding. The sync-region algorithm follows the classic diff3
approach (as in bzr/Mercurial's merge3); on top of that, edits that only touch
neighbouring (non-overlapping) lines are merged automatically instead of being
reported as conflicts.
"""
from __future__ import annotations

from dataclasses import dataclass
from difflib import SequenceMatcher

START_MARKER = b"<<<<<<<"
SEP_MARKER = b"======="
END_MARKER = b">>>>>>>"


@dataclass
class MergeResult:
    content: bytes
    conflicts: int


def split_lines(data: bytes) -> list[bytes]:
    return data.splitlines(keepends=True)


def matching_blocks(a: list, b: list) -> list[tuple[int, int, int]]:
    """SequenceMatcher.get_matching_blocks() with common prefix/suffix trimmed.

    Trimming keeps typical (local) edits fast even for large files and gives
    more natural alignments. The list ends with the (len(a), len(b), 0) sentinel.
    """
    n, m = len(a), len(b)
    limit = min(n, m)
    pre = 0
    while pre < limit and a[pre] == b[pre]:
        pre += 1
    suf = 0
    while suf < limit - pre and a[n - 1 - suf] == b[m - 1 - suf]:
        suf += 1
    blocks = []
    if pre:
        blocks.append((0, 0, pre))
    mid_a, mid_b = a[pre:n - suf], b[pre:m - suf]
    if mid_a and mid_b:
        matcher = SequenceMatcher(None, mid_a, mid_b, autojunk=False)
        for i, j, size in matcher.get_matching_blocks():
            if size:
                blocks.append((i + pre, j + pre, size))
    if suf:
        blocks.append((n - suf, m - suf, suf))
    blocks.append((n, m, 0))
    return blocks


def diff_size(a: bytes, b: bytes) -> int:
    """Number of inserted + deleted lines needed to turn ``a`` into ``b``."""
    if a == b:
        return 0
    la, lb = split_lines(a), split_lines(b)
    matched = sum(size for _, _, size in matching_blocks(la, lb))
    return (len(la) - matched) + (len(lb) - matched)


def changed_ranges(old: bytes, new: bytes, limit: int = 50) -> list[list[int]]:
    """Lines of ``new`` that differ from ``old`` as [first, last] (0-based, inclusive).

    A pure deletion marks the line that now stands where the removed ones were.
    """
    a, b = split_lines(old), split_lines(new)
    ranges: list[list[int]] = []
    i = j = 0
    for ai, bj, size in matching_blocks(a, b):
        if bj > j:
            ranges.append([j, bj - 1])
        elif ai > i and b:
            line = min(j, len(b) - 1)
            ranges.append([line, line])
        if len(ranges) >= limit:
            break
        i, j = ai + size, bj + size
    return ranges


def has_conflict_markers(data: bytes) -> bool:
    started = separated = False
    for line in data.splitlines():
        if line.startswith(START_MARKER):
            started, separated = True, False
        elif started and line.rstrip() == SEP_MARKER:
            separated = True
        elif separated and line.startswith(END_MARKER):
            return True
    return False


def _eol_of(data: bytes) -> bytes | None:
    crlf = data.count(b"\r\n")
    lf = data.count(b"\n") - crlf
    if not crlf and not lf:
        return None
    return b"\r\n" if crlf > lf else b"\n"


def _convert_eol(data: bytes, eol: bytes) -> bytes:
    data = data.replace(b"\r\n", b"\n")
    return data.replace(b"\n", eol) if eol != b"\n" else data


def _sync_regions(base, a, b):
    """Regions where base, a and b all agree: (zstart, zend, astart, aend, bstart, bend)."""
    am = matching_blocks(base, a)
    bm = matching_blocks(base, b)
    ia = ib = 0
    regions = []
    while ia < len(am) and ib < len(bm):
        abase, amatch, alen = am[ia]
        bbase, bmatch, blen = bm[ib]
        start = max(abase, bbase)
        end = min(abase + alen, bbase + blen)
        if start < end:
            asub = amatch + (start - abase)
            bsub = bmatch + (start - bbase)
            length = end - start
            regions.append((start, end, asub, asub + length, bsub, bsub + length))
        if abase + alen < bbase + blen:
            ia += 1
        else:
            ib += 1
    regions.append((len(base), len(base), len(a), len(a), len(b), len(b)))
    return regions


def _merge_regions(base, a, b):
    iz = ia = ib = 0
    for zmatch, zend, amatch, aend, bmatch, bend in _sync_regions(base, a, b):
        if amatch > ia or bmatch > ib:
            a_part, b_part, z_part = a[ia:amatch], b[ib:bmatch], base[iz:zmatch]
            if a_part == b_part:
                yield "a", ia, amatch
            elif a_part == z_part:
                yield "b", ib, bmatch
            elif b_part == z_part:
                yield "a", ia, amatch
            else:
                yield "conflict", iz, zmatch, ia, amatch, ib, bmatch
        ia, ib, iz = amatch, bmatch, zmatch
        if zend > zmatch:
            yield "base", zmatch, zend
            iz, ia, ib = zend, aend, bend


def _edits(base, other):
    """Edits turning ``base`` into ``other`` as (start, end, replacement_lines)."""
    edits = []
    i = j = 0
    for bi, oj, size in matching_blocks(base, other):
        if bi > i or oj > j:
            edits.append((i, bi, tuple(other[j:oj])))
        i, j = bi + size, oj + size
    return edits


def _clash(a1, a2, b1, b2) -> bool:
    if a1 == a2 and b1 == b2:  # two insertions at the same point
        return a1 == b1
    if a1 == a2:
        return b1 < a1 < b2
    if b1 == b2:
        return a1 < b1 < a2
    return a1 < b2 and b1 < a2


def _resolve(base, a, b):
    """Merge a conflict region if the two sides changed different lines."""
    ea, eb = _edits(base, a), _edits(base, b)
    for edit_a in ea:
        for edit_b in eb:
            if edit_a != edit_b and _clash(edit_a[0], edit_a[1], edit_b[0], edit_b[1]):
                return None
    out, pos = [], 0
    for start, end, lines in sorted(set(ea) | set(eb), key=lambda e: (e[0], e[1])):
        out.extend(base[pos:start])
        out.extend(lines)
        pos = end
    out.extend(base[pos:])
    return out


def _terminated(lines, eol):
    if lines and not lines[-1].endswith((b"\n", b"\r")):
        return lines[:-1] + [lines[-1] + eol]
    return lines


def merge3(base: bytes, ours: bytes, theirs: bytes,
           ours_label: str = "senin", theirs_label: str = "gelen") -> MergeResult:
    """Merge ``ours`` and ``theirs``, both derived from ``base``.

    Conflicting hunks are written with git style markers so editors such as
    VS Code can offer "Accept Current / Incoming" buttons.
    """
    if ours == theirs or base == theirs:
        return MergeResult(ours, 0)
    if base == ours:
        return MergeResult(theirs, 0)

    eol = _eol_of(ours) or _eol_of(theirs) or _eol_of(base) or b"\n"
    if (_eol_of(theirs) or eol) != eol:
        theirs = _convert_eol(theirs, eol)
    if (_eol_of(base) or eol) != eol:
        base = _convert_eol(base, eol)

    z, a, b = split_lines(base), split_lines(ours), split_lines(theirs)
    out: list[bytes] = []
    conflicts = 0
    for region in _merge_regions(z, a, b):
        kind = region[0]
        if kind == "base":
            out.extend(z[region[1]:region[2]])
        elif kind == "a":
            out.extend(a[region[1]:region[2]])
        elif kind == "b":
            out.extend(b[region[1]:region[2]])
        else:
            _, z1, z2, a1, a2, b1, b2 = region
            za, ra, rb = z[z1:z2], a[a1:a2], b[b1:b2]
            resolved = _resolve(za, ra, rb)
            if resolved is not None:
                out.extend(resolved)
                continue
            pre = 0
            while pre < len(ra) and pre < len(rb) and ra[pre] == rb[pre]:
                pre += 1
            suf = 0
            while (suf < len(ra) - pre and suf < len(rb) - pre
                   and ra[-1 - suf] == rb[-1 - suf]):
                suf += 1
            conflicts += 1
            out.extend(ra[:pre])
            out.append(START_MARKER + b" " + ours_label.encode("utf-8") + eol)
            out.extend(_terminated(ra[pre:len(ra) - suf], eol))
            out.append(SEP_MARKER + eol)
            out.extend(_terminated(rb[pre:len(rb) - suf], eol))
            out.append(END_MARKER + b" " + theirs_label.encode("utf-8") + eol)
            out.extend(ra[len(ra) - suf:])
    return MergeResult(b"".join(out), conflicts)
