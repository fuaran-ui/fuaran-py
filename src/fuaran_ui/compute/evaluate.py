"""The compute-layer host resolver — a wire-declared compute graph → derived values.

A data-bearing node (``DataGrid`` / ``Chart`` / ``Table`` / ``Metric``) may carry a
``Binding.Transform`` ``source``: an embedded ``DataSource`` + a ``Transform`` pipeline
+ optional ``parameters`` bound to the host state store. This module is the Python leg
of the F# ``BindingResolver`` compute path (Phases 282/283, TS parity 284): it resolves
the params from a host ``state`` map, evaluates the pipeline via the corpus-certified
:func:`~fuaran_ui.dataframe.eval_pipeline`, and yields the derived rows.

Semantics pinned to the reference host:

* **Parameter resolution.** Each ``parameters`` entry binds a ``Param`` name to a scalar
  source (``Filter`` / ``Selection`` / ``State`` / ``Static``) resolved against ``state``.
  Resolution is three-valued (:data:`ParamResolution`): a scalar cell, *unbound*, or a
  **non-scalar** source — a structured value in a scalar slot, e.g. a whole row written
  into a ``field``-less ``Selection``. The last is a named failure, matching the reference
  hosts' ``Transform param '<name>' resolved to a non-scalar value``; boxing it to a NULL
  cell would prune or match nothing and read as empty data rather than a broken binding.
* **Declared defaults seed the param.** An unwritten ``Selection`` (0.2.9) / ``Filter``
  (0.2.0) / ``State`` binding falls back to its own ``defaultValue`` — so the param is
  *bound* and its filter is evaluated, not pruned. This is the pre-selected-row /
  pre-selected-filter mechanism: resolution-time defaulting, no store seeding. A
  ``Selection`` reads ``nodeId`` (its identity key) and a declared ``field`` projects
  that column off the written row.
* **Lenient filter pruning.** A ``Filter`` step referencing an *unbound* param is dropped
  ("an unset filter is no constraint") — the one host-side leniency; the core evaluator
  stays strict, so a bound param substitutes to its literal and an unbound param that
  reaches a non-filter step is a named ``UNBOUND_PARAM`` failure, never a guess.
* **LIST params (Phase 610 / fuaran-core#91).** A ``params`` entry whose ``from`` binding
  resolves to an ARRAY of scalars is a **list param** — a multi-select chip's selection —
  and the pipeline reads it through the membership test's ``param`` form
  (``InParam``, wire ``{"$type":"in","expr":…,"param":…}``). Three rules, and each is
  observable:

  1. It resolves by **SUBSTITUTION, not through the evaluation env**:
     :func:`substitute_list_params` rewrites every bound ``InParam`` to the literal
     ``InList`` form *before* the prune and *before* evaluation, which is why the
     evaluator's ``InParam`` arm is a strict ``UNBOUND_PARAM`` error rather than a
     lookup. A pipeline reaching the evaluator with an ``InParam`` still in it names an
     unbound param and fails loudly rather than passing silently.
  2. An **EMPTY selection is UNBOUND**, never ``InList(x, [])``: the dependent ``filter``
     step prunes under the same lenient "unset ⇒ no constraint" rule an unset scalar chip
     already gets, so deselecting everything shows the **unfiltered** table rather than an
     empty one. "Nothing selected" is the absence of a constraint, not a constraint no row
     satisfies.
  3. A **kind mismatch reaches the strict refusal**: a list bound to a name the pipeline
     reads as a scalar ``Param``, or a scalar bound to one it reads as an ``InParam``,
     substitutes nothing — and because the name IS bound (just to the other kind) the
     prune does not fire either, so the surviving hole reaches the evaluator's
     ``UNBOUND_PARAM``. Never a silent wrong scoping.

  One ``_expr_param_names``-driven prune covers both param kinds with no second rule: a
  substituted step names no param at all, while an unsubstituted one still names its own —
  and the reactivity edge is derived from the same walk.
* **Embedded only.** A ``Ref`` source is ``UNRESOLVED_SOURCE`` (Phase 282 evaluates
  embedded sources), matching the reference.
* **Output shape.** Rows are ``list[dict[str, object]]`` keyed by column name, a null cell
  boxed to ``None`` — the F# ``cellToObj`` row projection.
"""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from typing import Literal, cast

