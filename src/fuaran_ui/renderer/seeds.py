"""The ``Binding.State`` SEEDING pass — ``WIRE_FORMAT.md`` §24.4.

§24.1 says what a declared default resolves to *for the reader that carries it*.
§24.4 says what it means for every OTHER reader of the same slot: a
``Binding.State`` carrying a ``defaultValue`` DECLARES the value of its slot, so
a grid bound to ``$state.members`` and carrying the rows, beside a badge whose
``Transform`` derives over the same key and carries nothing, read the same rows.

It is a RENDER-parity obligation, not a codec one (§24.6): the bytes round-trip
identically with or without the rule, which is exactly why no codec family
catches a host that has not adopted it. A seed is *authored data* that travels
in the document — not store state — so resolving it costs this headless host no
session state, on the same reasoning that admitted declared-default resolution
in :func:`fuaran_ui.renderer.bindings.resolve_binding`.

The five rules, ported from the SPECIFICATION rather than from either reference
implementation, each answering a question two readers of one key raise that one
does not:

1. **Who declares** — any ``Binding.State`` with a PRESENT ``defaultValue``, in
   any slot. There is no separate declaration form and no new namespace.
2. **Precedence: host value > written value > seed.** A seed is the value of a
   slot before anything else has said anything, never an override. This host
   holds no written values, so it lays the seeds UNDER the caller's own
   ``sources`` and the caller wins every key it names.
3. **Order-independence** — seeding happens over the WHOLE tree before any
   binding resolves, so a badge that appears before the grid declaring the rows
   is not a special case and document order carries no meaning.
4. **Two declarations of one key** — a disagreement is ``FUARAN106`` (a
   validator concern, not this module's), but a renderer must still be
   deterministic and takes the FIRST declaration in tree order. An EMPTY
   declaration declares nothing: it is the value an unseeded slot already has.
5. **A host-reserved key is never seeded** — a seed is a tree-originated write,
   and §12's reserved ``host.`` namespace refuses those on every path.

The walk is TYPED BY THE GENERATED FIELD ROWS (Phase 2945), and a declaration is
a ``State`` standing where a row puts a binding. The walk carries each value's
declared type down from ``schema/generated.py`` (kinds, records, union cases, the
node envelope), so no hand-kept list of slots exists for a new binding-bearing
field to miss. Two rules follow from the types.

Rule 1 counts a default only where the slot can READ it: a ``State`` default the
slot's parser cannot read — a number or an object where a string is typed, a
string where a boolean is — declares nothing (§5, *An unreadable* ``defaultValue``
*is a VALUE*, rule 2; §24.9). At a ``Binding<str|bool|int|float>`` the default is
read as that scalar (``bindings._read_default``).

A LITERAL VALUE holds no declaration (Phase 3290). At a position the rows type as
``json`` — a custom node's prop, the value an ``Action.SetState`` writes, what a
``Static`` or a default carries at a ``Binding<json>`` — an object spelled like a
``State`` is data, and so is a member no row declares, which is carried and not
read. The walk enters neither.
"""

from __future__ import annotations

import json
from dataclasses import replace
from typing import cast

from ..canonical import encode_value, utf16_order_key
from ..model import Arr, Node, Obj, Value
from ..schema.decode import _decode_select_option_array, _Fail
from ..schema.generated import KIND_FIELDS, NODE_FIELDS, RECORD_FIELDS, UNION_CASE_FIELDS, F, T
from .bindings import BindingSources, BindingSourcesLike, _read_default, as_sources

#: The HOST-OWNED state namespace (§12). A tree-originated write naming one of
#: these keys is refused, so a tree-originated SEED naming one must be too.
HOST_RESERVED_STATE_PREFIX = "host."

#: A value the rows do not type, and the binding over one.
_JSON = T("json")
_BINDING_OF_JSON = T("union", "Binding", args=(_JSON,))

type BindingSeeds = dict[str, object]
type _SortedRows = tuple[tuple[str, T], ...]


def _can_carry_seed(t: T) -> bool:
    """Whether an IDL type can ever reach a ``Node`` or a ``Binding``."""
    if t.kind in ("node", "var", "record", "union"):
        return True
    if t.kind == "hosted":
        return True if t.wire_type is None else _can_carry_seed(t.wire_type)
    if t.kind in ("list", "map"):
        return t.of is not None and _can_carry_seed(t.of)
    return False


def _pre_sorted_rows(rows: tuple[F, ...]) -> _SortedRows:
    return tuple(sorted(((row.name, row.type) for row in rows if _can_carry_seed(row.type)), key=lambda pair: pair[0]))


