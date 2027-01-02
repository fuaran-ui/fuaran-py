"""Tests for Phase 3343: Mount theme-scope boundary isolation and portalled-overlay lexical inheritance."""

from __future__ import annotations

import json

from fuaran_ui import decode_node
from fuaran_ui.renderer import reference_css, render_html
from fuaran_ui.result import Ok


def _decode(obj: dict[str, object]):
    res = decode_node(json.dumps(obj))
    assert isinstance(res, Ok), f"decode failed: {res}"
    return res.value


def test_synced_reference_css_has_mount_isolation_and_reanchor_rules() -> None:
    css = reference_css()
    assert ".fuaran-mount-boundary {" in css
    assert "isolation: isolate;" in css
    assert '.fuaran-mount-boundary:not([data-fuaran-theme-inherit="true"]),' in css
    assert '.fuaran-mount-placeholder:not([data-fuaran-theme-inherit="true"]) {' in css
    assert "--fuaran-surface-bg: var(--fuaran-root-surface-bg, #ffffff);" in css


def test_mount_reanchors_inside_box_theme_scope_and_stays_clean_standalone() -> None:
    standalone = _decode(
        {
            "id": "m0",
            "kind": {
                "$type": "Mount",
                "scopeId": "guest-a",
                "channel": {"direction": "OutOnly"},
                "capabilities": [],
            },
        }
    )
    standalone_html = render_html(standalone)
    assert "fuaran-mount-placeholder" in standalone_html
    assert 'data-fuaran-mount-scope="guest-a"' in standalone_html
    assert "style=" not in standalone_html

    scoped = _decode(
        {
            "id": "host-box",
            "kind": {
                "$type": "Box",
                "layout": {"$type": "Auto"},
                "themeScope": {
                    "--fuaran-surface-bg": "#111827",
                    "--fuaran-color-primary": "#0f766e",
                },
                "children": [
                    {
                        "id": "m1",
                        "kind": {
                            "$type": "Mount",
                            "scopeId": "guest-b",
                            "channel": {"direction": "OutOnly"},
                            "capabilities": [],
                        },
                    }
                ],
            },
        }
    )
    html = render_html(scoped)
    mount_idx = html.index("fuaran-mount-placeholder")
    mount_tag = html[mount_idx : html.index(">", mount_idx) + 1]
    assert "--fuaran-color-primary:initial" in mount_tag
    assert "--fuaran-surface-bg:var(--fuaran-root-surface-bg, #ffffff)" in mount_tag


def test_modal_and_popover_forward_merged_nested_lexical_theme_scope() -> None:
    tree = _decode(
        {
            "id": "outer",
            "kind": {
                "$type": "Box",
                "layout": {"$type": "Auto"},
                "themeScope": {
                    "--fuaran-surface-bg": "#111827",
                    "--fuaran-color-primary": "#0f766e",
                },
                "children": [
                    {
                        "id": "inner",
                        "kind": {
                            "$type": "Box",
                            "layout": {"$type": "Auto"},
                            "themeScope": {"--fuaran-color-primary": "#be123c"},
                            "children": [
                                {
                                    "id": "dlg-1",
                                    "kind": {
                                        "$type": "Modal",
                                        "open": {"$type": "Static", "value": True},
                                        "modality": "Modal",
                                        "dismissable": True,
                                        "children": [],
                                    },
                                },
                                {
                                    "id": "pop-1",
                                    "kind": {
                                        "$type": "Modal",
                                        "open": {"$type": "Static", "value": True},
                                        "modality": "Popover",
                                        "anchor": "btn-1",
                                        "dismissable": True,
                                        "children": [],
                                    },
                                },
                            ],
                        },
                    }
                ],
            },
        }
    )
    html = render_html(tree)
    expected = 'style="--fuaran-color-primary:#be123c;--fuaran-surface-bg:#111827"'

    modal_idx = html.index("fuaran-modal-overlay")
    modal_tag = html[modal_idx : html.index(">", modal_idx) + 1]
    assert expected in modal_tag

    pop_idx = html.index('fuaran-popover"')
    pop_tag = html[pop_idx : html.index(">", pop_idx) + 1]
    assert expected in pop_tag
