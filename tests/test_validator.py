"""Pre-emit validator surface."""

from __future__ import annotations

import pytest

from fuaran_ui import decode_node, validate_node
from fuaran_ui.model import Arr, Node, Obj


def test_clean_tree_has_no_findings() -> None:
    result = decode_node('{"id":"a","kind":{"$type":"Markdown","text":{"$type":"Literal","text":"hi"}}}')
    assert result.ok
    assert validate_node(result.value) == []


def test_empty_id_is_flagged() -> None:
    node = Node("", Obj("Markdown", {"text": Obj("Literal", {"text": "x"})}))
    findings = validate_node(node)
    assert [f.code for f in findings] == ["FUARAN-EMPTY-ID"]
    assert findings[0].path == "$.id"


def test_duplicate_child_id_is_flagged() -> None:
    child_a = Node("dup", Obj("Markdown", {"text": Obj("Literal", {"text": "x"})}))
    child_b = Node("dup", Obj("Markdown", {"text": Obj("Literal", {"text": "y"})}))
    root = Node(
        "root",
        Obj(
            "Box",
            {
                "children": Arr([child_a, child_b]),
                "layout": Obj("Flex", {"direction": "Vertical", "wrap": False}),
                "role": "Group",
            },
        ),
    )
    findings = validate_node(root)
    assert any(f.code == "FUARAN-DUP-ID" for f in findings)


def test_unknown_kind_is_flagged() -> None:
    node = Node("a", Obj("Sparkler", {}))
    findings = validate_node(node)
    assert [f.code for f in findings] == ["UNKNOWN_NODE_KIND"]
    assert findings[0].path == "$.kind.$type"


# ── Phase 640 — schema-grounded chart validation (FUARAN086–089) ─────────────


def _chart_node(
    *,
    kind: str = "Bar",
    x_field: str = "quarter",
    y_fields: list[str] | None = None,
    stacked: bool = False,
    schema: list[tuple[str, str]] | None = None,
    pipeline_items: list[Obj] | None = None,
    x_scale: str | None = None,
) -> Node:
    entries = schema or [("quarter", "string"), ("revenue", "float")]
    schema_arr = Arr([Obj(None, {"name": n, "type": t}) for n, t in entries])
    source = Obj(
        "Transform",
        {
            "pipeline": Arr(list(pipeline_items or [])),
            "source": Obj(None, {"schema": schema_arr, "columns": Obj(None, {})}),
        },
    )
    fields: dict[str, object] = {
        "kind": kind,
        "source": source,
        "xField": x_field,
        "yFields": Arr(list(y_fields if y_fields is not None else ["revenue"])),
    }
    if stacked:
        fields["stacked"] = True
    if x_scale is not None:
        fields["xScale"] = x_scale
    return Node("cht", Obj("Chart", fields))  # type: ignore[arg-type]


def test_chart_grounded_fields_are_clean() -> None:
    assert validate_node(_chart_node()) == []


def test_chart_ungrounded_y_field_is_flagged() -> None:
    findings = validate_node(_chart_node(y_fields=["revenu"]))  # typo — absent from the schema
    assert [f.code for f in findings] == ["FUARAN086"]


def test_chart_non_numeric_y_field_is_flagged() -> None:
    findings = validate_node(_chart_node(y_fields=["quarter"]))  # a string column
    assert [f.code for f in findings] == ["FUARAN087"]


def test_heatmap_row_field_may_be_string_while_value_field_must_be_numeric() -> None:
    schema = [("month", "string"), ("region", "string"), ("surplus", "float")]
    assert (
        validate_node(_chart_node(kind="Heatmap", x_field="month", y_fields=["region", "surplus"], schema=schema)) == []
    )
    assert [
        f.code
        for f in validate_node(
            _chart_node(kind="Heatmap", x_field="month", y_fields=["ghost", "surplus"], schema=schema)
        )
    ] == ["FUARAN086"]
    assert [
        f.code
        for f in validate_node(
            _chart_node(kind="Heatmap", x_field="month", y_fields=["region", "month"], schema=schema)
        )
    ] == ["FUARAN087"]


def test_scatter_x_field_must_be_numeric() -> None:
    findings = validate_node(_chart_node(kind="Scatter", x_field="quarter"))
    assert "FUARAN087" in [f.code for f in findings]