from .._core.dataframe.codec import _float_value, _shown_value
from ..canonical import encode_value
from ..dataframe import (
    ApplyFn,
    Binary,
    Case,
    Cast,
    Cell,
    Coalesce,
    ColExpr,
    Convert,
    Derive,
    Embedded,
    EvalError,
    Filter,
    InList,
    InParam,
    IsNull,
    Lit,
    Not,
    Param,
    Quotient,
    Rounded,
    Rounding,
    Table,
    Transform,
    cell_bool,
    cell_float,
    cell_int,
    cell_str,
    decode_pipeline,
    decode_source,
    eval_pipeline,
)
from ..dataframe.model import NOT_JSON, NULL, UNRESOLVED_SOURCE, is_null
from ..model import Arr, Node, Obj, Value
from ..ops.enumeration import KEYED, walk

# ── result ────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class ComputeOk:
    """Derived rows from a compute graph — column-name-keyed dicts (null cell → ``None``)."""

    rows: list[dict[str, object]]
    ok: Literal[True] = True


@dataclass(frozen=True)
class ComputeErr:
    """A named compute failure (decode, unresolved source, unbound param, eval error)."""

    error: EvalError
    ok: Literal[False] = False


type ComputeResult = ComputeOk | ComputeErr


# ── scalars + param resolution ───────────────────────────────────────────────
#
# Param resolution is THREE-valued, not two: the reference hosts split it into a
# ``Resolution`` (Resolved / NotResolved) and a scalar projection
# (``value_to_cell`` / ``objToCell``) whose failure is a loud error. Collapsing
# the two — as a ``Cell | None`` return must — boxes a structured value to the
# NULL cell, which then prunes or matches nothing and reads as *empty data*
# rather than a *broken binding*. Hence the tagged union below.


@dataclass(frozen=True)
class ParamResolved:
    """The param's source resolved to a scalar cell (JSON null included — the NULL cell)."""

    cell: Cell
    kind: Literal["resolved"] = "resolved"


@dataclass(frozen=True)
class ParamUnbound:
    """The param's source is unwritten and declares no default — the filter-pruning trigger."""

    kind: Literal["unbound"] = "unbound"


@dataclass(frozen=True)
class ParamResolvedList:
    """The param's source resolved to a NON-EMPTY list of scalar cells — a LIST param
    (Phase 610), the multi-select chip's selection. Resolved by substitution into the
    pipeline's ``InParam`` occurrences, never placed in the scalar evaluation env.

    An EMPTY list never lands here: it is :class:`ParamUnbound`, so its filter prunes
    and the unfiltered table shows."""

    cells: list[Cell]
    kind: Literal["resolvedList"] = "resolvedList"


@dataclass(frozen=True)
class ParamNonScalar:
    """The param's source resolved to a STRUCTURED value, which has no scalar form.

    The loud twin of the reference hosts' ``value_to_cell`` / ``objToCell``
    returning nothing — e.g. a row ``Obj`` written by a grid row-click into a
    ``field``-less ``Selection`` slot. ``detail`` carries the cross-host message
    verbatim."""

    detail: str
    kind: Literal["nonScalar"] = "nonScalar"


type ParamResolution = ParamResolved | ParamResolvedList | ParamUnbound | ParamNonScalar


def _param_words(name: str, field: str | None) -> str:
    """A parameter as an error names it."""
    return f"Transform param '{name}'" if field is None else f"Transform param '{name}' field '{field}'"


def _scalar_cell(value: object) -> Cell | None:
    """The scalar cell for a resolved value, or ``None`` when it has no scalar form.
    JSON null / an absent value IS a scalar (the NULL cell, per the reference
    ``JVal::Null → Cell::Null``); a structured ``Obj`` / ``Arr`` / host record is not."""
    if value is None:
        return NULL
    if isinstance(value, bool):
        return cell_bool(value)
    if isinstance(value, int):
        return cell_int(value)
    if isinstance(value, float):
        return cell_float(value)
    if isinstance(value, str):
        return cell_str(value)
    return None


