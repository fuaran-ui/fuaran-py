"""``upper`` and ``lower`` answer from the reference's own case table (Phase 3269)."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

import pytest

from fuaran_ui._core.dataframe import evaluate, text_case
from fuaran_ui.dataframe import ApplyFn, Column, Derive, Lit, Table, cell_int, cell_str, eval_pipeline

#: The checksum of the table the reference released.
RELEASED = "1dc465368b67be29ee2fc0388d1376e065c06d3e96bd6a6002cbee053a1dca79"

CORE = Path(evaluate.__file__).parent
ASCII = "".join(map(chr, range(0x80)))


def _apply(fn: str, text: str) -> object:
    table = Table([("k", "int")], [Column("k", "int", [cell_int(1)])])
    result = eval_pipeline([Derive("o", ApplyFn(fn, [Lit(cell_str(text))]))], table)
    assert result.ok, result
    return result.value.columns[1].cells[0].value


def test_the_table_is_the_released_one() -> None:
    copy = (CORE / "unicode" / "case-mapping.json").read_bytes()
    assert hashlib.sha256(copy).hexdigest() == RELEASED, "take the released file, never edit the copy"
    pin = json.loads((CORE / "unicode" / "pin.json").read_text(encoding="utf-8"))
    assert pin["files"] == [{"file": "case-mapping.json", "sha256": RELEASED}]


@pytest.mark.parametrize(
    ("text", "upper", "lower"),
    [
        ("", "", ""),
        (
            ASCII,
            re.sub("[a-z]", lambda m: chr(ord(m[0]) - 32), ASCII),
            re.sub("[A-Z]", lambda m: chr(ord(m[0]) + 32), ASCII),
        ),
        ("stra\u00dfe", "STRA\u00dfE", "stra\u00dfe"),  # no second character
        ("\ufb01", "\ufb01", "\ufb01"),  # the ligature fi
        ("\u0130I", "\u0130I", "ii"),  # I with a dot above
        ("\u0131i", "II", "\u0131i"),  # the dotless i
        ("\u039f\u03a3", "\u039f\u03a3", "\u03bf\u03c3"),  # a last sigma is as any other
        ("\u03c2", "\u03a3", "\u03c2"),  # the final form
        ("\u01c5", "\u01c4", "\u01c6"),  # a title-case letter
        ("\u0264\U00010d70", "\ua7cb\U00010d50", "\u0264\U00010d70"),  # letters Unicode 16 paired
        ("\ua7cf\U00016ebb", "\ua7cf\U00016ebb", "\ua7cf\U00016ebb"),  # lower-case letters Unicode 17 added
        ("\ua7ce\U00016ea0", "\ua7ce\U00016ea0", "\ua7ce\U00016ea0"),  # and their capitals
        ("a\U00010428b", "A\U00010400B", "a\U00010428b"),  # above U+FFFF
        ("A\U00010400B", "A\U00010400B", "a\U00010428b"),  # and back
        ("a\ud801b\udc28", "A\ud801B\udc28", "a\ud801b\udc28"),  # halves that stand alone
        ("\udc28\ud801\U00010428", "\udc28\ud801\U00010400", "\udc28\ud801\U00010428"),  # beside a whole pair
        ("\ud801\udc28", "\U00010400", "\U00010428"),  # two halves that meet are one character
    ],
    ids=ascii,
)
def test_each_character_maps_by_the_table(text: str, upper: str, lower: str) -> None:
    assert _apply("upper", text) == upper
    assert _apply("lower", text) == lower


def test_a_change_of_case_keeps_the_length() -> None:
    """A character and the one it maps to count the same UTF-16 units, so ``length`` does not move."""
    for fn in ("upper", "lower"):
        moved = text_case._table()[fn]
        assert len(moved) > 1000
        assert [c for c, to in moved.items() if (c > 0xFFFF) != (to > 0xFFFF)] == []


def test_no_library_changes_the_case_of_text() -> None:
    """The two calls that remain spell an operator's or a function's name; a third capitalises one in a refusal."""
    library = re.compile(r"\.(?:upper|lower|casefold|title|swapcase|capitalize)\(")
    found = [
        match[0]
        for path in sorted(CORE.glob("*.py"))
        for match in re.finditer(r"[\w.]*" + library.pattern, path.read_text(encoding="utf-8"))
    ]
    assert found == ["fn.capitalize(", "e.op.lower(", "e.fn.lower("]
