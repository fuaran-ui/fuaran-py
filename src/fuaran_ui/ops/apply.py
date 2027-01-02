"""The tree-op apply engine — the reducer half of "the op-stream is a journal".

``apply(op, tree)`` folds one of the 11 ``TreeOp`` cases over a decoded ``Node``
tree, returning either the new tree (:class:`~fuaran_ui.result.Ok`) or a typed,
recoverable :class:`ApplyError` (:class:`ApplyErr`) — it never throws on any path,
and on any error the input tree is returned untouched (so "revert" is implicit;
wrap an op list in ``Batch`` for all-or-nothing atomicity).

This is a sibling port of the F# (``Fuaran.UI.Ops.Apply``) and TypeScript
(``@fuaran-ui/ops`` ``apply``) engines, built to match their semantics: structural
child ops (``InsertChild`` / ``RemoveNode`` / ``MoveNode`` / ``ReorderChildren``)
address the container kinds only — those whose IDL field table carries an ordered
``children`` list, ``Modal`` and ``ScrollArea`` among them — and every op locates its
target over the keyed walk (:mod:`fuaran_ui.ops.enumeration`, the host's one child
enumeration);
``UpdateProp`` paths follow the WIRE_FORMAT.md §3.4 grammar — dot-separated field
segments with optional 0-based ``[i]`` list indices, traversed through the same
per-kind nested surface the sibling engines implement (grid ``Columns[i]``, chart
``YFields[i]``, tabs ``TabHeaders[i]``, form ``Fields[i]``); ``ReplaceRoot`` is the
only op that may change the root id; ``Batch`` is recursive and all-or-nothing.

The engine folds over the **generic structural model** (:mod:`fuaran_ui.model`) the
codec produces — the wire is flat, so a layout's children are just the ``children``
array hoisted under the kind discriminator.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import cast

from ..limits import MAX_NODE_DEPTH, MAX_NODES
from ..model import Arr, Node, Obj, Value
from ..result import LIMIT_EXCEEDED as DECODE_LIMIT_EXCEEDED
from ..result import Err, Ok
from ..schema import generated as _g
from ..schema.decode import (
    _DROP,
    _STYLE_DEFAULTS,
    BINDING_CASES,
    CELL_FORMAT_CASES,
    KIND_SCHEMAS,
    ORIENTATION,
    TEXT_SOURCE_CASES,
    _decode_switch_on,
    _expect_bool,
    _expect_int,
    _expect_string,
    _Fail,
    _unpack_schema,
    decode_node,
)
from ..schema.encode import encode_node
from .enumeration import KEYED, children, find_node, map_children, ordered_children, walk, with_ordered_children

# ── Error + result surface ──────────────────────────────────────────────────

# Apply-error codes (parity with the F#/TS engines).
NODE_NOT_FOUND = "NodeNotFound"
PARENT_NOT_FOUND = "ParentNotFound"
CHILDLESS_KIND = "ChildlessKind"
POSITION_OUT_OF_RANGE = "PositionOutOfRange"
DUPLICATE_NODE_ID = "DuplicateNodeId"
FIELD_NOT_FOUND = "FieldNotFound"
SLOT_NOT_FOUND = "SlotNotFound"
KIND_MISMATCH = "KindMismatch"
PATH_INVALID = "PathInvalid"
PATH_NOT_SUPPORTED_YET = "PathNotSupportedYet"
ORDERING_MISMATCH = "OrderingMismatch"
BATCH_ABORTED = "BatchAborted"
#: The applied tree breaches a WIRE_FORMAT §21 limit (Phase 2171). Named the same on
#: every host, because a client recovering from it must not need to know which engine
#: refused. Distinct from the decoder's ``LIMIT_EXCEEDED`` (a ``DecodeError`` code):
#: apply codes are PascalCase, decode codes are SCREAMING_SNAKE, on every host.
LIMIT_EXCEEDED = "LimitExceeded"


@dataclass(frozen=True)
class ApplyError:
    """A structured, recoverable apply failure (never raised)."""

    code: str
    message: str
    batch_index: int | None = None  # inner-op index when code == BatchAborted


@dataclass(frozen=True)
class ApplyErr:
    """A failed apply carrying the :class:`ApplyError` (mirrors :class:`~fuaran_ui.result.Err`)."""

    error: ApplyError

    @property
    def ok(self) -> bool:
        return False


type ApplyResult = Ok[Node] | ApplyErr


def _ok(tree: Node) -> ApplyResult:
    return Ok(tree)


def _fail(code: str, message: str, batch_index: int | None = None) -> ApplyErr:
    return ApplyErr(ApplyError(code, message, batch_index))


# ── Structural node helpers (over the flat generic model) ────────────────────


def _set_extra(node: Node, key: str, value: Value) -> Node:
    extras = dict(node.extras)
    extras[key] = value
    return Node(node.id, node.kind, extras)


def _drop_extra(node: Node, key: str) -> Node:
    return Node(node.id, node.kind, {k: v for k, v in node.extras.items() if k != key})


def _store_style(node: Node, members: dict[str, Value]) -> Node:
    """Store a style record in the decoder's omitted-when-default form.

    Every member at its default is dropped, and a record equal to the default
    record is stored as the ABSENT slot (WIRE_FORMAT §3.1), never an empty
    ``style`` object — the form a decoded all-default style takes.
    """
    kept = {k: v for k, v in members.items() if v != _STYLE_DEFAULTS.get(k)}
    extras = dict(node.extras)
    if kept:
        extras["style"] = Obj(None, kept)
    else:
        extras.pop("style", None)
    return Node(node.id, node.kind, extras)


def _patch_style(node: Node, delta: Value) -> Node:
    """Apply a StyleDelta over the node's current style: each declared member the delta
    names replaces the node's, and every other member is carried through, the node's kept
    style members included. A member the delta carries undeclared stays on the op and is
    moved onto no node (WIRE_FORMAT 15.8, ruled 2026-11-29)."""
    current = node.extras.get("style")
    merged = dict(current.fields) if isinstance(current, Obj) else {}
    if isinstance(delta, Obj):
        merged.update({k: v for k, v in delta.fields.items() if k in _STYLE_DEFAULTS})
    return _store_style(node, merged)


def _map(target: str, f: Callable[[Node], Node], node: Node) -> Node | None:
    """``node`` with ``f`` applied to the first node carrying ``target`` (the keyed walk),
    or ``None`` when no node carries it."""
    if node.id == target:
        return f(node)
    found = False

    def step(child: Node) -> Node:
        nonlocal found
        if found:
            return child
        mapped = _map(target, f, child)
        if mapped is None:
            return child
        found = True
        return mapped

    rebuilt = map_children(node, KEYED, step)
    return rebuilt if found else None


def _all_ids(node: Node) -> list[str]:
    return [n.id for n in walk(node, KEYED)]


def _find_layout_parent(target: str, node: Node) -> Node | None:
    """The node whose ORDERED child list holds ``target``, searched over the keyed walk."""
    return next(
        (n for n in walk(node, KEYED) if any(c.id == target for c in ordered_children(n) or [])),
        None,
    )


def _is_ancestor(ancestor_id: str, descendant_id: str, root: Node) -> bool:
    ancestor = find_node(root, ancestor_id)
    if ancestor is None:
        return False
    return any(descendant_id in _all_ids(child) for child in children(ancestor, KEYED))


# ── UpdateProp field-coercion surface ────────────────────────────────────────


@dataclass(frozen=True)
class _Coerced:
    ok: bool
    value: Value = None
    detail: str = ""


def _coerce_text_source(v: Value) -> _Coerced:
    # 0.2.0 — the bare string IS the canonical Literal form; a `Literal`
    # envelope normalises down to it (§16 op-value spelling).
    if isinstance(v, str):
        return _Coerced(True, v)
    if isinstance(v, Obj) and v.tag == "Literal":
        text = v.fields.get("text")
        if isinstance(text, str):
            return _Coerced(True, text)
    if isinstance(v, Obj) and v.tag in TEXT_SOURCE_CASES:
        return _Coerced(True, v)
    return _Coerced(False, detail="expected a string or TextSource")


def _coerce_binding(expected: str, py_types: tuple[type, ...]) -> Callable[[Value], _Coerced]:
    def coerce(v: Value) -> _Coerced:
        if isinstance(v, bool) and bool not in py_types:
            return _Coerced(False, detail=f"expected a {expected} or Binding")
        if isinstance(v, py_types):
            return _Coerced(True, Obj("Static", {"value": v}))
        if isinstance(v, Obj) and v.tag in BINDING_CASES:
            return _Coerced(True, v)
        return _Coerced(False, detail=f"expected a {expected} or Binding")

    return coerce


_coerce_binding_bool = _coerce_binding("boolean", (bool,))


def _coerce_cell_format(v: Value) -> _Coerced:
    if isinstance(v, Obj) and v.tag in CELL_FORMAT_CASES:
        return _Coerced(True, v)
    return _Coerced(False, detail="expected a CellFormat object")


def _coerce_enum(allowed: frozenset[str]) -> Callable[[Value], _Coerced]:
    def coerce(v: Value) -> _Coerced:
        if isinstance(v, str) and v in allowed:
            return _Coerced(True, v)
        return _Coerced(False, detail="one of: " + ", ".join(sorted(allowed)))

    return coerce


def _via_decoder(dec: Callable[[object, str], object]) -> Callable[[Value], _Coerced]:
    """A coercer that reads through one of the decoder's own primitives (Phase 1925)."""

    def coerce(v: Value) -> _Coerced:
        try:
            return _Coerced(True, cast(Value, dec(_to_raw(v), "$value")))
        except _Fail as f:
            return _Coerced(False, detail=f.error.message)

    return coerce


