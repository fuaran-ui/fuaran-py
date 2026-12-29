"""Each form field kind is drawn as its own control (Phase 3308).

One table holds, for every kind, what is drawn with a value, without one and for a required field, in this
host's spelling: a flag attribute is written empty and a void element closes with a slash.
"""

from __future__ import annotations

import json
import re

import pytest

from fuaran_ui import decode_node
from fuaran_ui.renderer import render_html
from fuaran_ui.schema.generated import UNION_CASE_FIELDS

ID = 'id="f" data-fuaran-field="f"'
OPTIONS = [{"label": "Ay", "value": "a"}, {"label": "Bee", "value": "b"}]
SCALE = {"min": 0, "max": 1}


def _static(value: object) -> dict:
    return {"$type": "Static", "value": value}


def _state(key: str, *default: object) -> dict:
    return {"$type": "State", "key": key, **({"defaultValue": default[0]} if default else {})}


def _local(source: object) -> dict:
    closures = {"format": "<closure>", "parse": "<closure>"}
    return {"$type": "Local", "flushOn": {"$type": "OnBlur"}, "initialFrom": source, **closures}


def _expr(cell: str, value: object) -> dict:
    return {"$type": "Expr", "expr": {"$type": "lit", "cell": {"$type": cell, "value": value}}}


def _draw(kind: dict, sources: dict | None = None, **field: object) -> str:
    """The control alone, between the field's label and the end of its row."""
    form = {
        "id": "n",
        "kind": {
            "$type": "Form",
            "fields": [{"id": "f", "kind": kind, "label": "F", **field}],
            "onSubmit": {"$type": "Chain", "ops": []},
            "submitLabel": "Go",
        },
    }
    result = decode_node(json.dumps(form))
    assert result.ok, getattr(result, "error", result)
    html = render_html(result.value, sources)
    return html[html.index("</label>") + len("</label>") : html.index('</div><button class="fuaran-form-submit"')]


def _values(html: str) -> list[str]:
    """What the controls hold: each input's value, or the text of a text area."""
    return re.findall(r'<input[^>]* value="([^"]*)"', html) or re.findall(r"<textarea[^>]*>([^<]*)<", html)


def _segments(chosen: str | None) -> str:
    buttons = "".join(
        f'<button class="fuaran-segmented-option" type="button" id="f-opt-{k}" '
        f'aria-checked="{"true" if value == chosen else "false"}" role="radio" '
        f'tabIndex="{0 if value == (chosen or "a") else -1}">{label}</button>'
        for k, (value, label) in enumerate([("a", "Ay"), ("b", "Bee")])
    )
    return (
        '<div class="fuaran-segmented-horizontal" id="f" role="radiogroup" aria-orientation="horizontal" '
        f'data-fuaran-field="f">{buttons}</div>'
    )


def _select(chosen: str, required: str = "") -> str:
    options = "".join(
        f'<option value="{value}"{" selected=" + chr(34) * 2 if value == chosen else ""}>{label}</option>'
        for value, label in [("", "—"), ("a", "Ay"), ("b", "Bee")]
    )
    return f'<select class="fuaran-form-select" {ID}{required}>{options}</select>'


def _suggesting(name: str, slot: str, constrained: str, value: str, required: str = "") -> str:
    return (
        f'<span class="fuaran-{name}"><input class="fuaran-form-field-control fuaran-{name}-input" {ID} type="text" '
        f'list="f-{slot}" autocomplete="off" data-fuaran-{name}-constrained="{constrained}"{required} '
        f'value="{value}" /><datalist id="f-{slot}"><option value="a">Ay</option><option value="b">Bee</option>'
        "</datalist></span>"
    )


def _dates(first: str, last: str, required: str = "") -> str:
    css = "fuaran-form-input fuaran-form-date fuaran-field-range"
    return (
        f'<span class="fuaran-field-range"><input class="{css}-min" {ID} type="date"{required} value="{first}" '
        f'step="7" /><span class="fuaran-field-range-sep">–</span><input class="{css}-max" type="date"{required} '
        f'value="{last}" step="7" /></span>'
    )