def _list_cells(value: object) -> list[Cell] | None:
    """Coerce a resolved LIST to cells for a Transform LIST param (Phase 610).

    Accepts BOTH representations the store legitimately holds — a raw Python ``list``
    (a host that hands the renderer parsed JSON) and a structural ``Arr`` (a value read
    off the tree, e.g. a binding's carried ``defaultValue``) — for the same reason
    :func:`_lift_store_value` does. Element coercion is :func:`_scalar_cell`'s, so a list
    element and a scalar param cannot disagree about what a value means; a non-list, or a
    list holding a non-scalar item, is ``None`` and stays the loud non-scalar error."""
    if isinstance(value, Arr):
        items: list[object] = list(value.items)
    elif isinstance(value, list):
        items = list(value)
    else:
        return None
    cells: list[Cell] = []
    for item in items:
        cell = _scalar_cell(item)
        if cell is None:
            return None
        cells.append(cell)
    return cells


def _scalar_to_cell(whose: str, value: object) -> ParamResolution:
    """A resolved param source as a param resolution: a scalar cell, a LIST of scalar
    cells (Phase 610), *unbound*, or the loud non-scalar failure.

    The scalar reading is tried first, exactly as the reference hosts do, so nothing
    about an existing scalar param changes. An EMPTY list is :class:`ParamUnbound`, not
    an empty membership set — deselecting everything is the absence of a constraint."""
    cell = _scalar_cell(value)
    if cell is not None:
        return ParamResolved(cell)
    cells = _list_cells(value)
    if cells is None:
        return ParamNonScalar(f"{whose} resolved to a non-scalar value")
    if not cells:
        return ParamUnbound()
    return ParamResolvedList(cells)


def _culprit(fault: OverflowError | ValueError, value: object) -> int | None:
    """The whole number past the range of a float that a value is, or holds, and that explains
    ``fault``: any such number an overflow, and only one too long to print a ``ValueError``."""
    limit = sys.get_int_max_str_digits() if isinstance(fault, ValueError) else None
    seen: set[int] = set()
    pending = [value]
    while pending:
        v = pending.pop()
        if isinstance(v, int):
            if _float_value(v) is None and (limit is None or (limit > 0 and abs(v) >= 10**limit)):
                return v
        elif id(v) not in seen:
            seen.add(id(v))
            if isinstance(v, (list, tuple)):
                pending.extend(v)
            elif isinstance(v, dict):
                pending.extend(v.values())
            elif isinstance(v, Arr):
                pending.extend(v.items)
            elif isinstance(v, Obj):
                pending.extend(v.fields.values())
    return None


# A host state store: parameter name → its current scalar value.
type ComputeState = dict[str, object]


class _Unset:
    """Nobody has written the source, and it declares no default."""


_UNSET = _Unset()


def _member(value: object, name: str) -> object:
    """One member of an object a store or a tree holds; ``None`` when it has no such member,
    and :data:`_UNSET` when the value is no object."""
    if isinstance(value, Obj):
        return value.fields.get(name)
    if isinstance(value, dict):
        return cast("dict[str, object]", value).get(name)
    return _UNSET


def _source_value(binding: Value, state: ComputeState) -> object:
    """What a parameter's ``from`` binding holds, or :data:`_UNSET`.

    The written host value wins, and an unwritten binding falls back to its own declared
    ``defaultValue``. ``Selection`` keys on ``nodeId`` (the binding's identity key — the
    accessor sentinel is off the wire since 0.2.0), ``Filter`` on ``name``, ``State`` on
    ``key``. A ``Selection``'s own ``field`` (0.2.10) names the column to read off the
    stored ROW — a grid's row-click writes the whole row — and leaves a value that is not
    a row as it is."""
    if not isinstance(binding, Obj):
        return _UNSET
    if binding.tag == "Static":
        return binding.fields.get("value")
    slot = {"Filter": "name", "Selection": "nodeId", "State": "key"}.get(binding.tag or "")
    if slot is None:
        return _UNSET
    key = binding.fields.get(slot)
    if isinstance(key, str) and key in state:
        held = state[key]
        column = binding.fields.get("field") if binding.tag == "Selection" else None
        projected = _member(held, column) if isinstance(column, str) else _UNSET
        return held if projected is _UNSET else projected
    return binding.fields.get("defaultValue", _UNSET)