# The Box and nested-path surfaces' scalar slots. `_coerce_int` is the 7.1 integer
# slot: `2.0` is the integer 2; a fractional or out-of-32-bit value is refused.
_coerce_int = _via_decoder(_expect_int)
_coerce_bool = _via_decoder(_expect_bool)
_coerce_string = _via_decoder(_expect_string)


_Coercer = Callable[[Value], _Coerced]
_NOT_SUPPORTED = "__not_supported__"

# (PascalCase op path) -> camelCase wire key | _NOT_SUPPORTED, per kind. The VALUE
# is read by the decoder's own field decoder for that key (``KIND_SCHEMAS``), so an
# UpdateProp admits exactly what a decode admits (Phase 1925) - see ``_update_field``.
# Children entries map to _NOT_SUPPORTED (use the structural child ops instead);
# a kind absent from this table has no field-level surface (PathNotSupportedYet).
_FIELDS: dict[str, dict[str, str]] = {
    # Display
    "Metric": {
        "Label": "label",
        # 0.2.0 rename law - the scalar displayed value is `Value`.
        "Value": "value",
        "Format": "format",
        "Trend": "trend",
        "TrendFormat": "trendFormat",
        # fuaran#867 — the UpdateProp twin of the decoder's `trendPolarity`
        # slot. `_coerce_enum` refuses anything outside the two-case set, so
        # the reserved `Neutral` is rejected here exactly as it is on decode.
        "TrendPolarity": "trendPolarity",
        "Icon": "icon",
        "Subtext": "subtext",
    },
    "Heading": {
        "Level": "level",
        "Text": "text",
    },
    "Markdown": {"Text": "text"},
    "Text": {"Text": "text"},
    # The row 2535 left out: every other host's Fact takes these fields.
    "Fact": {
        "Label": "label",
        "Value": "value",
        "Help": "help",
        "Icon": "icon",
        "Reference": "reference",
    },
    "Badge": {
        "Label": "label",
    },
    "Skeleton": {"Rows": "rows"},
    "Divider": {"Label": "label", "Orientation": "orientation"},
    # Phase 821 — the standalone Icon display kind's field surface (mirrors the
    # F# `updateIcon`).
    "Icon": {
        "Icon": "icon",
        "Size": "size",
        "Label": "label",
    },
    "Callout": {
        "Body": "body",
        "Dismissable": "dismissable",
        "Heading": "heading",
        "Icon": "icon",
    },
    "Progress": {
        "Fraction": "fraction",
        "Indeterminate": "indeterminate",
        "Label": "label",
        "Caveat": "caveat",
    },
    "LabelValueRow": {
        "Label": "label",
        # 0.2.0 rename law - the scalar displayed value is `Value`.
        "Value": "value",
        "Format": "format",
        "Help": "help",
    },
    "Link": {
        "Href": "href",
        "Label": "label",
        "Rel": "rel",
        "Target": "target",
        "Download": "download",
    },
    # fuaran#1077–1080 — the `Image` field surface (mirrors the reference
    # `updateImage`). The presentation slots are ordinary closed-enum fields and
    # join on the same terms as `Variant`; `Caption` is an optional TextSource, so
    # a `null` clears it; `Expandable` is an ordinary bool.
    #
    # `Src` and `SrcSet` are NAMED rather than left to fall through to
    # `UnknownField`, so the answer is "not yet" rather than "no such field" — the
    # distinction the two results exist to make. Both hold `Binding`s, and there
    # is no field-level coercion from an untyped value to a binding-bearing
    # structure; inventing one for these slots alone would put a bespoke parser on
    # the update path. Reach them with `EditNode`.
    "Image": {
        "Alt": "alt",
        "Variant": "variant",
        "Fit": "fit",
        "AspectRatio": "aspectRatio",
        "Loading": "loading",
        "Caption": "caption",
        "Expandable": "expandable",
        "Src": _NOT_SUPPORTED,
        "SrcSet": _NOT_SUPPORTED,
    },
    # fuaran#1076 — the `Media` field surface. `Label`, `Controls` and `Loop` are
    # ordinary coercible scalars. `Src` and `Kind` are both named, for the two
    # DIFFERENT reasons the not-supported / unknown-field split exists to record:
    # `Src` is a `Binding` with no scalar coercion, exactly as `Image.Src` is;
    # `Kind` is a discriminated union carrying its own payload, so setting it from
    # a scalar would mean either inventing a spelling for "Video with these two
    # slots" or silently resetting the video-only slots on every switch — a
    # whole-node `EditNode` says what the author means without either.
    "Media": {
        "Label": "label",
        "Controls": "controls",
        "Loop": "loop",
        "Src": _NOT_SUPPORTED,
        "Kind": _NOT_SUPPORTED,
    },
    # Layout (Children -> structural child ops)
    # Box (Phase 390) is NOT in this flat table — its legacy-compat field surface
    # (Orientation / Wrap / Cols / TemplateColumns / Heading) mutates the *nested*
    # `layout` object (or top-level `heading`) and is layout-mode-sensitive, so it
    # is handled by `_update_box` in `_update_field`.
    "SplitPanel": {
        "Weight": "weight",
        "WeightStateKey": "weightStateKey",
        "CollapsedStateKey": "collapsedStateKey",
        "MinWeight": "minWeight",
        "MaxWeight": "maxWeight",
        "Children": _NOT_SUPPORTED,
    },
    "Tabs": {
        "Orientation": "orientation",
        "Children": _NOT_SUPPORTED,
    },
    "Stepper": {
        "ActiveStep": "activeStep",
        "Children": _NOT_SUPPORTED,
    },
    "SummaryList": {
        "Heading": "heading",
        "Children": _NOT_SUPPORTED,
    },
    "Disclosure": {
        "Heading": "heading",
        "Open": "open",
        "DefaultOpen": "defaultOpen",
        "Children": _NOT_SUPPORTED,
    },
    # Structural
    "FragmentDecl": {"Name": "name"},
    "FragmentRef": {"Name": "name"},
}


