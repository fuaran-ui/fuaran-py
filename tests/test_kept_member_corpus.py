"""The corpus ``kept-member`` family and the ``diff/keptMember`` goldens (WIRE_FORMAT §15.8, D45; Phase 2884).

A member an object's shape does not declare is KEPT on re-encode, on the object it was read from, re-encoded
canonically; a member whose value holds a ``null`` at any depth is dropped. Every section of
``kept-member/kept-member-vectors.json`` runs here, and every pair of ``diff/kept-member-goldens.json``:

* ``decode`` / ``ops`` — decode ``input`` with the node / ``TreeOp`` codec and re-encode it: the bytes are
  ``canonical``.
* ``apply`` — decode ``tree`` and ``op``, apply, and compare the canonical result (or the apply error's code).
* ``policy`` — this host offers no §23 kind admission policy (``decode-policy`` is declared not applicable), so every
  decode here IS admit-all. The ``admit-all`` vectors run; a vector under a narrower policy is answered by a named
  assertion that this host still declares no policy, which goes red the day one lands here (it must then refuse them).
* ``reject`` — the enumerated refusals stay refusals: the code, and a path the expected one prefixes.
* ``validate`` — the authoring-facing validator reports each kept member once, under ``FUARAN175``, naming the node
  and the member's ``$``-rooted path inside it. This host's ``Finding`` carries no severity (STABILITY.md, "What the
  ``validate`` leg compares"); the node id and the member path are read from the message's vocabulary shape, and the
  finding's own ``path`` is the member's document path.
* ``diff/keptMember`` — ``diff(before, after)`` is the golden script, byte for byte, and applying it gives ``after``.
"""

from __future__ import annotations

import json
import re
from typing import Any

import pytest

from _corpus import CORPUS_ROOT
from fuaran_ui import decode_node, encode_node, validate_node
from fuaran_ui.conformance.harness import path_matches
from fuaran_ui.conformance.host_capability import CORPUS_FAMILIES
from fuaran_ui.model import Node, Obj
from fuaran_ui.ops import apply, decode_op, diff, encode_op
from fuaran_ui.result import Ok

_FAMILY = CORPUS_ROOT / "kept-member"
_VECTORS_FILE = _FAMILY / "kept-member-vectors.json"
_GOLDENS_FILE = CORPUS_ROOT / "diff" / "kept-member-goldens.json"

kept_member_required = pytest.mark.skipif(
    not _VECTORS_FILE.is_file(), reason=f"the kept-member family is not in the corpus at {_FAMILY}"
)
kept_diff_required = pytest.mark.skipif(
    not _GOLDENS_FILE.is_file(), reason=f"the diff/keptMember goldens are not in the corpus at {_GOLDENS_FILE}"
)

_VECTORS: dict[str, Any] = json.loads(_VECTORS_FILE.read_text(encoding="utf-8")) if _VECTORS_FILE.is_file() else {}
_GOLDENS: list[dict[str, Any]] = (
    json.loads(_GOLDENS_FILE.read_text(encoding="utf-8"))["goldens"] if _GOLDENS_FILE.is_file() else []
)

#: The policies this host's decoder IS: it offers no §23 admission policy, so every decode is admit-all.
_THIS_HOSTS_POLICIES = frozenset({"admit-all"})

#: FUARAN175's message shape (defect-vocabulary.json): the node id and the member's path inside the node.
_KEPT_MESSAGE = re.compile(r"^node '(?P<node>[^']*)' carries '(?P<path>[^']*)', a member its shape does not declare")


def _section(name: str) -> list[dict[str, Any]]:
    return list(_VECTORS.get(name, []))


def _ids(section: str) -> list[str]:
    return [v["id"] for v in _section(section)]


def _node(text: str, what: str) -> Node:
    result = decode_node(text)
    assert isinstance(result, Ok), f"{what}: decode refused: {result.error}"  # type: ignore[union-attr]
    return result.value


def _op(text: str, what: str) -> Obj:
    result = decode_op(text)
    assert isinstance(result, Ok), f"{what}: decode refused: {result.error}"  # type: ignore[union-attr]
    return result.value


@kept_member_required
@pytest.mark.parametrize("vector", _section("decode"), ids=_ids("decode"))
def test_decode_keeps_the_member_canonically(vector: dict[str, Any]) -> None:
    assert encode_node(_node(vector["input"], vector["id"])) == vector["canonical"], vector["rule"]


@kept_member_required
@pytest.mark.parametrize("vector", _section("ops"), ids=_ids("ops"))
def test_an_op_keeps_its_own_member(vector: dict[str, Any]) -> None:
    assert encode_op(_op(vector["input"], vector["id"])) == vector["canonical"], vector["rule"]