def resolve_param_binding(name: str, binding: Value, state: ComputeState, field: str | None = None) -> ParamResolution:
    """Resolve parameter ``name``'s ``from`` binding against the host ``state`` store.

    Mirrors the reference hosts' ``resolve`` + scalar projection: an unwritten binding
    that declares no default is :class:`ParamUnbound` (the filter-pruning trigger), and a
    source that resolves to a structured value is :class:`ParamNonScalar`, never a
    silently-boxed NULL cell.

    ``field`` (WIRE_FORMAT 3.3, Phase 3255) names the one member of the value the
    parameter takes. No such member, and a null in either place, leave the parameter
    unbound; a value that is no object is the loud error."""
    whose = _param_words(name, field)
    value = _source_value(binding, state)
    if field is not None and value is not None and value is not _UNSET:
        value = _member(value, field)
        if value is _UNSET:
            return ParamNonScalar(f"{whose} reads a value that is not an object")
    if value is _UNSET or (field is not None and value is None):
        return ParamUnbound()
    return _scalar_to_cell(whose, value)


# ── param names / substitution / pruning ─────────────────────────────────────


def _expr_param_names(expr: ColExpr) -> set[str]:
    if isinstance(expr, Param):
        return {expr.name}
    if isinstance(expr, Binary):
        return _expr_param_names(expr.left) | _expr_param_names(expr.right)
    if isinstance(expr, Not):
        return _expr_param_names(expr.expr)
    if isinstance(expr, Coalesce):
        return set().union(*(_expr_param_names(x) for x in expr.exprs)) if expr.exprs else set()
    if isinstance(expr, Case):
        names: set[str] = _expr_param_names(expr.else_expr)
        for when_e, then_e in expr.cases:
            names |= _expr_param_names(when_e) | _expr_param_names(then_e)
        return names
    if isinstance(expr, Cast):
        return _expr_param_names(expr.expr)
    if isinstance(expr, ApplyFn):
        return set().union(*(_expr_param_names(x) for x in expr.args)) if expr.args else set()
    if isinstance(expr, InList):
        return (
            _expr_param_names(expr.expr).union(*(_expr_param_names(x) for x in expr.items))
            if expr.items
            else _expr_param_names(expr.expr)
        )
    if isinstance(expr, InParam):
        # A LIST param shares the scalar params' namespace: the prune and the reactivity
        # edge are both derived from this one walk.
        return _expr_param_names(expr.expr) | {expr.param}
    if isinstance(expr, IsNull):
        return _expr_param_names(expr.expr)
    if isinstance(expr, Quotient):
        return _expr_param_names(expr.dividend) | _expr_param_names(expr.divisor) | _rounding_param_names(expr.rounding)
    if isinstance(expr, Rounded):
        return _expr_param_names(expr.expr) | _rounding_param_names(expr.rounding)
    if isinstance(expr, Convert):
        return _expr_param_names(expr.expr)
    return set()  # Col, Lit


def _rounding_param_names(rounding: Rounding) -> set[str]:
    return {rounding.scale.name} if isinstance(rounding.scale, Param) else set()


def _bind_scale(rounding: Rounding, env: dict[str, Cell]) -> Rounding:
    """A rounding's scale slot bound from ``env`` — only to an ``int`` cell, as the reference's
    ``bindScale`` binds it; a cell of another shape leaves the param, so evaluation names the
    slot (Phase 2001)."""
    if isinstance(rounding.scale, Param):
        cell = env.get(rounding.scale.name)
        if cell is not None and cell.kind == "int" and isinstance(cell.value, int):
            return Rounding(cell.value, rounding.mode)
    return rounding