@dataclass(frozen=True)
class _Outcome:
    tag: str  # "updated" | "unknownField" | "notSupported" | "typeMismatch"
    kind: Obj | None = None
    detail: str = ""


def _update_box(field: str, value: Value, kind: Obj) -> _Outcome:
    """Box (Phase 390) UpdateProp — mirrors F# ``updateBox``.

    The retired kinds' field names stay addressable so pre-merge op-streams
    replaying against an upgraded Box keep working: ``Orientation`` / ``Wrap``
    mutate a Flex box's nested layout; ``Cols`` mutates a Grid *or* Masonry box's
    (both carry a column count under that name — §3.6.7) and ``TemplateColumns``
    a Grid box's alone; ``Heading`` sets the top-level heading. A field that does
    not match the box's current layout mode is UnknownField.
    """
    layout = kind.fields.get("layout")
    layout_obj = layout if isinstance(layout, Obj) else None
    mode = layout_obj.tag if layout_obj is not None else None

    def with_layout_field(camel: str, coerced_value: Value) -> _Outcome:
        assert layout_obj is not None
        lf = dict(layout_obj.fields)
        lf[camel] = coerced_value
        fields = dict(kind.fields)
        fields["layout"] = Obj(layout_obj.tag, lf)
        return _Outcome("updated", Obj(kind.tag, fields))

    if field == "Role":
        result = _coerce_enum(_g.ENUM_SETS["BoxRole"])(value)
        if not result.ok:
            return _Outcome("typeMismatch", detail=result.detail)
        fields = dict(kind.fields)
        if result.value == "Group":
            fields.pop("role", None)
        else:
            fields["role"] = result.value
        return _Outcome("updated", Obj(kind.tag, fields))
    if field == "Heading":
        result = _coerce_text_source(value)
        if not result.ok:
            return _Outcome("typeMismatch", detail=result.detail)
        fields = dict(kind.fields)
        fields["heading"] = result.value
        return _Outcome("updated", Obj(kind.tag, fields))
    if field == "Orientation" and mode == "Flex":
        result = _coerce_enum(ORIENTATION)(value)
        return (
            with_layout_field("direction", result.value)
            if result.ok
            else _Outcome("typeMismatch", detail=result.detail)
        )
    if field == "Wrap" and mode == "Flex":
        result = _coerce_bool(value)
        return with_layout_field("wrap", result.value) if result.ok else _Outcome("typeMismatch", detail=result.detail)
    if field == "Cols" and mode in ("Grid", "Masonry"):
        # WIRE_FORMAT §3.6.7 — `Masonry` carries the same column count under the
        # same field name, so it takes the same arm. Omitting it would leave the
        # introspection surface advertising `Cols` on a masonry box while the
        # apply engine answered `unknownField`. Mirrors F# `Apply.fs`.
        result = _coerce_int(value)
        return with_layout_field("cols", result.value) if result.ok else _Outcome("typeMismatch", detail=result.detail)
    if field == "TemplateColumns" and mode == "Grid":
        result = _coerce_string(value)
        return (
            with_layout_field("templateColumns", result.value)
            if result.ok
            else _Outcome("typeMismatch", detail=result.detail)
        )
    if field == "Children":
        return _Outcome("notSupported")
    return _Outcome("unknownField")


def _to_raw(v: Value) -> object:
    """The JSON value a model ``Value`` came from - ``from_json``'s inverse, so a
    field decoder reads an op's value exactly as it reads the member in a tree."""
    if isinstance(v, Arr):
        return [_to_raw(item) for item in v.items]
    if isinstance(v, Obj):
        members = {k: _to_raw(x) for k, x in v.fields.items()}
        return members if v.tag is None else {"$type": v.tag, **members}
    return v


def _update_field(field: str, value: Value, kind: Obj) -> _Outcome:
    """A top-level field write, read by the decoder's OWN field decoder (Phase 1925).

    The decoder's rules are the field's rules: the 7.1 integer slot (``2.0`` is the
    integer ``2``; ``2.5`` and a value outside 32-bit are refused), a 21 bound
    (``Skeleton.rows`` - refused as ``LimitExceeded``, never a type mismatch), the
    lenient aliases, and omission at a declared default: a decoder that answers
    ``_DROP`` drops the key, so ``encode(apply(op))`` is the bytes a decode of the
    same tree produces. ``null`` clears an OPTIONAL field (absence is structural,
    never ``"k":null``) and is a type mismatch at a required one.
    """
    if kind.tag == "Box":
        return _update_box(field, value, kind)
    table = _FIELDS.get(kind.tag or "")
    if table is None:
        return _Outcome("notSupported")
    camel = table.get(field)
    if camel is None:
        return _Outcome("unknownField")
    if camel == _NOT_SUPPORTED:
        return _Outcome("notSupported")
    entry = next(
        (e for e in (_unpack_schema(x) for x in KIND_SCHEMAS[kind.tag or ""]) if e[0] == camel),
        None,
    )
    assert entry is not None, f"{kind.tag}.{camel} has no schema entry"
    _, required, dec, _ = entry
    fields = dict(kind.fields)
    if value is None:
        if required:
            return _Outcome("typeMismatch", detail=f"'{camel}' is required and cannot be cleared")
        fields.pop(camel, None)
        return _Outcome("updated", Obj(kind.tag, fields))
    try:
        decoded = dec(_to_raw(value), "$value")
    except _Fail as f:
        tag = "overLimit" if f.error.code == DECODE_LIMIT_EXCEEDED else "typeMismatch"
        return _Outcome(tag, detail=f.error.message)
    if decoded is _DROP:
        fields.pop(camel, None)
    else:
        fields[camel] = cast(Value, decoded)
    if kind.tag == "SplitPanel":
        raw_min = fields.get("minWeight")
        raw_max = fields.get("maxWeight")
        eff_min = float(raw_min) if isinstance(raw_min, (int, float)) and not isinstance(raw_min, bool) else 0.05
        eff_max = float(raw_max) if isinstance(raw_max, (int, float)) and not isinstance(raw_max, bool) else 0.95
        if eff_min > eff_max:
            return _Outcome("typeMismatch", detail="SplitPanel 'minWeight' must not exceed 'maxWeight'")
    return _Outcome("updated", Obj(kind.tag, fields))


# ── The members UpdateProp reaches (WIRE_FORMAT 3.4, Phase 2948's rule) ──────
#
# A top-level path reaches every member its kind declares except a closure-typed
# one and one that holds a node. The rule is one predicate over the generated IDL
# tables, so a member a later revision declares is reached on regeneration. The
# hand table above answers first (it is also the tree diff's addressable surface,
# ``diff._reverse_fields``); a member it does not name and the rule reaches is
# written here, and every other name keeps the answer the table gives it.