@kept_member_required
@pytest.mark.parametrize("vector", _section("apply"), ids=_ids("apply"))
def test_apply_follows_the_object_local_rule(vector: dict[str, Any]) -> None:
    tree = _node(vector["tree"], f"{vector['id']} tree")
    op = _op(vector["op"], f"{vector['id']} op")
    result = apply(op, tree)
    expected = vector["expected"]
    if expected["verdict"] == "reject":
        assert not isinstance(result, Ok), f"{vector['id']}: expected {expected['code']}, the op applied"
        assert result.error.code == expected["code"], vector["rule"]
    else:
        assert isinstance(result, Ok), f"{vector['id']}: apply refused: {getattr(result, 'error', None)}"
        assert encode_node(result.value) == expected["tree"], vector["rule"]


@kept_member_required
@pytest.mark.parametrize("vector", _section("policy"), ids=_ids("policy"))
def test_policy_vectors(vector: dict[str, Any]) -> None:
    if vector["policy"] not in _THIS_HOSTS_POLICIES:
        # A narrower policy than admit-all is one this host does not offer. The day it offers one, the
        # declaration below moves and this vector must be run as a refusal, not answered here.
        assert "notApplicable" in CORPUS_FAMILIES["decode-policy"], (
            f"{vector['id']}: this host now declares decode-policy {CORPUS_FAMILIES['decode-policy']!r}, so a "
            f"'{vector['policy']}' decode exists and must refuse {vector['expectedErrorCode']} at "
            f"{vector['expectedPath']}"
        )
        return
    assert vector["outcome"] == "admit", vector["id"]
    assert encode_node(_node(vector["input"], vector["id"])) == vector["canonical"], vector["rule"]


@kept_member_required
@pytest.mark.parametrize("vector", _section("reject"), ids=_ids("reject"))
def test_the_enumerated_refusals_stay(vector: dict[str, Any]) -> None:
    text = (_FAMILY / vector["document"]).resolve().read_text(encoding="utf-8")
    result = decode_op(text) if vector.get("decoder") == "op" else decode_node(text)
    assert not isinstance(result, Ok), f"{vector['id']}: the document decoded; it must refuse"
    error = result.error
    assert error.code == vector["expectedErrorCode"], f"{vector['id']}: {error}"
    assert path_matches(error.path, vector["expectedPath"]) is None, f"{vector['id']}: refused at {error.path}"


def _kept_findings(node: Node) -> list[tuple[str, str, str]]:
    out: list[tuple[str, str, str]] = []
    for finding in validate_node(node):
        if finding.code != "FUARAN175":
            continue
        match = _KEPT_MESSAGE.match(finding.message)
        assert match is not None, f"FUARAN175 message off its vocabulary shape: {finding.message!r}"
        out.append((match["node"], match["path"], finding.path))
    return out


@kept_member_required
@pytest.mark.parametrize("vector", _section("validate"), ids=_ids("validate"))
def test_the_validator_warns_each_kept_member(vector: dict[str, Any]) -> None:
    node = _node(vector["input"], vector["id"])
    found = _kept_findings(node)
    assert [(n, p) for n, p, _ in found] == [(e["nodeId"], e["path"]) for e in vector["expected"]], vector["rule"]
    assert all(e["severity"] == "Warning" for e in vector["expected"])
    # The root node's member path IS its document path.
    for node_id, member_path, document_path in found:
        if node_id == node.id:
            assert document_path == member_path


def _apply_all(ops: list[Obj], before: Node) -> Node:
    state = before
    for i, op in enumerate(ops):
        result = apply(op, state)
        assert isinstance(result, Ok), f"apply op #{i} ({op.tag}) failed: {getattr(result, 'error', None)}"
        state = result.value
    return state


@kept_diff_required
@pytest.mark.parametrize("golden", _GOLDENS, ids=[g["id"] for g in _GOLDENS])
def test_the_diff_floor_for_a_kept_member(golden: dict[str, Any]) -> None:
    before = _node(json.dumps(golden["before"]), f"{golden['id']} before")
    after = _node(json.dumps(golden["after"]), f"{golden['id']} after")
    expected = [encode_op(_op(json.dumps(o), f"{golden['id']} op")) for o in golden["ops"]]
    produced = diff(before, after)
    assert [encode_op(op) for op in produced] == expected, golden["description"]
    assert encode_node(_apply_all(produced, before)) == encode_node(after), golden["description"]


def test_the_runner_reads_every_section_of_the_family() -> None:
    """A section the corpus adds is a red here until this runner reads it."""
    if not _VECTORS_FILE.is_file():
        pytest.skip("the kept-member family is not in the corpus")
    sections = {k for k, v in _VECTORS.items() if isinstance(v, list)}
    assert sections == {"decode", "ops", "apply", "policy", "reject", "validate"}
