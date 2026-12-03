"""Canonical encode for a decoded ``TreeOp`` (WIRE_FORMAT.md §2, §3.4)."""

from __future__ import annotations

from ..canonical import encode_value
from ..model import Arr, Obj, Value


def encode_op(op: Obj) -> str:
    """Encode a decoded ``TreeOp`` (a tagged :class:`~fuaran_ui.model.Obj`) to canonical wire JSON."""
    return encode_value(_static_as_carried(op))


def _static_as_carried(op: Obj) -> Obj:
    """Phase 2944 — a ``ReplaceBinding``'s ``Static`` value is written as carried (WIRE_FORMAT.md §5,
    *Inside an op*, ruled 2026-12-02).

    The op does not type the value, so an object or an array is written canonically, rule 4 inside
    it: a member that is or holds a null is not written, and a value still holding a null (an array
    element, at any depth) is not written at all. A ``Batch``'s members are walked the same way.
    """
    if op.tag == "Batch" and isinstance(ops := op.fields.get("ops"), Arr):
        members = [_static_as_carried(m) if isinstance(m, Obj) else m for m in ops.items]
        return Obj(op.tag, {**op.fields, "ops": Arr(members)})
    binding = op.fields.get("binding")
    if op.tag != "ReplaceBinding" or not isinstance(binding, Obj) or binding.tag != "Static":
        return op
    value = binding.fields.get("value")
    if not isinstance(value, (Arr, Obj)):
        return op
    pruned = _prune_null(value)
    fields = {k: v for k, v in binding.fields.items() if k != "value"}
    if not _holds_null(pruned):
        fields["value"] = pruned
    return Obj(op.tag, {**op.fields, "binding": Obj(binding.tag, fields)})


def _holds_null(value: Value) -> bool:
    """A value that is, or holds at any depth, a ``null``."""
    if value is None:
        return True
    if isinstance(value, Arr):
        return any(_holds_null(item) for item in value.items)
    if isinstance(value, Obj):
        return any(_holds_null(item) for item in value.fields.values())
    return False


def _prune_null(value: Value) -> Value:
    """Drop every object member that is or holds a ``null``."""
    if isinstance(value, Arr):
        return Arr([_prune_null(item) for item in value.items])
    if isinstance(value, Obj):
        return Obj(value.tag, {k: v for k, v in value.fields.items() if not _holds_null(v)})
    return value