def _holds_node(t: _g.T, seen: set[str]) -> bool:
    """Whether a value of ``t`` can carry a node: a node, or a list, map, record or
    union whose members can (transitively through the generated tables)."""
    if t.kind == "node":
        return True
    if t.of is not None and _holds_node(t.of, seen):
        return True
    if any(_holds_node(a, seen) for a in t.args):
        return True
    if t.kind not in ("record", "union") or t.name is None or t.name in seen:
        return False
    seen.add(t.name)
    rows = (
        _g.RECORD_FIELDS.get(t.name, ())
        if t.kind == "record"
        else tuple(f for fs in _g.UNION_CASE_FIELDS.get(t.name, {}).values() for f in fs)
    )
    return any(f.on_wire and _holds_node(f.type, seen) for f in rows)


def _reaches(f: _g.F) -> bool:
    return f.on_wire and f.type.kind != "fn" and not _holds_node(f.type, set())


#: (kind tag, PascalCase path) -> the member's IDL row, for every member the kind declares.
#: A refusal at a declared member is PathNotSupportedYet, and at any other name
#: FieldNotFound (ruled Phase 2950).
_UPDATE_PROP_DECLARED: dict[tuple[str, str], _g.F] = {
    (kind, f.name[:1].upper() + f.name[1:]): f for kind, rows in _g.KIND_FIELDS.items() for f in rows
}

#: The declared members the rule reaches.
_UPDATE_PROP_REACH: dict[tuple[str, str], _g.F] = {k: f for k, f in _UPDATE_PROP_DECLARED.items() if _reaches(f)}


def _is_binding(t: _g.T) -> bool:
    return t.kind == "union" and t.name == "Binding"


def _write_reached(row: _g.F, value: Value, node: Node) -> _Outcome:
    """Write a reached member the hand table does not name, through the decoder.

    The node, holding the op's value at the member (``null`` clears it), is encoded
    and decoded by this host's node decoder, and the decoded kind is the result: the
    value is read by the member's own decode rule, a relational rule of the kind (such
    as ``multiple`` beside a ``value``) is applied, and an omitted default is dropped,
    so the tree holds only what a decode could have produced.
    """
    fields = dict(node.kind.fields)
    if value is None:
        fields.pop(row.name, None)
    else:
        fields[row.name] = value
        if node.kind.tag == "Embed" and row.name == "srcDoc":
            fields.pop("src", None)
    whole = decode_node(encode_node(Node(node.id, Obj(node.kind.tag, fields), node.extras)))
    if isinstance(whole, Err):
        tag = "overLimit" if whole.error.code == DECODE_LIMIT_EXCEEDED else "typeMismatch"
        return _Outcome(tag, detail=whole.error.message)
    return _Outcome("updated", whole.value.kind)


# ── UpdateProp path parser (WIRE_FORMAT.md §3.4 grammar — Phase-364 parity) ──
#
#   path     := segment ( "." segment )*
#   segment  := field ( "[" index "]" )?
#   field    := [A-Za-z_][A-Za-z0-9_]*
#   index    := "0" | [1-9][0-9]*
#
# Hand-rolled (no regex) to mirror the F#/TS reference parsers exactly;
# character classes are strict ASCII per the grammar.


@dataclass(frozen=True)
class _PathSeg:
    field: str
    index: int | None = None


def _is_field_start(c: str) -> bool:
    return "A" <= c <= "Z" or "a" <= c <= "z" or c == "_"


def _is_field_char(c: str) -> bool:
    return _is_field_start(c) or "0" <= c <= "9"


def _parse_segment(raw: str) -> _PathSeg | str:
    """Parse one path segment; returns the segment or an error-reason string."""
    if raw == "":
        return "empty segment"
    bracket = raw.find("[")
    field_part = raw if bracket < 0 else raw[:bracket]
    if field_part == "" or not _is_field_start(field_part[0]) or not all(_is_field_char(c) for c in field_part):
        return f"segment '{raw}' is not a field name"
    if bracket < 0:
        return _PathSeg(field_part)
    index_part = raw[bracket:]
    if len(index_part) < 3 or index_part[-1] != "]":
        return f"malformed index in segment '{raw}'"
    digits = index_part[1:-1]
    if digits == "" or not all("0" <= c <= "9" for c in digits):
        return f"index in segment '{raw}' must be a non-negative decimal integer"
    if len(digits) > 1 and digits[0] == "0":
        return f"index in segment '{raw}' has a leading zero"
    return _PathSeg(field_part, int(digits))


def _parse_path(path: str) -> list[_PathSeg] | str:
    """Parse a full path; returns the segments or an error-reason string."""
    if path.strip() == "":
        return "empty path"
    segs: list[_PathSeg] = []
    for raw in path.split("."):
        seg = _parse_segment(raw)
        if isinstance(seg, str):
            return seg
        segs.append(seg)
    return segs


# ── UpdateProp nested surface (Phase-364 parity) ─────────────────────────────
#
# Mirrors the F#/TS nested legs: grid ``Columns[i].{Label,Field,Format,Width}``,
# chart ``YFields[i]`` (indexed scalar leaf), tabs
# ``TabHeaders[i].{Label,Icon,Disabled}``, form
# ``Fields[i].{Label,Required,Help}``. Closure-bearing sub-fields
# (``Value`` / ``Kind`` / ``Id``) are never addressable.

_COLUMN_WIDTH_CASES = frozenset({"Auto", "Fixed", "Flex"})


def _coerce_column_width(v: Value) -> _Coerced:
    if isinstance(v, Obj) and v.tag in _COLUMN_WIDTH_CASES:
        return _Coerced(True, v)
    return _Coerced(False, detail="expected a ColumnWidth object (Auto | Fixed | Flex)")


@dataclass(frozen=True)
class _NestedOutcome:
    tag: str  # "updated" | "fieldNotFound" | "missingIndex" | "indexOutOfRange" | "notSupported" | "typeMismatch"
    kind: Obj | None = None
    detail: str = ""
    list_field: str = ""
    count: int = 0
    requested: int = 0
    segment: str = ""
    available: tuple[str, ...] = ()


# (PascalCase list field) per kind tag -> (camelCase wire key,
#   { PascalCase leaf: (camelCase wire key, coercer) }, closure-bearing leaves).
_NESTED_RECORD_LISTS: dict[str, dict[str, tuple[str, dict[str, tuple[str, _Coercer]], frozenset[str]]]] = {
    "DataGrid": {
        "Columns": (
            "columns",
            {
                "Label": ("label", _coerce_string),
                "Field": ("field", _coerce_string),
                "Format": ("format", _coerce_cell_format),
                "Width": ("width", _coerce_column_width),
            },
            frozenset({"Value", "Kind"}),
        )
    },
    "Tabs": {
        "TabHeaders": (
            "tabHeaders",
            {
                "Label": ("label", _coerce_text_source),
                "Icon": ("icon", _coerce_string),
                "Disabled": ("disabled", _coerce_binding_bool),
            },
            frozenset(),
        )
    },
    "Form": {
        "Fields": (
            "fields",
            {
                "Label": ("label", _coerce_text_source),
                "Required": ("required", _coerce_bool),
                "Help": ("help", _coerce_text_source),
            },
            frozenset({"Id", "Kind"}),
        )
    },
}