def test_temporal_x_over_a_non_date_column_is_refused() -> None:
    # FUARAN097 (Phase 882). The declaration is grounded against the column type:
    # a string column cannot parse as a date, so every row's x would read as the
    # epoch and the chart would draw every point stacked on one date.
    findings = validate_node(_chart_node(x_scale="Temporal"))  # `quarter` is a string column
    assert [f.code for f in findings] == ["FUARAN097"]

    # A date column is what the declaration claims, so it passes; and so does a
    # timestamp, whose time-of-day the lowering discards (a documented narrowing,
    # not a mismatch).
    for ty in ("date", "timestamp"):
        assert (
            validate_node(_chart_node(x_field="day", x_scale="Temporal", schema=[("day", ty), ("revenue", "float")]))
            == []
        )

    # Without the declaration the same string column is an ordinary category axis
    # — the rule fires on the DECLARATION, not on the column.
    assert validate_node(_chart_node()) == []

    # An unknowable source passes ungrounded (refuse only what is PROVABLY wrong).
    static_source = Node(
        "cht",
        Obj(
            "Chart",
            {
                "kind": "Line",
                "source": Obj("Static", {"value": Arr([])}),
                "xField": "quarter",
                "yFields": Arr(["revenue"]),
                "xScale": "Temporal",
            },
        ),  # type: ignore[arg-type]
    )
    assert validate_node(static_source) == []


def test_temporal_narrows_the_scatter_x_numeric_arm() -> None:
    # FUARAN087's x arm is NARROWED by a temporal declaration: a temporal scatter
    # reads its x as dates, so a date column there is correct rather than "not
    # numeric". Without the narrowing a correctly-authored time-series scatter
    # would be refused for the very column it declared.
    dated = [("day", "date"), ("revenue", "float")]
    assert validate_node(_chart_node(kind="Scatter", x_field="day", schema=dated, x_scale="Temporal")) == []
    # The negative control: the same scatter WITHOUT the declaration still wants a
    # numeric x, and a date column is not one.
    assert [f.code for f in validate_node(_chart_node(kind="Scatter", x_field="day", schema=dated))] == ["FUARAN087"]


def test_an_instant_axis_reads_dates_and_a_histogram_reads_numbers() -> None:
    # Phase 3127 — an Instant axis is a time axis, so FUARAN097 grounds it as it does a
    # Temporal one; a bin starts at a number, whatever the chart declares its x to mean.
    timed = [("at", "timestamp_ms"), ("revenue", "float")]
    assert validate_node(_chart_node(kind="Scatter", x_field="at", schema=timed, x_scale="Instant")) == []
    assert [f.code for f in validate_node(_chart_node(kind="Line", x_scale="Instant"))] == ["FUARAN097"]
    assert [f.code for f in validate_node(_chart_node(kind="Histogram"))] == ["FUARAN087"]


@pytest.mark.parametrize("kind", ["Pie", "Donut"])
def test_pie_needs_exactly_one_series(kind: str) -> None:
    findings = validate_node(_chart_node(kind=kind, y_fields=["revenue", "cost"]))
    assert "FUARAN088" in [f.code for f in findings]


def test_stacked_is_dead_intent_outside_bar_area() -> None:
    findings = validate_node(_chart_node(kind="Line", stacked=True))
    assert [f.code for f in findings] == ["FUARAN089"]


def test_non_empty_pipeline_passes_ungrounded() -> None:
    # A non-empty pipeline changes the column set (Derive adds, Project/GroupBy
    # remove) — no static output-schema derivation exists, so grounding
    # deliberately passes rather than false-positive.
    step = Obj("limit", {"n": 1, "offset": 0})
    findings = validate_node(_chart_node(y_fields=["revenu"], pipeline_items=[step]))
    assert findings == []


# ── FUARAN069 — the inert-control rule ───────────────────────────────────────
#
# An omitted handler is the DECLARATIVE shape, not a defect: the write-back
# default is supposed to carry the interaction. The defect is omitting the
# handler AND pointing the value at something unwritable, which leaves a control
# that looks interactive and does nothing. Both halves are pinned, because a rule
# that only ever fires is as useless as one that never does.

_STATE = Obj("State", {"key": "open"})
_STATIC = Obj("Static", {"value": False})


def test_disclosure_without_handler_or_writable_slot_is_inert() -> None:
    node = Node("d1", Obj("Disclosure", {"heading": "H", "open": _STATIC, "children": Arr([])}))
    findings = validate_node(node)
    assert [f.code for f in findings] == ["FUARAN069"]
    assert "Disclosure on 'd1'" in findings[0].message


def test_disclosure_with_writable_slot_is_live() -> None:
    node = Node("d1", Obj("Disclosure", {"heading": "H", "open": _STATE, "children": Arr([])}))
    assert validate_node(node) == []


def test_disclosure_with_handler_is_live() -> None:
    node = Node(
        "d1", Obj("Disclosure", {"heading": "H", "open": _STATIC, "onToggle": "<closure>", "children": Arr([])})
    )
    assert validate_node(node) == []