def _range(low: str, high: str) -> str:
    return (
        f'<span class="fuaran-field-range"><input class="fuaran-field-range-min" {ID} type="number" value="{low}" />'
        '<span class="fuaran-field-range-sep">–</span>'
        f'<input class="fuaran-field-range-max" type="number" value="{high}" /></span>'
    )


def _slider(value: str, required: str = "") -> str:
    return (
        f'<input class="fuaran-field-slider" {ID} type="range"{required} value="{value}" min="-5" max="10" step="0.5" '
        f'aria-valuemin="-5" aria-valuemax="10" aria-valuenow="{value}" aria-valuetext="{value} dB" '
        'data-fuaran-slider-unit="dB" />'
    )


def _stars(*fills: str) -> str:
    return "".join(
        f'<span class="fuaran-rating-star fuaran-rating-star-{fill}" aria-hidden="true"></span>' for fill in fills
    )


def _rating(value: int) -> str:
    choices = "".join(
        f'<label class="fuaran-rating-choice"><input type="radio" name="f" value="{k}"'
        f"{' checked=' + chr(34) * 2 if k == value else ''} />"
        f'<span class="fuaran-rating-choice-label">{k} out of 2</span></label>'
        for k in (1, 2)
    )
    return (
        f'<span class="fuaran-form-field-control fuaran-rating fuaran-rating-choices" {ID} '
        f'data-fuaran-rating-value="{value} out of 2">{_stars(*["full" if k < value else "empty" for k in (0, 1)])}'
        f"{choices}</span>"
    )


def _curve(path: str, *knots: tuple[str, str, str, str]) -> str:
    """``knots`` are each knot's x and y, then the point it is drawn at."""
    dots = "".join(f'<circle class="fuaran-curve-knot" cx="{cx}" cy="{cy}" r="5"></circle>' for _, _, cx, cy in knots)

    def cell(k: int, axis: str, value: str) -> str:
        return (
            f'<td><input class="fuaran-form-input fuaran-curve-figure" type="number" name="f[{k}][{axis}]" min="0" '
            f'max="1" step="any" aria-label="F, knot {k + 1} of {len(knots)}, {axis}" data-fuaran-curve-knot="{k}" '
            f'data-fuaran-curve-axis="{axis}" value="{value}" /></td>'
        )

    rows = "".join(f"<tr>{cell(k, 'x', x)}{cell(k, 'y', y)}</tr>" for k, (x, y, _, _) in enumerate(knots))
    return (
        f'<span class="fuaran-curve" {ID}><span class="fuaran-curve-drawing"><svg class="fuaran-curve-plot" '
        'viewBox="0 0 320 200" aria-hidden="true" focusable="false"><rect class="fuaran-curve-frame" x="10" y="10" '
        f'width="300" height="180"></rect><path class="fuaran-curve-line" d="{path}"></path>{dots}</svg></span>'
        '<table class="fuaran-curve-table"><thead><tr><th scope="col">x</th><th scope="col">y</th></tr></thead>'
        f"<tbody>{rows}</tbody></table></span>"
    )


def _box(css: str, input_type: str, value: str, rest: str = "") -> tuple[str, str]:
    start = f'<input class="{css}" {ID} type="{input_type}"'
    end = f' value="{value}"{rest} />'
    return start + end, start + ' required=""' + end


REQUIRED = ' required=""'
YEAR = ' min="2026-01-01" max="2026-12-31" step="1"'
BENT = _curve(
    "M 10 190 L 160 145 L 310 10",
    ("0", "0", "10", "190"),
    ("0.5", "0.25", "160", "145"),
    ("1", "1", "310", "10"),
)