def _update_nested(segs: list[_PathSeg], value: Value, kind: Obj) -> _NestedOutcome:
    head, rest = segs[0], segs[1:]

    # Chart YFields — the indexed scalar-leaf case (the element IS the string).
    if kind.tag == "Chart":
        if head.field != "YFields":
            return _NestedOutcome("fieldNotFound", segment=head.field, available=("YFields",))
        y = kind.fields.get("yFields")
        items = list(y.items) if isinstance(y, Arr) else []
        if head.index is None:
            return _NestedOutcome("missingIndex", list_field="YFields", count=len(items))
        if head.index >= len(items):
            return _NestedOutcome("indexOutOfRange", list_field="YFields", count=len(items), requested=head.index)
        if rest:
            return _NestedOutcome("notSupported")
        coerced = _coerce_string(value)
        if not coerced.ok:
            return _NestedOutcome("typeMismatch", detail=coerced.detail)
        items[head.index] = coerced.value
        fields = dict(kind.fields)
        fields["yFields"] = Arr(items)
        return _NestedOutcome("updated", Obj(kind.tag, fields))

    table = _NESTED_RECORD_LISTS.get(kind.tag or "")
    if table is None:
        return _NestedOutcome("notSupported")
    entry = table.get(head.field)
    if entry is None:
        return _NestedOutcome("fieldNotFound", segment=head.field, available=tuple(table))
    wire_key, leaves, closure_leaves = entry
    raw_list = kind.fields.get(wire_key)
    # An absent optional list (e.g. tabHeaders) addresses like an empty one.
    items = list(raw_list.items) if isinstance(raw_list, Arr) else []
    if head.index is None:
        return _NestedOutcome("missingIndex", list_field=head.field, count=len(items))
    if head.index >= len(items):
        return _NestedOutcome("indexOutOfRange", list_field=head.field, count=len(items), requested=head.index)
    leaf = rest[0].field if len(rest) == 1 and rest[0].index is None else None
    if leaf is None:
        return _NestedOutcome("notSupported")
    if leaf in closure_leaves:
        return _NestedOutcome("notSupported")
    leaf_entry = leaves.get(leaf)
    if leaf_entry is None:
        return _NestedOutcome("fieldNotFound", segment=leaf, available=tuple(leaves))
    leaf_key, coercer = leaf_entry
    coerced = coercer(value)
    if not coerced.ok:
        return _NestedOutcome("typeMismatch", detail=coerced.detail)
    element = items[head.index]
    if not isinstance(element, Obj):
        return _NestedOutcome("notSupported")
    element_fields = dict(element.fields)
    element_fields[leaf_key] = coerced.value
    items[head.index] = Obj(element.tag, element_fields)
    fields = dict(kind.fields)
    fields[wire_key] = Arr(items)
    return _NestedOutcome("updated", Obj(kind.tag, fields))


# ── ReplaceBinding slot surface ──────────────────────────────────────────────

# (kind tag, op slot) -> camelCase binding-bearing wire key.
_BINDING_SLOTS: dict[tuple[str, str], str] = {
    # A kind's slots are exactly its binding-typed fields (WIRE_FORMAT 3.4,
    # Phase 2942), each named by its PascalCase field name; any other name is
    # SlotNotFound. 0.2.0 rename law - Metric/LabelValueRow expose `Value`
    # (never `Source`).
    ("Metric", "Value"): "value",
    ("Metric", "Trend"): "trend",
    ("Sparkline", "Source"): "source",
    ("Progress", "Fraction"): "fraction",
    ("LabelValueRow", "Value"): "value",
    ("Stepper", "ActiveStep"): "activeStep",
    ("Tabs", "ActiveIndex"): "activeIndex",
    ("Tabs", "ActiveTag"): "activeTag",
    ("Disclosure", "Open"): "open",
    ("Modal", "Open"): "open",
    ("Toast", "Open"): "open",
    ("Button", "Disabled"): "disabled",
    ("Toggle", "Value"): "value",
    ("Toggle", "Disabled"): "disabled",
    ("Select", "Disabled"): "disabled",
    ("Select", "Source"): "source",
    ("Select", "Value"): "value",
    ("Select", "Values"): "values",
    ("Form", "Disabled"): "disabled",
    ("FileUpload", "Disabled"): "disabled",
    ("DataGrid", "Source"): "source",
    ("DataGrid", "RowTotal"): "rowTotal",
    ("Chart", "Source"): "source",
    ("Map", "Source"): "source",
    ("Image", "Src"): "src",
    ("Embed", "Src"): "src",
    ("Media", "Src"): "src",
    ("Link", "Href"): "href",
    ("Switch", "On"): "on",
}


def _binding_slot(slot: str, kind: Obj) -> str | None:
    """The camelCase member ``slot`` names on ``kind``, or None (SlotNotFound)."""
    camel = _BINDING_SLOTS.get((kind.tag or "", slot))
    if kind.tag == "Select" and slot == "Value" and kind.fields.get("multiple") is True:
        # A multi-select carries `values` and no `value` (3.2), so it has no
        # `Value` slot, whatever the binding (3.4, ruled 2026-12-03, Phase 2954).
        return None
    return camel


def _read_binding(binding: Value, kind: Obj, camel: str) -> _Coerced:
    """A ``ReplaceBinding``'s binding as the slot ``camel`` holds it, or why it cannot.

    The op carries its binding untyped (WIRE_FORMAT 5), so applying it reads a
    ``Static`` value by the slot's own decode rule (3.4, Phases 2943 and 2955): the
    member's decoder in ``KIND_SCHEMAS``, the one a node holding the value there is
    decoded by, and the typed value it reads is what is written - ``_DROP`` at a
    declared default, the nested-cell and option normalisations as the decoder
    writes them. A value it cannot read is refused. Any other binding is carried,
    so a default the slot cannot read is carried.
    """
    if not (isinstance(binding, Obj) and binding.tag == "Static"):
        return _Coerced(True, binding)
    read: Callable[[object, str], object]
    if kind.tag == "Switch" and camel == "on":
        # `Switch` decodes through its own function, not a KIND_SCHEMAS entry (Phase 2956).
        read = _decode_switch_on
    else:
        entry = next(
            (e for e in (_unpack_schema(x) for x in KIND_SCHEMAS.get(kind.tag or "", [])) if e[0] == camel), None
        )
        if entry is None:
            return _Coerced(True, binding)
        read = entry[2]
    try:
        return _Coerced(True, cast(Value, read(_to_raw(binding), "$value")))
    except _Fail as f:
        return _Coerced(False, detail=f.error.message)


def _replace_binding(camel: str, binding: Value, kind: Obj) -> Obj:
    fields = dict(kind.fields)
    if kind.tag == "Embed" and camel == "src":
        fields.pop("srcDoc", None)
    if kind.tag == "Switch":
        # `stateKey` is the compact spelling of the same selector: the op
        # replaces it, so the switch holds exactly one of the two (3.2).
        fields.pop("stateKey", None)
        if (
            camel == "on"
            and isinstance(binding, Obj)
            and binding.tag == "State"
            and binding.fields.get("defaultValue") is None
        ):
            # A `State` carrying no default (absent or null) is written in the
            # compact spelling, as the node path writes it (3.4, 5; fuaran#2956 F3).
            fields.pop("on", None)
            fields["stateKey"] = binding.fields["key"]
            return Obj(kind.tag, fields)
    if binding is _DROP:
        fields.pop(camel, None)
    else:
        fields[camel] = binding
    return Obj(kind.tag, fields)


