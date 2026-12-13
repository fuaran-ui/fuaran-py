"""Kept members beyond the corpus vectors (WIRE_FORMAT §15.8, D45; Phase 2884).

The ``kept-member`` family pins a handful of positions. These tests hold every OTHER position the declared-member
table names, over the whole node corpus:

* **Census** — no node, op or lenient fixture decodes to a tree that keeps anything. A member a decoder reads under a
  spelling its shape does not declare (an alias, a retired name, a closure slot) would look undeclared and be kept,
  writing a second copy of it; this is the test that finds such a member.
* **Seeding** — every object of every canonical node fixture at a position the table describes (the node envelope, a
  kind, a record, a union case, an entry of a map-typed member), given one undeclared member, re-encodes to the
  fixture's own bytes with that member at its ordinal place; given a member whose value holds a ``null``, re-encodes
  to the fixture's bytes unchanged. Ops likewise.
* **No gate a kept member passes** — a kept ``Mount`` object is never decoded as a node, so the renderer, the
  enumeration of nodes and the validator never meet it, where the same ``Mount`` declared as a child is a node.
* **The typed builder layer cannot produce a kept member** — a sample of the authoring surface encodes nothing the
  table does not declare.
"""

from __future__ import annotations

import copy
import json
from collections.abc import Iterator
from typing import Any

import pytest

from _corpus import CORPUS_ROOT, corpus_required, fixtures_of
from fuaran_ui import decode_node, encode_node
from fuaran_ui.canonical import encode_value
from fuaran_ui.model import Arr, Node, Obj, Value, from_json
from fuaran_ui.ops import apply, decode_op, encode_op
from fuaran_ui.result import Ok
from fuaran_ui.schema import decode as _d
from fuaran_ui.schema import generated as _g

_NODE_FIXTURES = fixtures_of("node-round-trip")
_OP_FIXTURES = fixtures_of("op-round-trip")
_LENIENT_FIXTURES = [fx for fx in fixtures_of("lenient-accept") if fx.get("decoder", "node") in ("node", "op")]

_SEED = "zzzKept"

type Step = str | int


def _read(rel: str) -> str:
    return (CORPUS_ROOT / rel).read_text(encoding="utf-8")


def _nodes_in(value: Value) -> Iterator[Node]:
    """Every node a decoded value holds, itself included, at any depth."""
    if isinstance(value, Node):
        yield value
        yield from _nodes_in(value.kind)
        for extra in value.extras.values():
            yield from _nodes_in(extra)
    elif isinstance(value, Obj):
        for item in value.fields.values():
            yield from _nodes_in(item)
    elif isinstance(value, Arr):
        for item in value.items:
            yield from _nodes_in(item)


def _kept_anywhere(value: Value) -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []
    if isinstance(value, Obj) and value.tag in _g.OP_FIELDS:
        found += [("<op>", p) for p in _d.op_kept_member_paths(value)]
    for node in _nodes_in(value):
        found += [(node.id, p) for p in _d.kept_member_paths(node)]
    return found


@corpus_required
@pytest.mark.parametrize("fixture", _NODE_FIXTURES + _OP_FIXTURES + _LENIENT_FIXTURES, ids=lambda fx: fx["id"])
def test_no_corpus_fixture_keeps_a_declared_member(fixture: dict[str, Any]) -> None:
    text = _read(fixture["inputFile"])
    result = decode_op(text) if fixture.get("decoder") == "op" else decode_node(text)
    assert isinstance(result, Ok), f"{fixture['id']}: {result.error}"  # type: ignore[union-attr]
    assert _kept_anywhere(result.value) == []


# ── The positions the declared-member table describes, in a raw document ─────────────────────────