_SORTED_KIND_FIELDS: dict[str, _SortedRows] = {
    tag: pre for tag, rows in KIND_FIELDS.items() if (pre := _pre_sorted_rows(rows))
}
_SORTED_NODE_FIELDS: _SortedRows = _pre_sorted_rows(NODE_FIELDS)
_SORTED_RECORD_FIELDS: dict[str, _SortedRows] = {
    name: pre for name, rows in RECORD_FIELDS.items() if (pre := _pre_sorted_rows(rows))
}
_SORTED_UNION_CASE_FIELDS: dict[tuple[str, str], _SortedRows] = {
    (u_name, c_tag): pre
    for u_name, cases in UNION_CASE_FIELDS.items()
    for c_tag, rows in cases.items()
    if (pre := _pre_sorted_rows(rows))
}


def collect_state_seeds(node: Node) -> BindingSeeds:
    """The value each ``$state.<key>`` slot carries before anything else has
    said anything — rule 1 filtered by rules 4 and 5.

    Empty when the tree declares nothing.
    """
    seeds: BindingSeeds = {}
    _walk_node(node, seeds)
    return seeds


def with_state_seeds(node: Node, sources: BindingSourcesLike | None) -> BindingSources:
    """Lay a tree's seeds UNDER a caller's own binding sources (rule 2: the
    caller wins every key it names).

    The caller's mapping is never mutated — a host may reuse one across renders,
    and a pass that wrote into it would leak the first tree's declarations into
    the second tree's render.

    Phase 1663 — seeding touches ``values`` and NOTHING else: the caller's host
    instant and ambient locale ride through untouched, because seeding lays
    tree-declared values under the caller's and has no business with the
    caller's clock. Returning the widened record (rather than the bare map this
    took and answered before) is what makes that structural instead of
    remembered — a merge written as a dict splat would have dropped both
    silently.
    """
    normalised = as_sources(sources)
    seeds = collect_state_seeds(node)
    if not seeds:
        return normalised
    merged: BindingSeeds = dict(seeds)
    merged.update(normalised.values)
    return replace(normalised, values=merged)


def _walk_node(node: Node, seeds: BindingSeeds) -> None:
    """Type a node by its kind's rows and its envelope's."""
    _walk_fields(node.kind.fields, _SORTED_KIND_FIELDS.get(node.kind.tag or "", ()), None, seeds)
    _walk_fields(node.extras, _SORTED_NODE_FIELDS, None, seeds)


def _walk_fields(fields: dict[str, Value], rows: _SortedRows, arg: T | None, seeds: BindingSeeds) -> None:
    """Each member at the type its row declares (a union's type variable bound to
    ``arg``). A member no row declares is carried, not read, so it is not walked.

    Object members are visited in SORTED KEY ORDER — the canonical document's
    own member order, which the encoder reproduces — so "first in tree order" is
    a property of the BYTES rather than of this host's dict construction order.
    Array order is the wire's own and is honoured as it stands.

    ``rows`` is pre-filtered to seed-capable fields and pre-sorted by field name
    once at import time, eliminating per-object dict rebuilds and key sorts.
    """
    if not fields or not rows:
        return
    if arg is None:
        for name, declared in rows:
            if name in fields:
                _walk_typed(fields[name], declared, seeds)
    else:
        for name, declared in rows:
            if name in fields:
                _walk_typed(fields[name], _bind(declared, arg), seeds)


def _walk_typed(value: Value, t: T, seeds: BindingSeeds) -> None:
    """Descend one value at the type its position declares. A literal value, and a
    value whose shape is not the one ``t`` describes, holds no declaration."""
    if t.kind == "json":
        return
    if isinstance(value, Node):
        _walk_node(value, seeds)
    elif t.kind == "hosted":
        # A host-surface member is read as its wire type; one the rows state only as `json`
        # (a Transform's source, a Range's value, an I18n argument) is a binding where it is
        # spelled as one, over a value the rows do not type.
        _walk_typed(value, t.wire_type or _BINDING_OF_JSON, seeds)
    elif t.kind == "list" and t.of is not None and isinstance(value, Arr):
        for item in value.items:
            _walk_typed(item, t.of, seeds)
    elif t.kind == "map" and t.of is not None and isinstance(value, Obj):
        for name in sorted(value.fields, key=utf16_order_key):
            _walk_typed(value.fields[name], t.of, seeds)
    elif t.kind == "record" and isinstance(value, Obj) and t.name is not None:
        _walk_fields(value.fields, _SORTED_RECORD_FIELDS.get(t.name, ()), None, seeds)
    elif t.kind == "union" and isinstance(value, Obj) and t.name is not None:
        arg = t.args[0] if len(t.args) == 1 else None
        if arg is not None and arg.kind == "hosted" and arg.wire_type is None:
            arg = _JSON  # what a binding over a host's value carries is data.
        if arg is not None and t.name == "Binding" and value.tag == "State":
            _walk_state(value, arg, seeds)
        else:
            _walk_fields(value.fields, _SORTED_UNION_CASE_FIELDS.get((t.name, value.tag or ""), ()), arg, seeds)