# ── Single-op apply ──────────────────────────────────────────────────────────


def _apply_one(op: Obj, root: Node) -> ApplyResult:
    tag = op.tag
    fields = op.fields

    if tag == "EditNode":
        new_kind = fields["newKind"]
        target = _as_str(fields["target"])
        tree = _map(target, lambda n: Node(n.id, _as_obj(new_kind), n.extras), root)
        if tree is None:
            return _fail(NODE_NOT_FOUND, f"Node '{target}' not found in tree.")
        return _ok(tree)

    if tag == "UpdateProp":
        path = _as_str(fields["path"])
        target = _as_str(fields["target"])
        value = fields["value"]
        segs = _parse_path(path)
        if isinstance(segs, str):
            return _fail(PATH_INVALID, f"Path '{path}' is structurally invalid: {segs}.")
        node = find_node(root, target)
        if node is None:
            return _fail(NODE_NOT_FOUND, f"Node '{target}' not found in tree.")

        def _finish(nk: Obj) -> ApplyResult:
            def _retag(n: Node) -> Node:
                return Node(n.id, nk, n.extras)

            tree = _map(target, _retag, root)
            assert tree is not None
            return _ok(tree)

        if len(segs) == 1 and segs[0].index is None:
            # Top-level path — the per-kind field dispatch, then the derived reach.
            outcome = _update_field(path, value, node.kind)
            member = (node.kind.tag or "", path)
            row = _UPDATE_PROP_REACH.get(member)
            if outcome.tag in ("unknownField", "notSupported") and row is None:
                # Refused: a declared member the rule does not reach (a closure, or one
                # that holds a node) is PathNotSupportedYet, an undeclared name FieldNotFound.
                outcome = _Outcome("notSupported" if member in _UPDATE_PROP_DECLARED else "unknownField")
            elif outcome.tag in ("unknownField", "notSupported") and row is not None:
                if _is_binding(row.type) and value is not None:
                    # A binding-typed member applies as ReplaceBinding at that slot (3.4):
                    # a binding object, or a bare value read as Static.
                    binding = (
                        value
                        if isinstance(value, Obj) and value.tag in BINDING_CASES
                        else Obj("Static", {"value": value})
                    )
                    rb = _apply_one(Obj("ReplaceBinding", {"binding": binding, "slot": path, "target": target}), root)
                    if isinstance(rb, ApplyErr) and rb.error.code == SLOT_NOT_FOUND:
                        return _fail(
                            FIELD_NOT_FOUND, f"Field '{path}' not found on node '{target}': {rb.error.message}"
                        )
                    return rb
                outcome = _write_reached(row, value, node)
            if outcome.tag == "updated":
                assert outcome.kind is not None
                return _finish(outcome.kind)
            if outcome.tag == "unknownField":
                return _fail(FIELD_NOT_FOUND, f"Field '{path}' not found on node '{target}'.")
            if outcome.tag == "notSupported":
                return _fail(
                    PATH_NOT_SUPPORTED_YET,
                    f"Path '{path}' on node '{target}' is not yet supported by the apply engine.",
                )
            if outcome.tag == "overLimit":
                return _fail(
                    LIMIT_EXCEEDED,
                    f"UpdateProp value for '{path}' on '{target}' is past a wire limit: {outcome.detail}",
                )
            return _fail(
                KIND_MISMATCH,
                f"UpdateProp value for '{path}' on '{target}' does not match the field's "
                f"expected type: {outcome.detail}",
            )

        # Nested path (WIRE_FORMAT.md §3.4) — the per-kind typed traversal.
        nested = _update_nested(segs, value, node.kind)
        if nested.tag == "updated":
            assert nested.kind is not None
            return _finish(nested.kind)
        if nested.tag == "missingIndex":
            return _fail(
                PATH_INVALID,
                f"Field '{nested.list_field}' on node '{target}' is a list — address an element with a "
                f"0-based index (the list has {nested.count} element(s)).",
            )
        if nested.tag == "indexOutOfRange":
            bounds = "the list is empty" if nested.count == 0 else f"valid: 0..{nested.count - 1}"
            return _fail(
                POSITION_OUT_OF_RANGE,
                f"Index {nested.requested} is out of range for '{nested.list_field}' on node '{target}' ({bounds}).",
            )
        if nested.tag == "fieldNotFound":
            return _fail(
                FIELD_NOT_FOUND,
                f"Field '{nested.segment}' (in path '{path}') not found on node '{target}'. "
                f"Available at this segment: {', '.join(nested.available)}.",
            )
        if nested.tag == "notSupported":
            return _fail(
                PATH_NOT_SUPPORTED_YET,
                f"Path '{path}' on node '{target}' is not yet supported by the apply engine.",
            )
        return _fail(
            KIND_MISMATCH,
            f"UpdateProp value for '{path}' on '{target}' does not match the field's expected type: {nested.detail}",
        )

    if tag == "ReplaceBinding":
        target = _as_str(fields["target"])
        slot = _as_str(fields["slot"])
        node = find_node(root, target)
        if node is None:
            return _fail(NODE_NOT_FOUND, f"Node '{target}' not found in tree.")
        camel = _binding_slot(slot, node.kind)
        if camel is None:
            return _fail(SLOT_NOT_FOUND, f"Binding slot '{slot}' not found on node '{target}'.")
        read = _read_binding(fields["binding"], node.kind, camel)
        if not read.ok:
            return _fail(
                KIND_MISMATCH,
                f"Binding inner value does not match {node.kind.tag}.{slot} expected type: {read.detail}",
            )
        new_kind = _replace_binding(camel, read.value, node.kind)
        tree = _map(target, lambda n: Node(n.id, new_kind, n.extras), root)
        assert tree is not None
        return _ok(tree)

    if tag == "UpdateStyle":
        # The whole record replaces the node's style; a record equal to the
        # default is stored as the ABSENT slot (Phase 2313), as PatchStyle stores it.
        target = _as_str(fields["target"])
        style = fields["style"]
        members = dict(style.fields) if isinstance(style, Obj) else {}
        tree = _map(target, lambda n: _store_style(n, members), root)
        if tree is None:
            return _fail(NODE_NOT_FOUND, f"Node '{target}' not found in tree.")
        return _ok(tree)

    if tag == "PatchStyle":
        # Phase 2291 — the field-level style edit: patch the delta over the node's
        # CURRENT style (an absent slot is the default record), carrying every field
        # the delta does not name. A result equal to the default record is stored as
        # the ABSENT slot, the form a decoded all-default style takes.
        target = _as_str(fields["target"])
        delta = fields["style"]
        tree = _map(target, lambda n: _patch_style(n, delta), root)
        if tree is None:
            return _fail(NODE_NOT_FOUND, f"Node '{target}' not found in tree.")
        return _ok(tree)

    if tag == "UpdateState":
        target = _as_str(fields["target"])
        state = fields["state"]
        tree = _map(target, lambda n: _set_extra(n, "state", state), root)
        if tree is None:
            return _fail(NODE_NOT_FOUND, f"Node '{target}' not found in tree.")
        return _ok(tree)

    if tag == "UpdateAccessibility":
        # The whole record replaces the trait; a record setting no member is stored
        # as the ABSENT slot, which is how the trait is removed (Phase 2527).
        target = _as_str(fields["target"])
        accessibility = fields["accessibility"]
        empty = isinstance(accessibility, Obj) and not accessibility.fields
        tree = _map(
            target,
            lambda n: _drop_extra(n, "accessibility") if empty else _set_extra(n, "accessibility", accessibility),
            root,
        )
        if tree is None:
            return _fail(NODE_NOT_FOUND, f"Node '{target}' not found in tree.")
        return _ok(tree)

    if tag == "UpdateTooltip":
        # An absent `tooltip` member clears the trait (Phase 2527).
        target = _as_str(fields["target"])
        tree = _map(
            target,
            lambda n: _set_extra(n, "tooltip", fields["tooltip"]) if "tooltip" in fields else _drop_extra(n, "tooltip"),
            root,
        )
        if tree is None:
            return _fail(NODE_NOT_FOUND, f"Node '{target}' not found in tree.")
        return _ok(tree)

    if tag == "AppendText":
        # Phase 2537 — append a string delta to the literal text of a Text or
        # Markdown node; any other kind or non-literal text source is KindMismatch.
        target = _as_str(fields["target"])
        delta = _as_str(fields["delta"])
        node = find_node(root, target)
        if node is None:
            return _fail(NODE_NOT_FOUND, f"Node '{target}' not found in tree.")
        if node.kind.tag not in ("Text", "Markdown"):
            return _fail(
                KIND_MISMATCH,
                f"AppendText on node '{target}' ({node.kind.tag}): AppendText targets only Text and Markdown nodes.",
            )
        current_text = node.kind.fields.get("text")
        if not isinstance(current_text, str):
            return _fail(
                KIND_MISMATCH,
                f"AppendText on node '{target}' ({node.kind.tag}): target node does not carry a Literal text source.",
            )
        appended_fields = dict(node.kind.fields)
        appended_fields["text"] = current_text + delta
        appended_kind = Obj(node.kind.tag, appended_fields)
        tree = _map(target, lambda n: Node(n.id, appended_kind, n.extras), root)
        assert tree is not None
        return _ok(tree)

    if tag == "InsertChild":
        parent_id = _as_str(fields["parentId"])
        child = _as_node(fields["child"])
        parent = find_node(root, parent_id)
        if parent is None:
            return _fail(PARENT_NOT_FOUND, f"Parent node '{parent_id}' not found in tree.")
        siblings = ordered_children(parent)
        if siblings is None:
            return _fail(
                CHILDLESS_KIND,
                f"Node '{parent_id}' (kind={parent.kind.tag}) has no children field — "
                "only layout kinds accept structural child ops.",
            )
        existing = set(_all_ids(root))
        duplicate = next((cid for cid in _all_ids(child) if cid in existing), None)
        if duplicate is not None:
            return _fail(DUPLICATE_NODE_ID, f"NodeId '{duplicate}' is already present in the tree; ids must be unique.")
        # 0.4.0: InsertChild APPENDS. Placing a node anywhere else is
        # Batch [InsertChild, ReorderChildren] — order is stated by naming ids.
        new_children = siblings + [child]
        tree = _map(parent_id, lambda n: with_ordered_children(n, new_children), root)
        assert tree is not None
        return _ok(tree)

    if tag == "RemoveNode":
        target = _as_str(fields["target"])
        if root.id == target:
            return _fail(KIND_MISMATCH, "Cannot RemoveNode the root.")
        parent = _find_layout_parent(target, root)
        if parent is None:
            return _fail(NODE_NOT_FOUND, f"Node '{target}' not found in tree.")
        kept = [c for c in (ordered_children(parent) or []) if c.id != target]
        tree = _map(parent.id, lambda n: with_ordered_children(n, kept), root)
        assert tree is not None
        return _ok(tree)

    if tag == "MoveNode":
        target = _as_str(fields["target"])
        new_parent_id = _as_str(fields["newParentId"])
        if target == new_parent_id:
            return _fail(KIND_MISMATCH, "Cannot move a node into itself.")
        if _is_ancestor(target, new_parent_id, root):
            return _fail(KIND_MISMATCH, "Cannot move a node into its own descendant (would create a cycle).")
        moving = find_node(root, target)
        if moving is None:
            return _fail(NODE_NOT_FOUND, f"Node '{target}' not found in tree.")
        new_parent = find_node(root, new_parent_id)
        if new_parent is None:
            return _fail(PARENT_NOT_FOUND, f"Parent node '{new_parent_id}' not found in tree.")
        if ordered_children(new_parent) is None:
            return _fail(CHILDLESS_KIND, f"Node '{new_parent_id}' (kind={new_parent.kind.tag}) has no children field.")
        after_remove = _apply_one(Obj("RemoveNode", {"target": target}), root)
        if not after_remove.ok:
            return after_remove
        assert isinstance(after_remove, Ok)
        inserted = _apply_one(
            Obj("InsertChild", {"child": moving, "parentId": new_parent_id}),
            after_remove.value,
        )
        return inserted

    if tag == "ReorderChildren":
        parent_id = _as_str(fields["parentId"])
        new_order = [_as_str(x) for x in _as_arr(fields["newOrder"])]
        parent = find_node(root, parent_id)
        if parent is None:
            return _fail(PARENT_NOT_FOUND, f"Parent node '{parent_id}' not found in tree.")
        siblings = ordered_children(parent)
        if siblings is None:
            return _fail(CHILDLESS_KIND, f"Node '{parent_id}' (kind={parent.kind.tag}) has no children field.")
        if sorted(c.id for c in siblings) != sorted(new_order):
            return _fail(
                ORDERING_MISMATCH,
                f"ReorderChildren for '{parent_id}' did not list exactly the current child ids.",
            )
        by_id = {c.id: c for c in siblings}
        reordered = [by_id[cid] for cid in new_order]
        tree = _map(parent_id, lambda n: with_ordered_children(n, reordered), root)
        assert tree is not None
        return _ok(tree)

    if tag == "ReplaceRoot":
        # The whole-tree swap: the only op that legally changes the root node id.
        return _ok(_as_node(fields["node"]))

    if tag == "Batch":
        state = root
        for i, inner in enumerate(_as_arr(fields["ops"])):
            result = _apply_one(_as_obj(inner), state)
            if not result.ok:
                assert isinstance(result, ApplyErr)
                # All-or-nothing: discard partial state, surface the inner failure.
                return _fail(BATCH_ABORTED, f"Batch aborted at inner op #{i}: {result.error.message}", i)
            assert isinstance(result, Ok)
            state = result.value
        return _ok(state)

    return _fail(KIND_MISMATCH, f"unrecognised op kind '{tag}'")


