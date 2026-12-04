"""Phase 1925 — UpdateProp writes through the decoder's own field rules.

Certifies this host against the shared ``apply/update-prop-apply.json`` family,
(Phase 2942) against ``apply/slot-reach-apply.json``, the slots
``ReplaceBinding`` reaches, and (Phase 2943) against
``apply/replace-binding-value-apply.json``, a ``Static`` value the slot cannot
read refused, and (Phase 2949) against ``apply/update-prop-reach-apply.json``,
the members ``UpdateProp`` reaches, which share its vector shape:
each vector's tree and op are decoded by this host's own decoders and applied.
A ``reject`` vector requires the named refusal code (``LimitExceeded`` for a
WIRE_FORMAT 21 bound, ``KindMismatch`` for a value the slot cannot hold), or any
refusal where it names no code (an excluded member, whose code is not pinned); an
``accept`` vector requires the canonical re-encoding of the applied tree to
equal ``expected.tree`` byte for byte — so a field set to its declared default
is omitted exactly as a decode omits it.
"""

from __future__ import annotations

import json

import pytest

from _corpus import CORPUS_ROOT
from fuaran_ui import decode_node
from fuaran_ui.ops import apply, decode_op
from fuaran_ui.ops.apply import ApplyErr, Ok
from fuaran_ui.schema.encode import encode_node

APPLY_CORPUS_ROOT = CORPUS_ROOT / "apply"
_FAMILY_IDS = ("updatePropApply", "slotReachApply", "replaceBindingValueApply", "updatePropReachApply")


def _family(family_id: str) -> tuple[dict, list[dict]]:
    manifest = json.loads((APPLY_CORPUS_ROOT / "manifest.json").read_text(encoding="utf-8"))
    entry = next((f for f in manifest["families"] if f["id"] == family_id), None)
    assert entry is not None, f"apply/manifest.json declares no {family_id} family"
    body = json.loads((APPLY_CORPUS_ROOT / entry["file"]).read_text(encoding="utf-8"))
    return entry, list(body["vectors"])


def _vectors() -> list[dict]:
    if not (APPLY_CORPUS_ROOT / "manifest.json").is_file():
        return []
    return [v for family_id in _FAMILY_IDS for v in _family(family_id)[1]]


# The snapshot carries apply/, so a missing manifest is a broken copy and must
# read RED, not as a skip.
@pytest.mark.parametrize("family_id", _FAMILY_IDS)
def test_the_family_is_present_and_complete(family_id: str) -> None:
    assert (APPLY_CORPUS_ROOT / "manifest.json").is_file(), f"apply corpus not found at {APPLY_CORPUS_ROOT}"
    entry, vectors = _family(family_id)
    assert len(vectors) == entry["vectors"], (
        f"{family_id} holds {len(vectors)} vectors, the manifest declares {entry['vectors']}"
    )
    assert vectors, "an empty family certifies nothing"


@pytest.mark.parametrize("vector", _vectors(), ids=lambda v: v["id"])
def test_update_prop_apply_vector(vector: dict) -> None:
    tree = decode_node(vector["input"]["tree"])
    assert tree.ok, f"the tree did not decode: {tree}"
    op = decode_op(vector["input"]["op"])
    assert op.ok, f"the op did not decode: {op}"

    expected = vector["expected"]
    result = apply(op.value, tree.value)
    if expected["verdict"] == "accept":
        assert isinstance(result, Ok), f"expected accept, refused: {result}"
        assert encode_node(result.value) == expected["tree"]
    elif expected["verdict"] == "reject":
        assert isinstance(result, ApplyErr), f"expected a {expected.get('code', 'any')} refusal, the op applied"
        if "code" in expected:
            assert result.error.code == expected["code"]
    else:
        raise AssertionError(f"unknown verdict {expected['verdict']!r}")
