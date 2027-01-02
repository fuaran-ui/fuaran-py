"""Phase 3340 (D117) — hierarchical expandable multi-column DataGrid treegrid."""

from __future__ import annotations

from _corpus import CORPUS_ROOT
from fuaran_ui.model import Node
from fuaran_ui.renderer import render_html
from fuaran_ui.result import Err, Ok
from fuaran_ui.schema import decode_node, encode_node
from fuaran_ui.schema import types as t
from fuaran_ui.ui import fuaran
from fuaran_ui.validator import validate_node


def test_treegrid_corpus_roundtrip_and_static_expanded_ssr() -> None:
    raw = (CORPUS_ROOT / "nodes" / "datagrid-treegrid-1.json").read_text(encoding="utf-8").strip()
    decoded = decode_node(raw)
    assert isinstance(decoded, Ok)
    assert encode_node(decoded.value) == raw

    html_unseeded = render_html(decoded.value)
    assert 'role="treegrid"' in html_unseeded
    assert html_unseeded.count('role="row"') == 6
    assert 'aria-level="1" aria-expanded="true" tabindex="0"' in html_unseeded
    assert 'aria-level="2" aria-expanded="true" tabindex="0"' in html_unseeded
    assert (
        'aria-level="3"><td class="fuaran-grid-cell fuaran-grid-cell-tree-lead"><span class="fuaran-grid-tree-spacer"'
        in html_unseeded
    )
    assert html_unseeded.count('aria-label="Collapse row">\u25be</button>') == 2

    # Collapse Engineering (`eng` omitted from open set) -> Platform Infrastructure hidden!
    html_collapsed = render_html(decoded.value, {"accounts-expanded": ["opex"]})
    assert html_collapsed.count('role="row"') == 5
    assert "Platform Infrastructure" not in html_collapsed
    assert 'aria-level="2" aria-expanded="false" tabindex="0"' in html_collapsed
    assert html_collapsed.count('aria-label="Expand row">\u25b8</button>') == 1


def test_treegrid_cycle_safety_and_fuaran226() -> None:
    cyclic_wire = (
        '{"id":"tg-c","kind":{"$type":"DataGrid","columns":[{"field":"name","kind":{"$type":"Text"},"label":"Account"}],'
        '"parentKeyField":"parentId","rowKeyField":"id",'
        '"source":{"$type":"State","defaultValue":[{"id":"s","name":"Self","parentId":"s"},'
        '{"id":"a","name":"A","parentId":"b"},{"id":"b","name":"B","parentId":"a"},'
        '{"id":"c","name":"ChildOfB","parentId":"b"}],"key":"rows"}}}'
    )
    decoded = decode_node(cyclic_wire)
    assert isinstance(decoded, Ok)
    html = render_html(decoded.value)
    assert html.count('role="row"') == 4
    assert "ChildOfB" in html
    assert "fuaran-grid-tree-toggle" not in html

    # Decode rejections
    bad_host = decode_node(
        cyclic_wire.replace(
            '"parentKeyField":"parentId",', '"expandedStateKey":"host.open","parentKeyField":"parentId",'
        )
    )
    assert isinstance(bad_host, Err)

    # Pre-emit validator FUARAN226 on programmatically authored invalid node
    authored = fuaran.grid(
        "bad-tg",
        source=t.State("rows", []),
        columns=[t.Column("Account", field_name="name")],
        row_key_field="id",
        parent_key_field="id",
        expanded_state_key="host.open",
    )
    bad_node = Node(authored.id, authored.kind.to_wire())
    findings = validate_node(bad_node)
    assert [f.code for f in findings] == ["FUARAN226", "FUARAN226"]