# ── Narrowing helpers (the decoded op fields are typed `Value`) ──────────────


def _as_str(v: Value) -> str:
    assert isinstance(v, str)
    return v


def _as_obj(v: Value) -> Obj:
    assert isinstance(v, Obj)
    return v


def _as_node(v: Value) -> Node:
    assert isinstance(v, Node)
    return v


def _as_arr(v: Value) -> list[Value]:
    assert isinstance(v, Arr)
    return v.items


# ── Apply-time §21 limits (Phase 2171) ───────────────────────────────────────
#
# The decoder bounds what ARRIVES; nothing bounded what an apply PRODUCES. A tree
# assembled op by op - a progressive stream of small frames, a replay, a driven
# session - grows past MAX_NODE_DEPTH or MAX_NODES without any single op looking
# unusual, and the result is a tree this host holds happily and no host can
# decode, including this one on the next round trip. Checking here names the op
# that crossed the line, at the moment it crossed it.
#
# The figures are the decoder's own (``fuaran_ui.limits``), counted the way the
# decoder counts them: every ``Node`` in the tree is one node and one level,
# wherever it sits - a layout child, a ``Switch`` case, an ``ErrorBoundary`` arm, a
# ``State`` alternative, a ``fallback``. The generic model holds a ``Node`` only
# where the decoder decoded one, so walking every ``Node`` value IS the decoder's
# count; a hand list of child positions would be a second definition free to drift.


