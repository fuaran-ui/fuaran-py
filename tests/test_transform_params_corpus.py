"""The corpus ``transform-params`` family (WIRE_FORMAT §3.3, Phase 3255): a parameter's ``field``.

Each vector's ``input`` is decoded, the binding at its grid's ``source`` or its metric's ``value`` is evaluated over
the vector's stores with nothing seeded, and the rows left, the number or the error's words are compared. The family
is self-enumerated (§27.7) and outside the bundled snapshot, so it is read from the workspace corpus.
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from _corpus import CORPUS_ROOT
from fuaran_ui import decode_node, encode_node
from fuaran_ui.canonical import encode_value
from fuaran_ui.compute import ComputeErr, ComputeOk, evaluate_transform
from fuaran_ui.conformance.host_capability import CORPUS_FAMILIES
from fuaran_ui.model import Obj
from fuaran_ui.renderer.bindings import _expr_as_transform  # pyright: ignore[reportPrivateUsage]
from fuaran_ui.result import Ok
from fuaran_ui.schema import types as t
from fuaran_ui.ui import ParamDecl, col, frame, param
from fuaran_ui.ui.compute import UnboundParamError

_VECTORS_FILE = CORPUS_ROOT / "transform-params" / "transform-params-vectors.json"

transform_params_required = pytest.mark.skipif(
    not _VECTORS_FILE.is_file(), reason=f"the transform-params family is not in the corpus at {_VECTORS_FILE}"
)

_VECTORS: list[dict[str, Any]] = (
    json.loads(_VECTORS_FILE.read_text(encoding="utf-8"))["vectors"] if _VECTORS_FILE.is_file() else []
)


def test_the_family_is_declared_covered() -> None:
    assert CORPUS_FAMILIES["transform-params"] == "covered"


@transform_params_required
def test_the_family_holds_vectors() -> None:
    assert _VECTORS, "the transform-params family holds no vectors"


def _binding_of(document: str) -> Obj:
    decoded = decode_node(document)
    assert isinstance(decoded, Ok), decoded.error  # type: ignore[union-attr]
    assert encode_node(decoded.value) == document
    kind = decoded.value.kind
    binding = kind.fields["source" if kind.tag == "DataGrid" else "value"]
    assert isinstance(binding, Obj)
    return _expr_as_transform(binding) if binding.tag == "Expr" else binding


@transform_params_required
@pytest.mark.parametrize("vector", _VECTORS, ids=[v["id"] for v in _VECTORS])
def test_each_vector_takes_the_member_it_says(vector: dict[str, Any]) -> None:
    result = evaluate_transform(_binding_of(vector["input"]), {**vector.get("state", {}), **vector.get("filters", {})})
    expected = vector["expected"]
    if "error" in expected:
        assert isinstance(result, ComputeErr)
        assert expected["error"] in result.error.detail
        return
    assert isinstance(result, ComputeOk), result.error  # type: ignore[union-attr]
    if "days" in expected:
        assert [row["day"] for row in result.rows] == expected["days"]
    else:
        assert [list(row.values()) for row in result.rows] == [[expected["value"]]]


def test_the_authoring_module_states_a_field() -> None:
    pair = t.State("range", None)
    authored = (
        frame({"day": ["2026-01-01"]})
        .filter(col("day") >= param("since"))
        .filter(col("day") <= param("until"))
        .bind(ParamDecl("since", pair, "from"), ParamDecl("until", pair, field="to"))
    )
    held = {"range": {"from": "2026-01-01", "to": "2026-01-03"}}
    binding = authored.to_transform_binding().to_wire()
    assert isinstance(binding, Obj)
    assert '"params":[{"field":"from","from":{"$type":"State","key":"range"},"name":"since"}' in encode_value(binding)
    result = evaluate_transform(binding, {**held})
    assert isinstance(result, ComputeOk)
    assert [row["day"] for row in result.rows] == ["2026-01-01"]
    with pytest.raises(UnboundParamError):
        authored.bind(ParamDecl("since", pair, "to"))
    with pytest.raises(ValueError, match="never empty"):
        ParamDecl("since", pair, "").to_wire()