def _walk_state(obj: Obj, arg: T, seeds: BindingSeeds) -> None:
    """A ``State`` at a typed position: its default seeds only where the slot can
    read it. An unreadable default declares nothing and is not walked into — it
    resolves to nothing, so nothing inside it is a declaration."""
    if "defaultValue" not in obj.fields:
        return
    readable, read = _read_seed(arg, obj.fields["defaultValue"])
    if readable:
        _record(obj, cast(Value, read), seeds)
        _walk_typed(cast(Value, read), arg, seeds)


def _read_seed(slot: T, declared: Value) -> tuple[bool, object]:
    """A declared default as a typed slot reads it: the scalar slots by :func:`_read_default`,
    and the options slot (a ``Binding<SelectOption list>``) by the decoder's own option-list
    reader when the default is a ``Static`` envelope (§24.9, Phase 2960).

    The decoder carries such a default as written, because its parser reads a bare list there.
    The envelope seeds the list it wraps, in the typed form the same list written bare decodes
    to (a bare-string row is the option object), and nothing when the wrapped value is not an
    option list. The envelope object itself is never a seed.
    """
    if _is_select_option_list(slot) and isinstance(declared, Obj) and declared.tag == "Static":
        if "value" not in declared.fields:
            return False, None
        try:
            raw = json.loads(encode_value(declared.fields["value"]))
            return True, _decode_select_option_array(raw, "$.defaultValue.value")
        except _Fail:
            return False, None
    return _read_default(slot.kind, declared)


def _is_select_option_list(t: T) -> bool:
    return t.kind == "list" and t.of is not None and t.of.kind == "record" and t.of.name == "SelectOption"


def _has_var(t: T) -> bool:
    if t.kind == "var":
        return True
    if t.of is not None and _has_var(t.of):
        return True
    if t.wire_type is not None and _has_var(t.wire_type):
        return True
    return any(_has_var(a) for a in t.args)


def _bind(t: T, arg: T | None) -> T:
    """``t`` with a union's type variable replaced by ``arg``."""
    if arg is None or not _has_var(t):
        return t
    if t.kind == "var":
        return arg
    return replace(
        t,
        of=_bind(t.of, arg) if t.of is not None else None,
        args=tuple(_bind(a, arg) for a in t.args),
        wire_type=_bind(t.wire_type, arg) if t.wire_type is not None else None,
    )


def _record(obj: Obj, declared: Value, seeds: BindingSeeds) -> None:
    """Apply rules 1, 4 and 5 to one ``Binding.State`` object whose default, as
    its slot reads it, is declared."""
    key = obj.fields.get("key")
    if not isinstance(key, str):
        return
    if key.startswith(HOST_RESERVED_STATE_PREFIX):
        return  # rule 5.
    if _is_empty_declaration(declared):
        return  # rule 4 — an empty declaration declares nothing.
    if key in seeds:
        return  # rule 4 — the FIRST declaration in tree order wins.
    seeds[key] = declared


def _is_empty_declaration(value: Value) -> bool:
    """The EMPTY table, which is what a seed must not be.

    ``"defaultValue": []`` is the identity of the seeding lattice, not a claim
    about content: an unseeded slot already resolves to the empty table, so an
    empty declaration adds nothing an absent one does not already say. Both
    consequences are load-bearing rather than tidy. It must not WIN the
    first-declaration race — ``{"$type":"State","key":k,"defaultValue":[]}`` is
    how a ``Transform`` source slot says "I read this key and carry no data of
    my own", so a badge spelling it before the grid that carries the rows would
    otherwise seed the slot EMPTY and make rule 3 false. And it must not
    CONFLICT, or that same pair would raise ``FUARAN106`` against the grid
    beside it — an Error on the very document the seeding rule exists to make
    work.
    """
    if isinstance(value, Arr):
        return not value.items
    if isinstance(value, Obj):
        # The canonical columnar spelling of the same nothing.
        columns = value.fields.get("columns")
        if isinstance(columns, Obj):
            return not columns.fields
    return False