def _substitute_expr(expr: ColExpr, env: dict[str, Cell]) -> ColExpr:
    if isinstance(expr, Param):
        return Lit(env[expr.name]) if expr.name in env else expr
    if isinstance(expr, Binary):
        return Binary(expr.op, _substitute_expr(expr.left, env), _substitute_expr(expr.right, env))
    if isinstance(expr, Not):
        return Not(_substitute_expr(expr.expr, env))
    if isinstance(expr, Coalesce):
        return Coalesce([_substitute_expr(x, env) for x in expr.exprs])
    if isinstance(expr, Case):
        return Case(
            [(_substitute_expr(w, env), _substitute_expr(t, env)) for w, t in expr.cases],
            _substitute_expr(expr.else_expr, env),
        )
    if isinstance(expr, Cast):
        return Cast(expr.type, _substitute_expr(expr.expr, env))
    if isinstance(expr, ApplyFn):
        return ApplyFn(expr.fn, [_substitute_expr(x, env) for x in expr.args])
    if isinstance(expr, InList):
        return InList(_substitute_expr(expr.expr, env), [_substitute_expr(x, env) for x in expr.items])
    if isinstance(expr, InParam):
        # A scalar env never binds a LIST param — that is `_substitute_list_params_expr`'s
        # job, and conflating them is what would silently scope a grid by the wrong kind.
        return InParam(_substitute_expr(expr.expr, env), expr.param)
    if isinstance(expr, IsNull):
        return IsNull(_substitute_expr(expr.expr, env))
    if isinstance(expr, Quotient):
        return Quotient(
            _substitute_expr(expr.dividend, env),
            _substitute_expr(expr.divisor, env),
            _bind_scale(expr.rounding, env),
        )
    if isinstance(expr, Rounded):
        return Rounded(_substitute_expr(expr.expr, env), _bind_scale(expr.rounding, env))
    if isinstance(expr, Convert):
        return Convert(_substitute_expr(expr.expr, env), expr.unit)
    return expr  # Col, Lit


def _substitute_list_params_expr(expr: ColExpr, list_env: dict[str, list[Cell]]) -> ColExpr:
    """Rewrite every ``InParam`` bound in ``list_env`` to the literal ``InList`` form —
    the Python mirror of the reference ``Transform.substituteListParams`` (Phase 610).

    An UNBOUND ``InParam`` is left intact on purpose: the caller's prune then sees it
    still naming its own param, which is why one prune covers both param kinds."""
    if isinstance(expr, InParam):
        inner = _substitute_list_params_expr(expr.expr, list_env)
        cells = list_env.get(expr.param)
        if cells is None:
            return InParam(inner, expr.param)
        return InList(inner, [Lit(c) for c in cells])
    if isinstance(expr, Binary):
        return Binary(
            expr.op,
            _substitute_list_params_expr(expr.left, list_env),
            _substitute_list_params_expr(expr.right, list_env),
        )
    if isinstance(expr, Not):
        return Not(_substitute_list_params_expr(expr.expr, list_env))
    if isinstance(expr, Coalesce):
        return Coalesce([_substitute_list_params_expr(x, list_env) for x in expr.exprs])
    if isinstance(expr, Case):
        return Case(
            [
                (_substitute_list_params_expr(w, list_env), _substitute_list_params_expr(t, list_env))
                for w, t in expr.cases
            ],
            _substitute_list_params_expr(expr.else_expr, list_env),
        )
    if isinstance(expr, Cast):
        return Cast(expr.type, _substitute_list_params_expr(expr.expr, list_env))
    if isinstance(expr, ApplyFn):
        return ApplyFn(expr.fn, [_substitute_list_params_expr(x, list_env) for x in expr.args])
    if isinstance(expr, InList):
        return InList(
            _substitute_list_params_expr(expr.expr, list_env),
            [_substitute_list_params_expr(x, list_env) for x in expr.items],
        )
    if isinstance(expr, IsNull):
        return IsNull(_substitute_list_params_expr(expr.expr, list_env))
    if isinstance(expr, Quotient):
        return Quotient(
            _substitute_list_params_expr(expr.dividend, list_env),
            _substitute_list_params_expr(expr.divisor, list_env),
            expr.rounding,
        )
    if isinstance(expr, Rounded):
        return Rounded(_substitute_list_params_expr(expr.expr, list_env), expr.rounding)
    if isinstance(expr, Convert):
        return Convert(_substitute_list_params_expr(expr.expr, list_env), expr.unit)
    return expr  # Col, Lit, Param