#: kind -> its own members, a value, and what is drawn with that value, without one, and with it when required.
KINDS: dict[str, tuple[dict, object, str, str, str]] = {
    "Text": (
        {},
        "a <b>",
        _box("fuaran-form-input", "text", "a &lt;b&gt;")[0],
        _box("fuaran-form-input", "text", "")[0],
        _box("fuaran-form-input", "text", "a &lt;b&gt;")[1],
    ),
    "TextArea": (
        {"rows": 3},
        "a <b>",
        f'<textarea class="fuaran-form-textarea" {ID} rows="3">a &lt;b&gt;</textarea>',
        f'<textarea class="fuaran-form-textarea" {ID} rows="3"></textarea>',
        f'<textarea class="fuaran-form-textarea" {ID} required="" rows="3">a &lt;b&gt;</textarea>',
    ),
    "Number": (
        {},
        7.5,
        _box("fuaran-form-input", "number", "7.5")[0],
        _box("fuaran-form-input", "number", "0")[0],
        _box("fuaran-form-input", "number", "7.5")[1],
    ),
    "RangedNumber": (
        {"min": 0, "max": 10, "step": 0.5},
        7,
        _box("fuaran-form-input", "number", "7", ' min="0" max="10" step="0.5"')[0],
        _box("fuaran-form-input", "number", "0", ' min="0" max="10" step="0.5"')[0],
        _box("fuaran-form-input", "number", "7", ' min="0" max="10" step="0.5"')[1],
    ),
    "Slider": (
        {"min": -5, "max": 10, "step": 0.5, "unit": "dB"},
        7,
        _slider("7"),
        _slider("0"),
        _slider("7", REQUIRED),
    ),
    "Checkbox": (
        {},
        True,
        f'<input class="fuaran-form-checkbox" {ID} type="checkbox" checked="" />',
        f'<input class="fuaran-form-checkbox" {ID} type="checkbox" />',
        f'<input class="fuaran-form-checkbox" {ID} type="checkbox" checked="" />',
    ),
    "Toggle": (
        {},
        True,
        f'<input class="fuaran-form-toggle" {ID} type="checkbox" role="switch" aria-checked="true" checked="" />',
        f'<input class="fuaran-form-toggle" {ID} type="checkbox" role="switch" aria-checked="false" />',
        f'<input class="fuaran-form-toggle" {ID} type="checkbox" role="switch" aria-checked="true" checked="" />',
    ),
    "Choice": ({"options": _static(OPTIONS)}, "b", _select("b"), _select(""), _select("b", REQUIRED)),
    "SegmentedChoice": ({"options": _static(OPTIONS)}, "b", _segments("b"), _segments(None), _segments("b")),
    "Range": (
        {"min": 0, "max": 10, "step": 1},
        {"min": 2, "max": 5},
        _range("2", "5"),
        _range("0", "0"),
        _range("2", "5"),
    ),
    "DateTime": (
        {"variant": "Date", "min": "2026-01-01", "max": "2026-12-31", "step": 1},
        "2026-01-02",
        _box("fuaran-form-input fuaran-form-date", "date", "2026-01-02", YEAR)[0],
        _box("fuaran-form-input fuaran-form-date", "date", "", YEAR)[0],
        _box("fuaran-form-input fuaran-form-date", "date", "2026-01-02", YEAR)[1],
    ),
    "DateTimeRange": (
        {"variant": "Date", "step": 7},
        {"from": "2026-01-02", "to": "2026-01-03"},
        _dates("2026-01-02", "2026-01-03"),
        _dates("", ""),
        _dates("2026-01-02", "2026-01-03", REQUIRED),
    ),
    "Combobox": (
        {"options": _static(OPTIONS)},
        "b",
        _suggesting("combobox", "options", "true", "b"),
        _suggesting("combobox", "options", "true", ""),
        _suggesting("combobox", "options", "true", "b", REQUIRED),
    ),
    "Tokens": (
        {"suggestions": _static(OPTIONS)},
        ["x", "y"],
        _suggesting("tokens", "suggestions", "false", "x, y"),
        _suggesting("tokens", "suggestions", "false", ""),
        _suggesting("tokens", "suggestions", "false", "x, y", REQUIRED),
    ),
    "Rating": ({"max": 2, "onChange": "<closure>"}, 1, _rating(1), _rating(0), _rating(1)),
    "Color": (
        {},
        "#336699",
        _box("fuaran-form-input fuaran-color-input", "color", "#336699")[0],
        _box("fuaran-form-input fuaran-color-input", "color", "#000000")[0],
        _box("fuaran-form-input fuaran-color-input", "color", "#336699")[1],
    ),
    "Curve": (
        {"x": SCALE, "y": SCALE},
        [[0, 0], [0.5, 0.25], [1, 1]],
        BENT,
        _curve("M 10 190 L 310 10", ("0", "0", "10", "190"), ("1", "1", "310", "10")),
        BENT,
    ),
}