def _object_positions(raw: object, t: _g.T, at: tuple[Step, ...], out: list[tuple[Step, ...]]) -> None:
    if t.kind == "hosted" and t.wire_type is not None:
        t = t.wire_type
    if t.kind == "node":
        if isinstance(raw, dict):
            out.append(at)
            _members(raw, _d._ENVELOPE_TYPES, at, out)
        return
    if t.kind == "list":
        if isinstance(raw, list) and t.of is not None:
            for i, item in enumerate(raw):
                _object_positions(item, t.of, (*at, i), out)
        return
    if not isinstance(raw, dict):
        return
    if t.kind == "map":
        if t.of is not None:
            for key, item in raw.items():
                _object_positions(item, t.of, (*at, key), out)
        return
    tag = raw.get("$type")
    table: dict[str, _g.T] | None = None
    if t.kind == "kind":
        table = _d._KIND_TYPES.get(tag) if isinstance(tag, str) else None
    elif t.kind == "op":
        table = _d._OP_TYPES.get(tag) if isinstance(tag, str) else None
    elif t.kind == "record" and t.name is not None:
        table = _d._RECORD_TYPES.get(t.name)
    elif t.kind == "union" and t.name is not None and isinstance(tag, str):
        table = _d._CASE_TYPES.get(t.name, {}).get(tag)
    if table is None:
        return
    # The Print arm refuses ANY member beside `$type` (§3.6.14): an enumerated refusal, which the
    # family's reject section pins, never a position that keeps.
    if not (t.kind == "union" and t.name == "Action" and tag == "Print"):
        out.append(at)
    _members(raw, table, at, out)


def _members(raw: dict, table: dict[str, _g.T], at: tuple[Step, ...], out: list[tuple[Step, ...]]) -> None:
    for key, item in raw.items():
        member_type = table.get(key)
        if member_type is not None and key != "id":
            _object_positions(item, member_type, (*at, key), out)


def _at(doc: Any, at: tuple[Step, ...]) -> dict:
    for step in at:
        doc = doc[step]
    return doc


def _seeded(doc: Any, at: tuple[Step, ...], value: object) -> Any:
    out = copy.deepcopy(doc)
    _at(out, at)[_SEED] = value
    return out


def _path(at: tuple[Step, ...]) -> str:
    return "$" + "".join(f"[{s}]" if isinstance(s, int) else f".{s}" for s in at)


def _seeding_cases(fixtures: list[dict[str, Any]], root: _g.T) -> list[tuple[str, str, tuple[Step, ...]]]:
    cases: list[tuple[str, str, tuple[Step, ...]]] = []
    for fx in fixtures:
        doc = json.loads(_read(fx["inputFile"]))
        positions: list[tuple[Step, ...]] = []
        _object_positions(doc, root, (), positions)
        cases += [(fx["id"], fx["inputFile"], at) for at in positions]
    return cases


_NODE_SEEDS = _seeding_cases(_NODE_FIXTURES, _g.T("node")) if _NODE_FIXTURES else []
_OP_SEEDS = _seeding_cases(_OP_FIXTURES, _g.T("op")) if _OP_FIXTURES else []


def _failures(seeds: list[tuple[str, str, tuple[Step, ...]]], decode: Any, encode: Any) -> list[str]:
    failures: list[str] = []
    for fixture_id, rel, at in seeds:
        doc = json.loads(_read(rel))
        original = encode_value(from_json(doc))
        expected = encode_value(from_json(_seeded(doc, at, {"b": [1, True], "a": "x"})))
        for value, want in (({"b": [1, True], "a": "x"}, expected), ([1, {"q": None}], original)):
            result = decode(json.dumps(_seeded(doc, at, value)))
            if not isinstance(result, Ok):
                failures.append(f"{fixture_id} {_path(at)}: refused {result.error}")
                break
            got = encode(result.value)
            if got != want:
                failures.append(f"{fixture_id} {_path(at)}: {'kept null' if want is original else 'dropped'}")
                break
    return failures


@corpus_required
def test_every_object_of_every_node_fixture_keeps_an_undeclared_member() -> None:
    assert len(_NODE_SEEDS) > 1000, "the seeding reached too few positions to mean anything"
    failures = _failures(_NODE_SEEDS, decode_node, encode_node)
    assert failures == [], f"{len(failures)} of {len(_NODE_SEEDS)} positions:\n" + "\n".join(failures[:80])


@corpus_required
def test_every_object_of_every_op_fixture_keeps_an_undeclared_member() -> None:
    assert len(_OP_SEEDS) > 30
    failures = _failures(_OP_SEEDS, decode_op, encode_op)
    assert failures == [], f"{len(failures)} of {len(_OP_SEEDS)} positions:\n" + "\n".join(failures[:80])