def substitute_list_params(pipeline: list[Transform], list_env: dict[str, list[Cell]]) -> list[Transform]:
    """Substitute every bound LIST param through a whole pipeline (Phase 610).

    Only ``filter`` / ``derive`` carry a ``ColExpr``; every other step is returned
    unchanged. Public because the substitution IS the resolution rule — a host driving
    a pipeline itself owes the same rewrite before it evaluates."""
    out: list[Transform] = []
    for step in pipeline:
        if isinstance(step, Filter):
            out.append(Filter(_substitute_list_params_expr(step.pred, list_env)))
        elif isinstance(step, Derive):
            out.append(Derive(step.name, _substitute_list_params_expr(step.expr, list_env)))
        else:
            out.append(step)
    return out


def _prune_and_substitute(
    pipeline: list[Transform],
    env: dict[str, Cell],
    list_env: dict[str, list[Cell]] | None = None,
    unbound: set[str] | None = None,
) -> list[Transform]:
    """Substitute bound LIST params, drop filters naming a DECLARED-but-unresolved
    param, then substitute bound scalar params.

    The ORDER is the rule (Phase 610): a substituted ``InParam`` becomes an ``InList``
    and so names no param at all, while an unresolved one survives naming its own and is
    caught by the prune — one rule, both param kinds. A name bound to the *other* kind
    counts as bound here, so its surviving hole is NOT pruned and reaches the evaluator's
    strict ``UNBOUND_PARAM`` rather than being silently dropped.

    **The prune keys on ``unbound`` — the DECLARED names that failed to resolve — and
    not on the complement of the resolved env** (Phase 1654, normalising to the F#/TS
    reading). The two agree on every well-formed document and differ on exactly one
    shape: a filter naming a param that appears in NO ``params`` entry at all.

    * Under the complement rule this host used, that name is "not bound", so the filter
      is PRUNED — the grid silently shows unfiltered rows.
    * Under the declared-set rule the reference pair uses, the name was never declared,
      so it is not unresolved either; the filter survives and reaches the evaluator's
      strict ``UNBOUND_PARAM``.

    The reference reading is right, and not merely normative-because-two-hosts-agree.
    Leniency here has a stated purpose — an unset filter chip means "no constraint" —
    and it is a statement about a control the document DECLARED and the host could not
    resolve. A name with no declaration is not an unset control; it is a document that
    refers to something that does not exist, which is a defect, and answering a defect
    with silently-unfiltered rows is the worst of the available answers: the caller sees
    plausible data. No corpus fixture reaches this shape (every fixture is well-formed),
    which is exactly why it went unnoticed and why it would have surfaced first as a
    cross-host disagreement rather than as a failure anywhere.

    ``unbound`` defaults to the complement of the resolved names, preserving the old
    behaviour for a caller that cannot distinguish the two sets — but the one caller in
    this package passes the declared set, and a new caller that cannot should ask why."""
    list_env = list_env or {}
    if list_env:
        pipeline = substitute_list_params(pipeline, list_env)
    bound = set(env) | set(list_env)
    out: list[Transform] = []
    for step in pipeline:
        if isinstance(step, Filter):
            names = _expr_param_names(step.pred)
            unresolved = (names - bound) if unbound is None else (names & unbound)
            if unresolved:
                continue  # declared-but-unset filter → no constraint (host leniency)
            out.append(Filter(_substitute_expr(step.pred, env)))
        elif isinstance(step, Derive):
            out.append(Derive(step.name, _substitute_expr(step.expr, env)))
        else:
            out.append(step)
    return out


# ── row projection ────────────────────────────────────────────────────────────


