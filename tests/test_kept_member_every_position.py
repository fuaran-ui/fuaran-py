"""Every position of the corpus's node fixtures keeps an undeclared member (WIRE_FORMAT §15.8; Phase 2910).

Section 15.8 (ruled 2026-11-28, widened 2026-11-29) keeps a member an object's shape does not declare, on re-encode,
at every object a host decodes against a closed table: the node envelope, every kind, record and union case, and the
objects this host's own codec decodes against one though ``idl.json`` types them ``hosted`` - the ``Static`` option,
source and suggestion rows, a ``Range`` or ``DateTimeRange`` value, a ``Binding`` case wherever it sits.

For every object of every ``nodes/`` fixture, one undeclared member is placed on it:

* **A** - the fixture as it stands, with the member on that object;
* **B** - the object reduced to its minimal form (``{}``, or its ``$type`` alone) with the member on it, where the
  reduced document still decodes (the control) and the object is not the root.

Each such document decodes and re-encodes holding the member exactly once. The exceptions are section 15.8's own,
each named below, and no other:

* :data:`HOSTED_SLOT` - the column codec's slot (§15.8 "A hosted slot keeps its owner's rule", §3.6.26): a
  ``Transform`` binding whole, and an ``Expr`` binding's ``expr``. Not probed.
* :data:`PRINT_ARM` - an enumerated refusal stays a refusal (§15.8, §3.6.14): the ``Print`` action takes no member.
* :data:`OPEN_MAP` - not a position at all: §15.8's scope is the objects decoded against a CLOSED table, and an open
  map has none; a member placed on one is a map entry, judged at the map's entry type (``TonedPill``'s ``map``).

Any other refusal is a failure too: the default decoder never refuses an undeclared member (§15.8 "Gates").
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Iterator
from typing import Any

import pytest

from _corpus import CORPUS_ROOT
from fuaran_ui import decode_node, encode_node
from fuaran_ui.result import DecodeError, Ok
from fuaran_ui.schema import generated as _g

PROBE = "zzProbe"
_PROBE_BYTES = f'"{PROBE}":1'

HOSTED_SLOT = "the hosted slot: a Transform binding whole, an Expr binding's expr (15.8, 3.6.26)"
PRINT_ARM = "an enumerated refusal: the Print action takes no member (15.8, 3.6.14)"
OPEN_MAP = "not a position: an open map's member is an entry, judged at its entry type (15.8 scope)"

_NODES = CORPUS_ROOT / "nodes"
_FIXTURES = sorted(p.name for p in _NODES.glob("*.json")) if _NODES.is_dir() else []

#: Path step: a member name or an array index.
Step = str | int


def _objects(value: Any, path: tuple[Step, ...] = ()) -> Iterator[tuple[Step, ...]]:
    """The path of every JSON object in ``value``, the root first, in document order."""
    if isinstance(value, dict):
        yield path
        for key, child in value.items():
            yield from _objects(child, (*path, key))
    elif isinstance(value, list):
        for i, child in enumerate(value):
            yield from _objects(child, (*path, i))


def _at(doc: Any, path: tuple[Step, ...]) -> Any:
    for step in path:
        doc = doc[step]
    return doc


def _replacing(doc: Any, path: tuple[Step, ...], f: Any) -> Any:
    if not path:
        return f(doc)
    copy: Any = dict(doc) if isinstance(doc, dict) else list(doc)
    copy[path[0]] = _replacing(doc[path[0]], path[1:], f)
    return copy


def _with_probe(obj: dict[str, Any]) -> dict[str, Any]:
    return {**obj, PROBE: 1}


def _minimal(obj: dict[str, Any]) -> dict[str, Any]:
    return {"$type": obj["$type"]} if isinstance(obj.get("$type"), str) else {}


def _text(doc: Any) -> str:
    return json.dumps(doc, ensure_ascii=False, separators=(",", ":"))


def _in_hosted_slot(doc: Any, path: tuple[Step, ...]) -> bool:
    """Whether the object at ``path`` is, or lies inside, the column codec's slot (:data:`HOSTED_SLOT`)."""
    for n in range(len(path) + 1):
        here = _at(doc, path[:n])
        if not isinstance(here, dict):
            continue
        if here.get("$type") == "Transform":
            return True
        if here.get("$type") == "Expr" and n < len(path) and path[n] == "expr":
            return True
    return False