def test_a_seeded_member_is_found_by_the_walk_at_its_place() -> None:
    """The control: the walk the validator and the diff read finds exactly the seeded member, at its path."""
    doc = {
        "id": "f",
        "kind": {
            "$type": "Form",
            "fields": [{"id": "x", "kind": {"$type": "Text", "yyy": 2}, "label": "X", "zzz": True}],
            "onSubmit": {"$type": "Chain", "ops": [], "www": 1},
            "submitLabel": "Go",
        },
        "aaa": {"q": 1},
        "visible": {"$type": "State", "key": "k", "vvv": 1},
    }
    result = decode_node(json.dumps(doc))
    assert isinstance(result, Ok), result.error  # type: ignore[union-attr]
    assert _d.kept_member_paths(result.value) == [
        "$.aaa",
        "$.kind.fields[0].kind.yyy",
        "$.kind.fields[0].zzz",
        "$.kind.onSubmit.www",
        "$.visible.vvv",
    ]


# ── No gate a kept member passes ─────────────────────────────────────────────────────────────────


def test_a_kept_mount_is_never_a_node() -> None:
    from fuaran_ui.renderer import render_html
    from fuaran_ui.validator import validate_node

    mount = {"$type": "Mount", "channel": {"direction": "Inbound", "name": "c"}, "scopeId": "s"}
    kept = decode_node(
        json.dumps(
            {
                "id": "card",
                "kind": {
                    "$type": "Box",
                    "children": [],
                    "layout": {"$type": "Flex", "direction": "Vertical"},
                    "role": "Card",
                    "zzz": {"id": "m", "kind": mount},
                },
            }
        )
    )
    assert isinstance(kept, Ok), kept.error  # type: ignore[union-attr]
    assert [n.id for n in _nodes_in(kept.value)] == ["card"]
    assert "data-fuaran-mount" not in render_html(kept.value) and "fuaran-kind-mount" not in render_html(kept.value)
    assert [f.code for f in validate_node(kept.value)] == ["FUARAN175"]
    assert _d.kept_member_paths(kept.value) == ["$.kind.zzz"]


def test_the_default_decoder_never_refuses_an_undeclared_member() -> None:
    """Every vector of the decode section of the family decodes; a refusal is only ever an enumerated one."""
    families = CORPUS_ROOT / "kept-member" / "kept-member-vectors.json"
    if not families.is_file():
        pytest.skip("the kept-member family is not in the corpus")
    for vector in json.loads(families.read_text(encoding="utf-8"))["decode"]:
        assert isinstance(decode_node(vector["input"]), Ok), vector["id"]


# ── The typed builder layer ─────────────────────────────────────────────────────────────────────


def test_the_typed_builders_write_only_declared_members() -> None:
    """The typed authoring surface has fixed parameters and each lowers to its declared members only, so no
    builder can produce a kept member: what they build, at every depth, keeps nothing."""
    from fuaran_ui.ui import action, binding, fuaran
    from fuaran_ui.ui import format as fmt

    built = [
        fuaran.heading("h", "Hello", level=3),
        fuaran.text("t", "Words"),
        fuaran.button("b", label="Go", on_click=action.chain([action.set_state("k", 1), action.navigate("/x")])),
        fuaran.card("c", heading="Card", children=[fuaran.markdown("m", "**bold**")]),
        fuaran.stack("s", children=[fuaran.metric("v", label="Revenue", value=1.5, format=fmt.currency("GBP"))]),
        fuaran.link("l", href="https://example.org", label="Example"),
        fuaran.image("i", src="https://example.org/a.png", alt="A"),
        fuaran.tabs("tb", children=[fuaran.text("t1", "One"), fuaran.text("t2", "Two")]),
        fuaran.chart("ch", source=binding.static([{"x": 1, "y": 2}]), x_field="x", y_fields=["y"]),
    ]
    for item in built:
        node = item.to_wire()
        assert isinstance(node, Node)
        assert _kept_anywhere(node) == [], encode_node(node)
        # And the decode of what it encodes keeps nothing either.
        result = decode_node(encode_node(node))
        assert isinstance(result, Ok), result.error  # type: ignore[union-attr]
        assert _kept_anywhere(result.value) == [], encode_node(node)


