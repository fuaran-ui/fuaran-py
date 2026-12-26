"""Upper and lower case from the reference's fixed table, one character to one character.

The table, ``unicode/case-mapping.json``, is a byte-for-byte copy of the one the reference
released: the simple mappings of one named Unicode version, each pair a code point and the one it
maps to. A code point in no pair maps to itself, half a surrogate pair included. No answer depends on
a neighbour, a locale or this interpreter's Unicode data, so ``str.upper`` and ``str.lower`` are not
asked. ``unicode/pin.json`` beside it gives its checksum. Made from Unicode data; see NOTICE.
"""

from __future__ import annotations

import json
import re
from functools import cache
from importlib.resources import files

#: A pair a text holds as its two halves, as one joined from two cut texts does.
_SPLIT_PAIR = re.compile("[\ud800-\udbff][\udc00-\udfff]")


@cache
def _table() -> dict[str, dict[int, int]]:
    text = files(__package__).joinpath("unicode", "case-mapping.json").read_text(encoding="utf-8")
    table = json.loads(text)
    return {fn: dict(table[fn]) for fn in ("upper", "lower")}


def change_case(fn: str, text: str) -> str:
    """``text`` with each character moved as the table's ``fn``, ``upper`` or ``lower``, moves it."""
    if not text.isascii() and _SPLIT_PAIR.search(text):
        text = text.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "surrogatepass")
    return text.translate(_table()[fn])
