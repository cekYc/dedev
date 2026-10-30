import random

from dedev.merge import diff_size, has_conflict_markers, matching_blocks, merge3


def L(*lines, eol="\n", final=True):
    text = eol.join(lines)
    if final and lines:
        text += eol
    return text.encode()


BASE = L("def a():", "    return 1", "", "def b():", "    return 2", "", "def c():", "    return 3")


def test_trivial_cases():
    assert merge3(BASE, BASE, BASE).content == BASE
    ours = BASE.replace(b"return 1", b"return 10")
    assert merge3(BASE, ours, BASE).content == ours
    assert merge3(BASE, BASE, ours).content == ours
    assert merge3(BASE, ours, ours).content == ours


def test_independent_changes_merge_cleanly():
    ours = BASE.replace(b"return 1", b"return 10")
    theirs = BASE.replace(b"return 3", b"return 30")
    res = merge3(BASE, ours, theirs)
    assert res.conflicts == 0
    assert res.content == BASE.replace(b"return 1", b"return 10").replace(b"return 3", b"return 30")


def test_insertions_in_different_places():
    ours = BASE.replace(b"def b():", b"# yorum\ndef b():")
    theirs = BASE + b"\ndef d():\n    return 4\n"
    res = merge3(BASE, ours, theirs)
    assert res.conflicts == 0
    assert res.content == ours + b"\ndef d():\n    return 4\n"


def test_adjacent_line_changes_are_merged():
    base = L("x = 1", "y = 2", "z = 3")
    ours = L("x = 10", "y = 2", "z = 3")
    theirs = L("x = 1", "y = 20", "z = 3")
    res = merge3(base, ours, theirs)
    assert res.conflicts == 0
    assert res.content == L("x = 10", "y = 20", "z = 3")


def test_insert_next_to_modified_line():
    base = L("a", "b", "c")
    ours = L("a", "yeni", "b", "c")
    theirs = L("a", "B", "c")
    res = merge3(base, ours, theirs)
    assert res.conflicts == 0
    assert res.content == L("a", "yeni", "B", "c")


def test_same_line_changed_differently_conflicts():
    base = L("a", "b", "c")
    ours = L("a", "ours", "c")
    theirs = L("a", "theirs", "c")
    res = merge3(base, ours, theirs, "eray", "melih")
    assert res.conflicts == 1
    assert res.content == L("a", "<<<<<<< eray", "ours", "=======", "theirs", ">>>>>>> melih", "c")
    assert has_conflict_markers(res.content)


def test_two_inserts_at_same_point_conflict():
    base = L("a", "c")
    ours = L("a", "b1", "c")
    theirs = L("a", "b2", "c")
    res = merge3(base, ours, theirs)
    assert res.conflicts == 1
    assert b"b1" in res.content and b"b2" in res.content


def test_identical_insert_is_kept_once():
    base = L("a", "c")
    both = L("a", "b", "c")
    ours = L("a", "b", "c", "d")
    res = merge3(base, ours, both)
    assert res.conflicts == 0
    assert res.content == ours


def test_conflict_trims_common_lines():
    base = L("x")
    ours = L("p", "q", "s")
    theirs = L("p", "r", "s")
    res = merge3(base, ours, theirs, "o", "t")
    assert res.conflicts == 1
    assert res.content == L("p", "<<<<<<< o", "q", "=======", "r", ">>>>>>> t", "s")


def test_delete_vs_modify_conflicts():
    base = L("a", "b", "c", "d")
    ours = L("a", "d")
    theirs = L("a", "b", "C", "d")
    res = merge3(base, ours, theirs)
    assert res.conflicts == 1


def test_delete_on_one_side_unchanged_other():
    base = L("a", "b", "c", "d")
    ours = L("a", "d")
    theirs = L("a", "b", "c", "d", "e")
    res = merge3(base, ours, theirs)
    assert res.conflicts == 0
    assert res.content == L("a", "d", "e")


def test_crlf_preserved():
    base = L("a", "b", "c", eol="\r\n")
    ours = L("a", "B", "c", eol="\r\n")
    theirs = L("a", "b", "c", "d", eol="\r\n")
    res = merge3(base, ours, theirs)
    assert res.content == L("a", "B", "c", "d", eol="\r\n")