def rows_of(table: Table) -> list[dict[str, object]]:
    """Project a :class:`Table` to column-name-keyed rows (null cell → ``None``)."""
    by_name = {c.name: c for c in table.columns}
    count = len(table.columns[0].cells) if table.columns else 0
    rows: list[dict[str, object]] = []
    for i in range(count):
        row: dict[str, object] = {}
        for name, _ in table.schema:
            col = by_name.get(name)
            cell = col.cells[i] if col is not None and i < len(col.cells) else NULL
            row[name] = None if is_null(cell) else cell.value
        rows.append(row)
    return rows


# ── the resolver ──────────────────────────────────────────────────────────────


# fuaran#818 — the preserved LIVE Transform-source tags, each with its store
# identity key. A live source resolves against the flat state store first
# (subscription semantics' evaluation-time analogue), then falls back to the
# binding's carried defaultValue (the decode-time initial snapshot), then the
# empty table (a Selection / Query with nothing yet — zero rows).
_LIVE_SOURCE_KEYS = {"State": "key", "Selection": "nodeId", "Query": "name"}


def _transpose_row_major(data: object) -> object:
    """Row-major rows (a list of row dicts) transpose to the canonical columnar
    ``{"columns": …}`` shape — FIRST-row key set (sorted ordinal), absent cells
    ``None`` — the same fuaran#815 normalisation the decode-time snapshot used.
    Anything else passes through untouched."""
    if isinstance(data, list) and data and isinstance(data[0], dict):
        rows = data
        columns = {k: [row.get(k) if isinstance(row, dict) else None for row in rows] for k in sorted(data[0])}
        return {"columns": columns}
    return data


def _lift_store_value(raw: object) -> object:
    """Lift a store value to the raw JSON shape the columnar codec reads.

    The store legitimately holds values in EITHER representation, and this
    function is the one place that has to know it. A host that hands the
    renderer parsed JSON puts ``list``/``dict`` in the store; the tree's own
    values — a ``defaultValue`` returned by ``resolve_binding``, and since
    §24.4 a SEED laid under the host's sources — are structural ``Arr`` / ``Obj``
    model values. Before seeding, a structural value could only reach here if a
    host deliberately put one there; seeding makes it the PRIMARY path for the
    charter's own pair, so it stops being a corner.

    ``encode_value`` is the same conversion the ``defaultValue`` fallback below
    already performs, applied one step earlier so both entry points agree.
    """
    if isinstance(raw, (Arr, Obj)):
        return json.loads(encode_value(raw))
    return raw


def _stored_source(source_value: Obj, state: ComputeState) -> object:
    """What the host store holds for a live source, or ``None``."""
    key = source_value.fields.get(_LIVE_SOURCE_KEYS[source_value.tag or ""])
    return state.get(key) if isinstance(key, str) else None


def _live_source(source_value: Obj, state: ComputeState) -> object:
    """Materialise a live source's current data as raw columnar JSON: the
    host-seeded store value when present, else the carried defaultValue, else
    the empty table."""
    raw: object | None = _lift_store_value(_stored_source(source_value, state))
    if raw is None:
        dv = source_value.fields.get("defaultValue")
        raw = json.loads(encode_value(dv)) if dv is not None else None
    if raw is None:
        return {"columns": {}}
    return _transpose_row_major(raw)


def _param_refusal(
    fault: OverflowError | ValueError, pipeline: list[Transform], params: dict[str, tuple[str, list[Cell]]]
) -> str | None:
    """The refusal for the first parameter the pipeline reads whose number explains ``fault``, or
    ``None``. ``params`` is each resolved parameter's words and its cells, by name."""
    read: set[str] = set()
    for step in pipeline:
        if isinstance(step, Filter):
            read |= _expr_param_names(step.pred)
        elif isinstance(step, Derive):
            read |= _expr_param_names(step.expr)
    for name, (whose, cells) in params.items():
        number = _culprit(fault, [c.value for c in cells]) if name in read else None
        if number is not None:
            return f"{whose} holds {_shown_value(number)}"
    return None