def _nodes_in(value: Value) -> list[Node]:
    """Every outermost ``Node`` reachable from ``value`` without passing through one."""
    found: list[Node] = []
    stack: list[Value] = [value]
    while stack:
        current = stack.pop()
        if isinstance(current, Node):
            found.append(current)
        elif isinstance(current, Obj):
            stack.extend(current.fields.values())
        elif isinstance(current, Arr):
            stack.extend(current.items)
    return found


def _sub_nodes(node: Node) -> list[Node]:
    """The nodes one level below ``node``: those held by its kind and its envelope."""
    held = _nodes_in(node.kind)
    for extra in node.extras.values():
        held.extend(_nodes_in(extra))
    return held


def _tree_exceeds_limits(tree: Node) -> ApplyError | None:
    """The typed refusal when ``tree`` breaches MaxDepth or MaxNodes, else ``None``.

    One walk for both axes, ITERATIVE: §21.2 rule 5 binds every walk over a tree,
    and a recursive one would answer an in-memory tree deeper than the interpreter's
    stack with a ``RecursionError`` rather than the typed error. It stops at the first
    breach, so a hostile result costs at most MAX_NODES + 1 node visits.
    """
    count = 0
    stack: list[tuple[Node, int]] = [(tree, 1)]
    while stack:
        node, depth = stack.pop()
        count += 1
        if depth > MAX_NODE_DEPTH:
            return ApplyError(
                LIMIT_EXCEEDED,
                f"Applying this op would nest nodes at least {depth} levels deep, past the wire limit "
                f"MaxDepth = {MAX_NODE_DEPTH} (WIRE_FORMAT §21). The resulting tree would not decode on "
                "any host - flatten the nesting, or split the emission across trees.",
            )
        if count > MAX_NODES:
            return ApplyError(
                LIMIT_EXCEEDED,
                f"Applying this op would produce a tree of more than {MAX_NODES} nodes, past the wire "
                f"limit MaxNodes = {MAX_NODES} (WIRE_FORMAT §21). The resulting tree would not decode on "
                "any host - split the emission across trees.",
            )
        stack.extend((child, depth + 1) for child in _sub_nodes(node))
    return None


def _op_can_grow(op: Obj) -> bool:
    """Whether ``op`` can increase the tree's depth or node count.

    DERIVED FROM WHAT THE OP PUTS IN, not from a hand list: an op carrying any
    ``Node`` is checked - ``InsertChild``, ``ReplaceRoot``, an ``EditNode`` whose new
    kind holds children, an ``UpdateState`` attaching ``onLoading`` / ``onEmpty``, a
    ``Batch`` containing any of them. The derivation reads NODES, never ids, because
    a payload whose ids repeat has fewer ids than nodes. ``MoveNode`` carries no node
    and is checked anyway: moving one legal branch under the leaf of another stacks
    two depths that each passed. Everything else - ``UpdateProp``, ``ReplaceBinding``,
    ``UpdateStyle``, ``PatchStyle``, ``UpdateAccessibility``, ``UpdateTooltip``,
    ``RemoveNode``, ``ReorderChildren`` - cannot grow
    the tree, is not charged the walk, and still applies to a tree already over a limit
    it did not put there.
    """
    if op.tag == "MoveNode":
        return True
    if op.tag == "Batch":
        inner = op.fields.get("ops")
        return isinstance(inner, Arr) and any(isinstance(o, Obj) and _op_can_grow(o) for o in inner.items)
    return bool(_nodes_in(op))


# ── Apply-time id uniqueness (WIRE_FORMAT §8.1, Phase 2172) ──────────────────
#
# Every op addresses its target by id alone, so a tree that holds one id twice
# makes every later id-addressed op ambiguous. The decoder accepts a repeated id,
# and an apply could BUILD one from parts that each decoded cleanly: a
# ``ReplaceRoot`` whose payload repeats an id, an ``EditNode`` or ``UpdateState``
# whose new nodes collide with the rest of the tree, an ``InsertChild`` whose
# subtree repeats one.
#
# The check reads the RESULT and charges the op only for the ids it installed
# (every ``Node`` the op carries), over the same child surface every other id
# check here walks (``_all_ids``). That is what lets an ``EditNode`` restate the
# children it replaces and an ``UpdateState`` replace an alternative with one of
# the same id: the old node leaves as the new one arrives. A duplicate already
# present before the op is not the op's to refuse - the decoder admits such a
# tree, and refusing every later edit to it would strand a document the op did
# not break, the posture the limits guard takes toward a tree already over a
# limit.
#
# Cost: one walk of the result to count ids and one of the installed subtrees,
# paid only by an op that installs nodes. This host keeps no id index, so the
# rest of the tree must be walked to know what an installed id could collide with.


def _installed_duplicate(op: Obj, tree: Node) -> ApplyError | None:
    """The typed refusal when an id ``op`` installed is held twice in ``tree``, else ``None``."""
    installed = _nodes_in(op)
    if not installed:
        return None
    counts: dict[str, int] = {}
    for node_id in _all_ids(tree):
        counts[node_id] = counts.get(node_id, 0) + 1
    for node in installed:
        for node_id in _all_ids(node):
            if counts.get(node_id, 0) > 1:
                return ApplyError(
                    DUPLICATE_NODE_ID,
                    f"NodeId '{node_id}' is already present in the tree; ids must be unique.",
                )
    return None


# ── Public entry ─────────────────────────────────────────────────────────────


def apply(op: Obj, tree: Node) -> ApplyResult:
    """Apply a single decoded ``TreeOp`` to ``tree``.

    Returns :class:`~fuaran_ui.result.Ok` carrying the new tree, or
    :class:`ApplyErr` carrying a typed :class:`ApplyError`. Never throws; on any
    error the original ``tree`` is left untouched (revert is implicit). Fold across
    an op list to apply many, or wrap them in a ``Batch`` op for atomicity.

    An op that can grow the tree is checked on its RESULT against the WIRE_FORMAT
    §21 node limits (``MaxDepth`` 24, ``MaxNodes`` 100 000) and refused with
    ``LimitExceeded`` when it breaches one. A ``Batch`` is measured once, on the
    tree it produces, and refused whole with ``LimitExceeded`` (not ``BatchAborted``).

    An op that puts nodes in is then checked on its RESULT for an id it installed that
    the tree now holds twice, and refused with ``DuplicateNodeId`` (WIRE_FORMAT §8.1);
    a ``Batch`` is checked once, on the tree it produces.
    """
    result = _apply_one(op, tree)
    if isinstance(result, Ok) and _op_can_grow(op):
        breach = _tree_exceeds_limits(result.value)
        if breach is not None:
            return ApplyErr(breach)
    # After the limits: an op breaching both reports LimitExceeded (the limitsApply
    # corpus pins that order).
    if isinstance(result, Ok):
        duplicate = _installed_duplicate(op, result.value)
        if duplicate is not None:
            return ApplyErr(duplicate)
    return result
