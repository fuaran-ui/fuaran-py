"""The corpus ``default-resolution`` family (WIRE_FORMAT §24.9; ruled 2026-12-02, Phase 2945).

A ``State`` default its typed scalar slot cannot read declares nothing, so it seeds no state. Each vector's
``input`` is decoded, the seeding pass runs over the whole tree, and the seeded map must equal the vector's
``seeds``, key for key, each value by its canonical bytes. The family is self-enumerated (§27.7) and outside the
bundled snapshot, so it is read from the workspace corpus, as ``kept-member`` is.
"""

from __future__ import annotations

import json
from typing import Any, cast

import pytest

from _corpus import CORPUS_ROOT
from fuaran_ui import decode_node
from fuaran_ui.canonical import encode_value
from fuaran_ui.conformance.host_capability import CORPUS_FAMILIES
from fuaran_ui.model import Value, from_json
from fuaran_ui.renderer.seeds import collect_state_seeds
from fuaran_ui.result import Ok

_VECTORS_FILE = CORPUS_ROOT / "default-resolution" / "default-resolution-vectors.json"

default_resolution_required = pytest.mark.skipif(
    not _VECTORS_FILE.is_file(), reason=f"the default-resolution family is not in the corpus at {_VECTORS_FILE}"
)

_VECTORS: list[dict[str, Any]] = (
    json.loads(_VECTORS_FILE.read_text(encoding="utf-8"))["seeds"] if _VECTORS_FILE.is_file() else []
)


def test_the_family_is_declared_covered() -> None:
    assert CORPUS_FAMILIES["default-resolution"] == "covered"


@default_resolution_required
def test_the_family_holds_vectors() -> None:
    assert _VECTORS, "the default-resolution family holds no vectors"


@default_resolution_required
@pytest.mark.parametrize("vector", _VECTORS, ids=[v["id"] for v in _VECTORS])
def test_each_vector_seeds_its_map(vector: dict[str, Any]) -> None:
    result = decode_node(vector["input"])
    assert isinstance(result, Ok), f"{vector['id']}: decode refused: {result.error}"  # type: ignore[union-attr]
    got = {key: encode_value(cast(Value, value)) for key, value in collect_state_seeds(result.value).items()}
    want = {key: encode_value(from_json(value)) for key, value in vector["seeds"].items()}
    assert got == want