def test_line_ending_mismatch_uses_ours_style():
    base = L("a", "b", "c", eol="\r\n")
    ours = L("a", "B", "c", eol="\r\n")
    theirs = L("a", "b", "c", "d", eol="\n")
    res = merge3(base, ours, theirs)
    assert res.conflicts == 0
    assert res.content == L("a", "B", "c", "d", eol="\r\n")


def test_missing_final_newline():
    base = L("a", "b", final=False)
    ours = L("a", "b", "c", final=False)
    theirs = L("x", "a", "b", final=False)
    res = merge3(base, ours, theirs)
    assert res.conflicts == 0
    assert res.content == L("x", "a", "b", "c", final=False)


def test_conflict_at_end_without_newline():
    base = L("a", "b", final=False)
    ours = L("a", "b1", final=False)
    theirs = L("a", "b2", final=False)
    res = merge3(base, ours, theirs, "o", "t")
    assert res.conflicts == 1
    assert res.content == L("a", "<<<<<<< o", "b1", "=======", "b2", ">>>>>>> t")


def test_empty_base():
    res = merge3(b"", b"a\n", b"b\n")
    assert res.conflicts == 1
    res = merge3(b"", b"a\n", b"")
    assert res.content == b"a\n"


def test_utf8_and_turkish_labels():
    base = "ş = 1\nğ = 2\n".encode()
    ours = "ş = 10\nğ = 2\n".encode()
    theirs = "ş = 100\nğ = 2\n".encode()
    res = merge3(base, ours, theirs, "çağrı", "ömer")
    assert res.conflicts == 1
    assert "<<<<<<< çağrı".encode() in res.content
    assert ">>>>>>> ömer".encode() in res.content


def test_has_conflict_markers():
    assert not has_conflict_markers(b"a\n=======\nb\n")
    assert not has_conflict_markers(b"<<<<<<< x\na\n")
    assert has_conflict_markers(b"<<<<<<< x\na\n=======\nb\n>>>>>>> y\n")
    assert has_conflict_markers(b"<<<<<<< x\r\na\r\n=======\r\nb\r\n>>>>>>> y\r\n")


def test_diff_size():
    assert diff_size(b"a\nb\n", b"a\nb\n") == 0
    assert diff_size(b"a\nb\n", b"a\nc\n") == 2
    assert diff_size(b"a\n", b"a\nb\nc\n") == 2


def test_matching_blocks_prefix_suffix():
    a = [b"x", b"x"]
    b = [b"x"]
    blocks = matching_blocks(a, b)
    assert blocks[-1] == (2, 1, 0)
    assert sum(s for _, _, s in blocks) == 1


def _apply_random_edits(rng, lines, region, tag):
    """Edit only inside region (start, end) so two sides never overlap."""
    start, end = region
    out = list(lines)
    for _ in range(rng.randint(1, 3)):
        i = rng.randint(start, max(start, end - 1))
        op = rng.choice(["mod", "ins", "del"])
        if op == "mod" and i < len(out):
            out[i] = f"{tag}{rng.random()}\n".encode()
        elif op == "ins":
            out.insert(i, f"{tag}-new{rng.random()}\n".encode())
            end += 1
        elif op == "del" and i < len(out) and end - start > 1:
            del out[i]
            end -= 1
    return out


def test_randomized_disjoint_edits_never_conflict():
    rng = random.Random(1234)
    for _ in range(300):
        n = rng.randint(10, 60)
        base_lines = [f"line {i}\n".encode() for i in range(n)]
        cut = rng.randint(4, n - 4)
        # leave two untouched lines between the halves
        ours = _apply_random_edits(rng, base_lines, (0, cut - 2), "o")
        theirs = base_lines[:cut] + _apply_random_edits(rng, base_lines[cut:], (2, n - cut), "t")
        res = merge3(b"".join(base_lines), b"".join(ours), b"".join(theirs))
        assert res.conflicts == 0
        merged = res.content.splitlines(keepends=True)
        expected = ours[:len(ours) - (n - cut)] + theirs[cut:]
        assert merged == expected