def _kind(name: str, *value: object) -> dict:
    return {"$type": name, **KINDS[name][0], **({"value": value[0]} if value else {})}


def test_the_table_names_every_kind() -> None:
    assert set(KINDS) == set(UNION_CASE_FIELDS["FormFieldKind"])


@pytest.mark.parametrize("name", KINDS)
def test_a_field_with_a_value(name: str) -> None:
    assert _draw(_kind(name, _static(KINDS[name][1]))) == KINDS[name][2]


@pytest.mark.parametrize("name", KINDS)
def test_a_field_with_no_value(name: str) -> None:
    assert _draw(_kind(name)) == KINDS[name][3]


@pytest.mark.parametrize("name", KINDS)
def test_a_required_field(name: str) -> None:
    assert _draw(_kind(name, _static(KINDS[name][1])), required=True) == KINDS[name][4]


@pytest.mark.parametrize("name", KINDS)
def test_a_field_with_a_bound_value(name: str) -> None:
    """A state's default, a host's value for it, a filter, and a buffer over a value all draw the value; so
    does the state the field's own id names when the field declares no value."""
    value, drawn = KINDS[name][1], KINDS[name][2]
    assert _draw(_kind(name, _state("k", value))) == drawn
    assert _draw(_kind(name, _state("k")), {"k": value}) == drawn
    assert _draw(_kind(name, {"$type": "Filter", "name": "k"}), {"k": value}) == drawn
    assert _draw(_kind(name, _local(_local(_static(value))))) == drawn
    assert _draw(_kind(name), {"f": value}) == drawn


@pytest.mark.parametrize("name", KINDS)
def test_a_buffer_over_a_state(name: str) -> None:
    """An edit buffer is filled from its source (WIRE_FORMAT §3.3.3): the state's default, the host's value for
    it over that default, and a buffer over such a buffer. A state that holds nothing leaves the control empty."""
    value, drawn = KINDS[name][1:3]
    assert _draw(_kind(name, _local(_state("k", value)))) == drawn
    assert _draw(_kind(name, _local(_state("k"))), {"k": value}) == drawn
    assert _draw(_kind(name, _local(_local(_state("k", value))))) == drawn
    assert _draw(_kind(name, _local(_state("k")))) == _draw(_kind(name, _state("k")))


@pytest.mark.parametrize("name", KINDS)
def test_a_value_no_control_can_show_leaves_it_empty(name: str) -> None:
    """The page is drawn whatever the slot holds: a value of another type, a table, or one no decoded tree
    computes."""
    empty = _values(KINDS[name][3])
    if name == "Range":  # Only a range that declares no value starts at nought to nought.
        empty = ["", ""]
    table = {"columns": {"c": {"type": "string", "values": ["a"]}}}
    bindings = [
        {"$type": "Computed", "fn": "<closure>"},
        {"$type": "I18n", "key": "k"},
        {"$type": "Transform", "source": table, "pipeline": []},
        _expr("Bool", False),
    ]
    for binding in bindings:
        assert _values(_draw(_kind(name, binding), {"k": KINDS[name][1]})) == empty
    assert _values(_draw(_kind(name, _state("k")), {"k": object()})) == empty


@pytest.mark.parametrize("name", ["Number", "RangedNumber", "Slider", "Rating"])
def test_a_number_field_shows_the_number_an_expression_computes(name: str) -> None:
    drawn = _draw(_kind(name, _expr("Int", 1)))
    assert _values(drawn)[:1] == ["1"]


# ── Numbers ──────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("value", "shown"),
    [
        (0.30000000000000004, "0.30000000000000004"),
        (1e16, "10000000000000000"),
        (1e17, "1E+17"),
        (1e-05, "1E-05"),
        ("NaN", "NaN"),
        ("-Infinity", "-Infinity"),
    ],
)
def test_a_number_is_spelled_in_full(value: object, shown: str) -> None:
    assert _values(_draw(_kind("Number", _static(value)))) == [shown]