def evaluate_transform(transform: Obj, state: ComputeState) -> ComputeResult:
    """Evaluate one decoded ``Binding.Transform`` against the host ``state`` store."""
    source_value = transform.fields.get("source")
    pipeline_value = transform.fields.get("pipeline")
    if source_value is None or pipeline_value is None:
        return ComputeErr(EvalError("TYPE_ERROR", "Transform binding missing 'source' or 'pipeline'"))

    if isinstance(source_value, Obj) and source_value.tag in _LIVE_SOURCE_KEYS:
        # fuaran#818 — a preserved LIVE source: evaluate over the CURRENT data
        # (host-seeded store value, else the initial snapshot). A non-tabular
        # live value surfaces the columnar codec's own didactic — loud, never a
        # silent wrong value.
        try:
            live = json.dumps(_live_source(source_value, state), separators=(",", ":"))
        except (OverflowError, ValueError) as fault:
            number = _culprit(fault, _stored_source(source_value, state))
            if number is None:
                raise
            return ComputeErr(EvalError(NOT_JSON, f"the live source holds {_shown_value(number)}"))
        src = decode_source(live)
    else:
        src = decode_source(encode_value(source_value))
    if not src.ok:
        return ComputeErr(EvalError(src.error.code, src.error.detail))
    if not isinstance(src.value, Embedded):
        return ComputeErr(EvalError(UNRESOLVED_SOURCE, "compute evaluates embedded sources only"))

    pipe = decode_pipeline(encode_value(pipeline_value))
    if not pipe.ok:
        return ComputeErr(EvalError(pipe.error.code, pipe.error.detail))

    env: dict[str, Cell] = {}
    list_env: dict[str, list[Cell]] = {}
    held: dict[str, tuple[str, list[Cell]]] = {}
    # The DECLARED names that did not resolve. This is what the prune keys on, and it is
    # deliberately not the complement of `env` — see `_prune_and_substitute`. A name that
    # appears in no `params` entry is neither bound nor unbound: it is undeclared, and
    # only the reference pair's strict refusal is a truthful answer to it.
    unbound: set[str] = set()
    params = transform.fields.get("params")
    if isinstance(params, Arr):
        for entry in params.items:
            if isinstance(entry, Obj):
                name = entry.fields.get("name")
                if isinstance(name, str):
                    member = entry.fields.get("field")
                    param_field = member if isinstance(member, str) else None
                    resolution = resolve_param_binding(name, entry.fields.get("from"), state, param_field)
                    if resolution.kind == "nonScalar":
                        return ComputeErr(EvalError("TYPE_ERROR", resolution.detail))
                    if resolution.kind == "resolved":
                        env[name] = resolution.cell
                        held[name] = (_param_words(name, param_field), [resolution.cell])
                    elif resolution.kind == "resolvedList":
                        # Phase 610 — a LIST param resolves by SUBSTITUTION, so it never
                        # enters the scalar env.
                        list_env[name] = resolution.cells
                        held[name] = (_param_words(name, param_field), resolution.cells)
                    else:
                        # `unbound`, and the EMPTY list selection, which is unbound rather
                        # than an empty membership set (the reference records the same).
                        unbound.add(name)

    effective = _prune_and_substitute(pipe.value, env, list_env, unbound)
    try:
        result = eval_pipeline(effective, src.value.table)
    except (OverflowError, ValueError) as fault:
        # Refused here and not where the parameter resolves: a pipeline that never reads such a
        # number as a float, nor prints it, has an answer. Any other fault stays one.
        refusal = _param_refusal(fault, pipe.value, held)
        if refusal is None:
            raise
        return ComputeErr(EvalError("TYPE_ERROR", refusal))
    if not result.ok:
        return ComputeErr(result.error)
    return ComputeOk(rows_of(result.value))


# ── tree walk ─────────────────────────────────────────────────────────────────


def evaluate_tree(tree: Node, state: ComputeState) -> dict[str, ComputeResult]:
    """Evaluate every ``Binding.Transform`` ``source`` in the tree against ``state``,
    keyed by the owning node id."""
    derived: dict[str, ComputeResult] = {}
    for node in walk(tree, KEYED):
        source = node.kind.fields.get("source")
        if isinstance(source, Obj) and source.tag == "Transform":
            derived[node.id] = evaluate_transform(source, state)
    return derived
