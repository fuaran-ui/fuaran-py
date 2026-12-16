"""Phase 3206 — a narrow screen keeps the layout the author declared.

The reference stylesheet's narrow-screen rules cannot read a grid's template, so a
grid states beside ``fuaran-layout-grid`` whether its template was declared or comes
from a count of one, and a masonry of one says so: the same classes every host emits,
on headed and unheaded boxes alike.
"""

from __future__ import annotations

import json

import pytest

from fuaran_ui import decode_node
from fuaran_ui.renderer import render_html
from fuaran_ui.result import Ok

FACTS = ("fuaran-layout-grid-declared", "fuaran-layout-grid-single", "fuaran-layout-masonry-single")


def _render(layout: dict[str, object], heading: str | None = None) -> str:
    kind: dict[str, object] = {
        "$type": "Box",
        "role": "Group",
        "layout": layout,
        "children": [{"id": "c", "kind": {"$type": "Markdown", "text": "cell"}}],
    }
    if heading is not None:
        kind["heading"] = heading
    res = decode_node(json.dumps({"id": "b", "kind": kind}))
    assert isinstance(res, Ok), res
    return render_html(res.value)


def _facts(html: str) -> list[str]:
    return [f for f in FACTS if f in html]


@pytest.mark.parametrize(
    ("layout", "heading", "want"),
    [
        (
            {"$type": "Grid", "cols": 3, "templateColumns": "200px 1fr 200px"},
            None,
            'class="fuaran-box-group fuaran-layout-grid fuaran-layout-grid-declared"',
        ),
        (
            {"$type": "Grid", "cols": 3, "templateColumns": "repeat(auto-fit, minmax(150px, 1fr))"},
            "H",
            'class="fuaran-card-body fuaran-layout-grid fuaran-layout-grid-declared"',
        ),
        (
            {"$type": "Grid", "cols": 2, "templateColumns": "1fr;background:url(https://collector.example/x)"},
            None,
            'class="fuaran-box-group fuaran-layout-grid fuaran-layout-grid-declared"',
        ),
        ({"$type": "Grid", "cols": 1}, None, 'class="fuaran-box-group fuaran-layout-grid fuaran-layout-grid-single"'),
        (
            {"$type": "Masonry", "cols": 1},
            None,
            'class="fuaran-box-group fuaran-layout-masonry fuaran-layout-masonry-single"',
        ),
    ],
)
def test_a_grid_and_a_masonry_state_their_narrow_screen_fact(
    layout: dict[str, object], heading: str | None, want: str
) -> None:
    html = _render(layout, heading)
    assert want in html, html
    assert len(_facts(html)) == 1, html


@pytest.mark.parametrize(
    "layout",
    [{"$type": "Grid", "cols": 2}, {"$type": "Grid", "cols": 3}, {"$type": "Masonry", "cols": 3}],
)
def test_a_count_above_one_states_no_fact(layout: dict[str, object]) -> None:
    assert _facts(_render(layout)) == []