@pytest.mark.parametrize("number", [2**1024, -(10**5000)], ids=["past a float", "past printing"])
def test_a_host_number_past_the_range_of_a_float_is_no_value(number: int) -> None:
    for name, empty in {"Number": ["0"], "RangedNumber": ["0"], "Slider": ["0"], "Range": ["", "5"]}.items():
        held = {"min": number, "max": 5} if name == "Range" else number
        assert _values(_draw(_kind(name, _state("k")), {"k": held})) == empty
    assert 'data-fuaran-rating-value="0 out of 2"' in _draw(_kind("Rating", _state("k")), {"k": number})
    curve = _draw(_kind("Curve", _state("k")), {"k": [[0, 0], [1, number]]})
    assert _values(curve) == ["0", "0", "1", "1"]


@pytest.mark.parametrize(("value", "stands"), [(-9, "-5"), (99, "10"), ("NaN", "-5"), ("Infinity", "-5")])
def test_a_slider_stands_inside_its_scale(value: object, stands: str) -> None:
    assert _values(_draw(_kind("Slider", _static(value)))) == [stands]


# ── The rule ─────────────────────────────────────────────────────────────────


def test_a_rule_is_drawn_on_the_controls_that_can_carry_it() -> None:
    rule = {"pattern": "a+", "minLength": 1, "maxLength": 9, "compare": {"op": "gte", "against": _state("o")}}
    lengths = 'minlength="1" maxlength="9" data-fuaran-field-compare="gte:o"'
    for name in KINDS:
        drawn = _draw(_kind(name), rule=rule)
        carries = name in {
            "Text", "Number", "RangedNumber", "Slider", "Checkbox", "Range", "DateTime", "Color", "TextArea",
        }  # fmt: skip
        assert drawn.count(lengths) == (1 if carries else 0), name
        assert drawn.count('pattern="a+"') == (1 if carries and name != "TextArea" else 0), name


@pytest.mark.parametrize("name", ["Text", "Color"])
def test_only_a_text_field_takes_its_type_from_the_rule(name: str) -> None:
    drawn = _draw(_kind(name), rule={"format": "password"})
    assert ('type="password" value="" autocomplete="off" spellcheck="false"' in drawn) is (name == "Text")


# ── The options ──────────────────────────────────────────────────────────────


@pytest.mark.parametrize("name", ["Choice", "SegmentedChoice", "Combobox", "Tokens"])
def test_options_that_cannot_be_read_are_none(name: str) -> None:
    slot = "suggestions" if name == "Tokens" else "options"
    unlabelled = _state("o", [{"label": "Ay", "value": "a"}, {"value": "b"}])
    for source in (_static("<opaque>"), _state("o"), unlabelled, {"$type": "Computed", "fn": "<closure>"}):
        drawn = _draw({**_kind(name), slot: source})
        assert "&lt;opaque&gt;" not in drawn
        assert 'value="a"' not in drawn
    label = {"$type": "Bound", "binding": {"$type": "Computed", "fn": "<closure>"}}
    assert "Bee" in _draw({**_kind(name), slot: _static([{"label": label, "value": "a"}, OPTIONS[1]])})


def test_a_chosen_value_no_option_offers_selects_none() -> None:
    assert _draw(_kind("Choice", _static("zz"))) == _select("zz")
    assert _draw(_kind("SegmentedChoice", _static("zz"))) == _segments(None)


def test_a_segmented_choice_down_the_page_is_native_radios() -> None:
    drawn = _draw({**_kind("SegmentedChoice", _static("b")), "orientation": "Vertical"})
    assert drawn == (
        '<fieldset class="fuaran-segmented-vertical" aria-orientation="vertical" data-fuaran-field="f">'
        '<legend class="fuaran-segmented-legend">f</legend>'
        '<div class="fuaran-segmented-row"><input type="radio" id="f-opt-0" name="f" value="a" />'
        '<label for="f-opt-0">Ay</label></div>'
        '<div class="fuaran-segmented-row"><input type="radio" id="f-opt-1" name="f" value="b" checked="" />'
        '<label for="f-opt-1">Bee</label></div></fieldset>'
    )