# ── Apply: a kept member travels with its object and changes nothing else (D45) ──────────────────


def _strip_seed(value: Any) -> tuple[Any, int]:
    """The parsed document without any ``_SEED`` member, and how many it had."""
    if isinstance(value, dict):
        count = 1 if _SEED in value else 0
        out: dict[str, Any] = {}
        for k, v in value.items():
            if k == _SEED:
                continue
            only_seed = isinstance(v, dict) and _SEED in v and len(v) == 1
            stripped_v, n = _strip_seed(v)
            count += n
            # Omit-when-default node sections (style, accessibility) emitted solely
            # to carry `_SEED` drop back out when `_SEED` is stripped.
            if k in ("style", "accessibility") and only_seed and stripped_v == {}:
                continue
            out[k] = stripped_v
        return out, count
    if isinstance(value, list):
        items = [_strip_seed(v) for v in value]
        return [i for i, _ in items], sum(n for _, n in items)
    return value, 0


def _apply_cases() -> list[tuple[str, str, tuple[Step, ...]]]:
    by_fixture: dict[str, list[tuple[str, str, tuple[Step, ...]]]] = {}
    for case in _NODE_SEEDS:
        by_fixture.setdefault(case[0], []).append(case)
    # The first, a middle and the last position of each fixture: the envelope, an inner object, a leaf object.
    sample: list[tuple[str, str, tuple[Step, ...]]] = []
    for cases in by_fixture.values():
        picks = {0, len(cases) // 2, len(cases) - 1}
        sample += [cases[i] for i in sorted(picks)]
    return sample


@corpus_required
def test_an_op_moves_no_kept_member_and_is_blocked_by_none() -> None:
    """Every op fixture over every sampled seeded tree: the op succeeds exactly when it succeeds on the unseeded
    tree, the result is the unseeded result once the seed is taken out, and the seed is never copied (it appears
    at most once). So a kept member is carried by its object, replaced with it, removed with its node, and never
    read by an op."""
    ops = []
    for fx in _OP_FIXTURES:
        result = decode_op(_read(fx["inputFile"]))
        assert isinstance(result, Ok)
        ops.append((fx["id"], result.value))
    failures: list[str] = []
    for fixture_id, rel, at in _apply_cases():
        doc = json.loads(_read(rel))
        plain = decode_node(json.dumps(doc))
        seeded = decode_node(json.dumps(_seeded(doc, at, {"a": 1})))
        assert isinstance(plain, Ok) and isinstance(seeded, Ok)
        for op_id, op in ops:
            want = apply(op, plain.value)
            got = apply(op, seeded.value)
            if isinstance(want, Ok) != isinstance(got, Ok):
                failures.append(
                    f"{fixture_id} {_path(at)} {op_id}: applies {isinstance(want, Ok)} vs {isinstance(got, Ok)}"
                )
                continue
            if not isinstance(want, Ok) or not isinstance(got, Ok):
                continue
            stripped, count = _strip_seed(json.loads(encode_node(got.value)))
            if count > 1 or encode_value(from_json(stripped)) != encode_node(want.value):
                failures.append(f"{fixture_id} {_path(at)} {op_id}: seed count {count}, or the rest moved")
    assert failures == [], "\n".join(failures[:60])


def test_no_op_names_a_kept_member_at_any_depth() -> None:
    tree = decode_node(
        json.dumps(
            {
                "id": "g",
                "kind": {
                    "$type": "DataGrid",
                    "columns": [{"kind": {"$type": "Text", "field": "a"}, "label": "A", "zzz": 1}],
                    "source": {"$type": "Static", "value": []},
                    "yyy": 2,
                },
            }
        )
    )
    assert isinstance(tree, Ok)
    for path in ("Columns[0].zzz", "Columns[0].Zzz", "yyy", "Yyy"):
        op = decode_op(json.dumps({"$type": "UpdateProp", "path": path, "target": "g", "value": 3}))
        assert isinstance(op, Ok)
        assert not isinstance(apply(op.value, tree.value), Ok), path