def test_only_a_dismissable_modal_can_be_inert() -> None:
    """A modal that cannot be dismissed by design is not inert, it is modal."""
    inert = Node("m1", Obj("Modal", {"open": _STATIC, "dismissable": True, "children": Arr([])}))
    assert [f.code for f in validate_node(inert)] == ["FUARAN069"]

    by_design = Node("m1", Obj("Modal", {"open": _STATIC, "dismissable": False, "children": Arr([])}))
    assert validate_node(by_design) == []


def test_tabs_tag_overlay_counts_as_live() -> None:
    """`activeTag` over a populated `tabTags` carries the selection when
    `activeIndex` does not — the second way a Tabs node can be live."""
    inert = Node("t1", Obj("Tabs", {"activeIndex": _STATIC, "children": Arr([])}))
    assert [f.code for f in validate_node(inert)] == ["FUARAN069"]

    via_tag = Node(
        "t1",
        Obj(
            "Tabs",
            {
                "activeIndex": _STATIC,
                "tabTags": Arr(["a", "b"]),
                "activeTag": Obj("State", {"key": "tab"}),
                "children": Arr([]),
            },
        ),
    )
    assert validate_node(via_tag) == []


def test_filter_binding_is_writable_with_or_without_a_default() -> None:
    """A Filter is always a write-back target: the renderer writes `Filter(name, _)` whatever its default."""
    plain = Node("s1", Obj("Select", {"label": "L", "value": Obj("Filter", {"name": "region"})}))
    assert validate_node(plain) == []

    defaulted = Node(
        "s1", Obj("Select", {"label": "L", "value": Obj("Filter", {"name": "region", "defaultValue": "uk"})})
    )
    assert validate_node(defaulted) == []

    stray = Node("s1", Obj("Select", {"label": "L", "value": Obj("Filter", {"name": "region", "default": "uk"})}))
    # `default` is not a member `Filter` declares, so it is a kept member (FUARAN175, WIRE_FORMAT 15.8); it does not
    # make the binding any less writable.
    assert [f.code for f in validate_node(stray)] == ["FUARAN175"]


def test_form_field_reports_its_own_id() -> None:
    node = Node(
        "f1",
        Obj(
            "Form",
            {
                "fields": Arr([Obj("", {"id": "email", "label": "Email", "kind": Obj("Text", {"value": _STATIC})})]),
                "submitLabel": "Go",
            },
        ),
    )
    findings = validate_node(node)
    assert [f.code for f in findings] == ["FUARAN069"]
    assert "FormField(email)" in findings[0].message


def test_track_without_label_is_flagged_per_entry() -> None:
    """FUARAN113 (fuaran#1110) — the per-track sibling of FUARAN108.

    The wire REQUIRES a track's ``label`` member; what no decoder can refuse is
    the empty value that satisfies the requirement while meaning nothing, and an
    unlabelled track is offered in the menu as its kind alone.

    Reported per ENTRY and independently of the node-level rule: a node can carry
    both defects, and a walk that stopped at the first would send an author back
    for a second pass after fixing it.
    """
    wire = (
        '{"id":"m","kind":{"$type":"Media","kind":{"$type":"Video"},"label":"Studio walkthrough",'
        '"src":{"$type":"Static","value":"/w.mp4"},"tracks":['
        '{"kind":"Captions","label":"English captions","src":{"$type":"Static","value":"/a.vtt"},"srcLang":"en"},'
        '{"kind":"Subtitles","label":" ","src":{"$type":"Static","value":"/b.vtt"},"srcLang":"gd"}]}}'
    )
    result = decode_node(wire)
    assert result.ok, result

    findings = validate_node(result.value)
    assert [f.code for f in findings] == ["FUARAN113"]
    # The path carries the ARRAY INDEX, so a document with four tracks names the
    # one at fault rather than the slot in general.
    assert findings[0].path == "$.kind.tracks[1].label"
    assert "at index 1" in findings[0].message


def test_a_repeated_switch_match_is_one_finding_per_later_case() -> None:
    # One FUARAN082 at EACH case after the first that repeats the value, located at that case (WIRE_FORMAT 27.8.2):
    # `x, x, y, x, y` is three findings, never one per value.
    def arm(node_id: str, match: str) -> str:
        return f'{{"child":{{"id":"{node_id}","kind":{{"$type":"Markdown","text":"t"}}}},"match":"{match}"}}'

    arms = ",".join(arm(i, m) for i, m in [("a", "x"), ("b", "x"), ("c", "y"), ("e", "x"), ("f", "y")])
    decoded = decode_node(
        '{"id":"sw","kind":{"$type":"Switch","cases":['
        + arms
        + '],"default":{"id":"d","kind":{"$type":"Markdown","text":"t"}},"stateKey":"k"}}'
    )
    assert decoded.ok, decoded
    paths = [f.path for f in validate_node(decoded.value) if f.code == "FUARAN082"]
    assert paths == ["$.kind.cases[1].match", "$.kind.cases[3].match", "$.kind.cases[4].match"]