def _member_types(tag: str) -> list[dict[str, _g.T]]:
    """Every generated field table of an object shape whose ``$type`` is ``tag`` (a kind, a union case)."""
    tables = [cases[tag] for cases in _g.UNION_CASE_FIELDS.values() if tag in cases]
    if tag in _g.KIND_FIELDS:
        tables.append(_g.KIND_FIELDS[tag])
    return [{f.name: f.type for f in fields} for fields in tables]


def _is_open_map(doc: Any, path: tuple[Step, ...]) -> bool:
    """Whether the object at ``path`` is the value of a member every table of its owner types ``map``."""
    if not path or not isinstance(path[-1], str):
        return False
    owner = _at(doc, path[:-1])
    tag = owner.get("$type") if isinstance(owner, dict) else None
    tables = _member_types(tag) if isinstance(tag, str) else []
    types = [t.get(path[-1]) for t in tables]
    return bool(types) and all(t is not None and t.kind == "map" for t in types)


def _refusal_exception(doc: Any, path: tuple[Step, ...], error: DecodeError) -> str | None:
    """The 15.8 exception a refusal of the probed document is, or ``None`` when it is none of them."""
    if error.path.endswith(f".{PROBE}"):
        obj = _at(doc, path)
        if obj.get("$type") == "Print":
            return PRINT_ARM
        if _is_open_map(doc, path):
            return OPEN_MAP
    return None


def _round_trip(text: str) -> str | DecodeError:
    result = decode_node(text)
    if not isinstance(result, Ok):
        return result.error  # type: ignore[union-attr,no-any-return]
    return encode_node(result.value)


def _decodes(text: str) -> bool:
    return isinstance(decode_node(text), Ok)


def probe_fixture(raw: str) -> tuple[list[str], Counter[str]]:
    """Probe every object of one node fixture: the positions that drop or refuse outside 15.8, and what was met."""
    doc = json.loads(raw)
    failures: list[str] = []
    met: Counter[str] = Counter()
    for path in _objects(doc):
        if _in_hosted_slot(doc, path):
            met[HOSTED_SLOT] += 1
            continue
        where = "$" + "".join(f"[{s}]" if isinstance(s, int) else f".{s}" for s in path)
        variants = [("A", _replacing(doc, path, _with_probe))]
        if path and _decodes(_text(_replacing(doc, path, _minimal))):
            variants.append(("B", _replacing(doc, path, lambda o: _with_probe(_minimal(o)))))
        for variant, probed in variants:
            met["checked"] += 1
            out = _round_trip(_text(probed))
            if isinstance(out, DecodeError):
                exception = _refusal_exception(probed, path, out)
                if exception is None:
                    failures.append(f"{variant} {where}: refused {out.code} at {out.path}: {out.message}")
                else:
                    met[exception] += 1
            elif out.count(_PROBE_BYTES) != 1:
                failures.append(f"{variant} {where}: the member is written {out.count(_PROBE_BYTES)} times")
    return failures, met


corpus_required = pytest.mark.skipif(not _FIXTURES, reason=f"no node fixtures under {_NODES}")


@corpus_required
@pytest.mark.parametrize("fixture", _FIXTURES)
def test_every_position_keeps_an_undeclared_member(fixture: str) -> None:
    raw = (_NODES / fixture).read_text(encoding="utf-8").rstrip("\n")
    failures, met = probe_fixture(raw)
    assert not failures, f"{fixture}: an undeclared member is not kept outside the 15.8 exceptions:\n" + "\n".join(
        failures
    )


@corpus_required
def test_each_named_exception_is_one_the_corpus_exercises() -> None:
    """Every exception this file names is met in the corpus, so none of them stands unexercised; and the probe
    reaches enough of the corpus to mean something."""
    met: Counter[str] = Counter()
    for fixture in _FIXTURES:
        doc = json.loads((_NODES / fixture).read_text(encoding="utf-8"))
        for path in _objects(doc):
            if _in_hosted_slot(doc, path):
                met[HOSTED_SLOT] += 1
                continue
            met["positions"] += 1
            if _at(doc, path).get("$type") == "Print":
                met[PRINT_ARM] += 1
            if _is_open_map(doc, path):
                met[OPEN_MAP] += 1
    assert met["positions"] >= 3000, f"only {met['positions']} positions outside the hosted slot"
    for exception in (HOSTED_SLOT, PRINT_ARM, OPEN_MAP):
        assert met[exception] > 0, f"the corpus no longer exercises: {exception}"
