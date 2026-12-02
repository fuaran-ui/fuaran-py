"""The custom-placeholder corpus family (WIRE_FORMAT.md 25.7, Phase 2917).

The identity-only placeholder a server emits for a Custom node with no
registered renderer, pinned by the corpus. Each vector's node is decoded and
rendered; the wrapper carrying its address must open its class with
``kindClass`` and hold ``placeholder`` as its first child, byte for byte.
"""

from __future__ import annotations

import json

import pytest

from _corpus import CORPUS_ROOT
from fuaran_ui import decode_node
from fuaran_ui.renderer import render_html

_FAMILY = CORPUS_ROOT / "custom-placeholder" / "custom-placeholder-vectors.json"


def _vectors() -> list[dict[str, str]]:
    assert _FAMILY.is_file(), f"the corpus holds no {_FAMILY}"
    vectors = json.loads(_FAMILY.read_text(encoding="utf-8"))["vectors"]
    assert vectors, "the custom-placeholder family holds vectors"
    return vectors


def _split_at_wrapper(html: str, node_id: str) -> tuple[str, str]:
    """The wrapper's class value and the markup after its open tag."""
    at = html.find(f'data-fuaran-node-id="{node_id}"')
    assert at >= 0, f"no wrapper carrying the address {node_id} in: {html}"
    start = html.rfind("<", 0, at)
    end = html.index(">", start)
    tag = html[start : end + 1]
    marker = 'class="'
    at_class = tag.find(marker)
    assert at_class >= 0, f"the wrapper of {node_id} carries no class: {tag}"
    begin = at_class + len(marker)
    return tag[begin : tag.index('"', begin)], html[end + 1 :]


@pytest.mark.parametrize("vector", _vectors(), ids=lambda v: v["id"])
def test_custom_placeholder_vector(vector: dict[str, str]) -> None:
    decoded = decode_node(vector["node"])
    assert decoded.ok, getattr(decoded, "error", decoded)
    node = decoded.value
    cls, inside = _split_at_wrapper(render_html(node), node.id)
    kind_class = vector["kindClass"]
    assert cls == kind_class or cls.startswith(kind_class + " "), f"{cls!r} does not start with {kind_class!r}"
    assert inside.startswith(vector["placeholder"]), f"got {inside}"