@pytest.mark.parametrize("free", [True, False])
def test_free_text_is_declared_and_no_datalist_claims_a_role(free: bool) -> None:
    for name in ("Combobox", "Tokens"):
        drawn = _draw({**_kind(name), "allowFreeText": free})
        assert f'data-fuaran-{name.lower()}-constrained="{"false" if free else "true"}"' in drawn
        assert "role=" not in drawn
        assert "aria-expanded" not in drawn


def test_tokens_with_no_suggestions_have_no_datalist() -> None:
    assert _draw({"$type": "Tokens", "value": _static(["x"])}) == (
        f'<span class="fuaran-tokens"><input class="fuaran-form-field-control fuaran-tokens-input" {ID} type="text" '
        'autocomplete="off" data-fuaran-tokens-constrained="false" value="x" /></span>'
    )


# ── Rating, colour, curve ────────────────────────────────────────────────────


def test_a_rating_nothing_can_change_is_one_picture() -> None:
    drawn = _draw({"$type": "Rating", "max": 3, "value": _static(1.255)})
    assert drawn == (
        '<span class="fuaran-form-field-control fuaran-rating fuaran-rating-static" role="img" '
        f'aria-label="1.26 out of 3" {ID}>{_stars("full", "partial", "empty")}</span>'
    )


@pytest.mark.parametrize(
    ("binding", "changes"),
    [
        (_state("k"), True),
        ({"$type": "Filter", "name": "k"}, True),
        ({"$type": "Query", "name": "k"}, False),
        (_local(_state("k")), True),
        (_local(_static(1)), False),
        ({**_local(_static(1)), "commitTo": "k"}, True),
    ],
)
def test_a_rating_offers_its_values_where_a_change_has_somewhere_to_go(binding: dict, changes: bool) -> None:
    drawn = _draw({"$type": "Rating", "max": 2, "value": binding})
    assert ('type="radio"' in drawn, 'role="img"' in drawn) == (changes, not changes)


def test_a_rating_offers_halves() -> None:
    drawn = _draw({"$type": "Rating", "max": 2, "allowHalf": True, "value": _state("k", 1.5)})
    assert re.findall(r'value="([\d.]+)"( checked="")?', drawn) == [
        ("0.5", ""),
        ("1", ""),
        ("1.5", ' checked=""'),
        ("2", ""),
    ]


def test_a_rating_out_of_more_stars_than_a_page_can_hold_is_its_words() -> None:
    drawn = _draw({"$type": "Rating", "max": 2147483647, "value": _state("k", 3)})
    assert 'role="img" aria-label="3 out of 2147483647"' in drawn
    assert len(drawn) < 300


@pytest.mark.parametrize("value", ["red", "#fff", "#12345g", "#336699 "])
def test_a_colour_the_picker_cannot_hold_is_black(value: str) -> None:
    assert _values(_draw(_kind("Color"), {"f": value})) == ["#000000"]


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("step", "M 10 190 L 160 190 L 160 145 L 310 145 L 310 10"),
        ("monotoneCubic", "M 10 190 C 60 175, 110 175, 160 145 C 210 115, 260 55, 310 10"),
    ],
)
def test_a_curve_is_drawn_by_its_method(method: str, path: str) -> None:
    assert f' d="{path}"' in _draw({**_kind("Curve", _static(KINDS["Curve"][1])), "method": method})


# ── The Select node reads its options and its choice in the same place ───────


def _select_node(**members: object) -> str:
    kind = {"$type": "Select", "label": "S", "source": _static(OPTIONS), "value": _state("k"), **members}
    node = {"id": "s", "kind": kind}
    result = decode_node(json.dumps(node))
    assert result.ok, getattr(result, "error", result)
    return render_html(result.value)


def test_a_select_marks_what_is_chosen() -> None:
    assert '<option value="b" selected="">Bee</option>' in _select_node(value=_state("k", "b"))
    assert "selected" not in _select_node(value=_state("k"))
    both = _select_node(multiple=True, values=_static(["a", "b"]))
    assert both.count(' selected=""') == 2


def test_a_select_does_not_offer_the_placeholder_of_a_source_that_did_not_cross() -> None:
    assert "&lt;opaque&gt;" not in _select_node(source=_static("<opaque>"))
