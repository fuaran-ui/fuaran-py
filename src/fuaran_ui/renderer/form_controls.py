"""The control a form field draws, one function per field kind (Phase 3308).

A control is drawn from its kind, its id and the binding its value is read from, held in a :class:`Slot`
that names no form, so that another node with the same kinds can draw them. Three things are read in one
place each: the value a slot holds (:func:`held_value` and the typed readers over it), a list of options
(:func:`read_options`, a ``Select`` node's too) and the constraints a field declares (:func:`rule_attrs`,
``Slot.required``).

There is no script here, so a control that a client replaces by a component is its plain HTML floor:

* a ``Combobox`` and a ``Tokens`` field are an ``<input list>`` over a ``<datalist>``. They carry no
  ``role="combobox"`` and no ``aria-expanded``: a user agent gives a datalist input its own semantics, and a
  static ``aria-expanded="false"`` would replace them with a claim that inert markup cannot keep.
* ``allowFreeText: false`` is a ``data-`` attribute and no more. A datalist suggests, it does not refuse.
* a token that holds a comma reads back as two, as the tokens stand in one text box.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import cast

from ..canonical import format_finite_double
from ..limits import MAX_NODE_DEPTH, MAX_SKELETON_ROWS
from ..model import Arr, Obj, Value
from ..schema.knots import Knot, check_knots, read_knots, seeded_curve
from .bindings import (
    BindingSourcesLike,
    WireSurvivabilityError,
    _cell_value_to_float,
    _non_finite,
    _printed,
    render_text,
    resolve_binding,
    resolve_source,
)
from .html import element, text_element, void_element

type Attrs = list[tuple[str, str]]
type Sources = BindingSourcesLike | None

_OPAQUE = "<opaque>"


@dataclass(frozen=True, slots=True)
class Slot:
    """What a control is drawn from. ``label`` is the field's own label, already text."""

    kind: Obj
    id: str
    value: Value
    sources: Sources
    label: str = ""
    required: bool = False
    rule: Value = None
    disabled: bool = False

    @property
    def ident(self) -> Attrs:
        return [("id", self.id), ("data-fuaran-field", self.id)]

    @property
    def required_attr(self) -> Attrs:
        return [("required", "")] if self.required else []

    @property
    def disabled_attr(self) -> Attrs:
        return [("disabled", "")] if self.disabled else []

    @property
    def aria_disabled_attr(self) -> Attrs:
        return [("aria-disabled", "true")] if self.disabled else []


# ── What a slot holds ────────────────────────────────────────────────────────


def field_value(kind: Obj, field_id: str) -> Value:
    """The binding a field's value is read from: its own, or the state its id names where it declares none. A
    ``Range`` that declares none starts at nought to nought, and any other kind empty."""
    value = kind.fields.get("value")
    if value is not None:
        return value
    start: dict[str, Value] = {"defaultValue": Obj(None, {"max": 0, "min": 0})} if kind.tag == "Range" else {}
    return Obj("State", {"key": field_id, **start})


def held_value(binding: Value, sources: Sources) -> object | None:
    """What a control's binding holds, or ``None`` where it holds nothing a control can show.

    A ``Local`` edit buffer holds what its source does (WIRE_FORMAT §3.3.3). A pipeline is a table, which is no
    control's value. It, a translation and a value no decoded tree can compute leave the control empty: it is
    there to be filled in, so the page is drawn.
    """
    for _ in range(MAX_NODE_DEPTH):
        if not isinstance(binding, Obj) or binding.tag != "Local":
            break
        binding = binding.fields.get("initialFrom")
    if not isinstance(binding, Obj) or binding.tag in ("I18n", "Transform"):
        return None
    if binding.tag is None:
        return binding
    try:
        held = resolve_binding(binding, sources)
    except WireSurvivabilityError:
        return None
    return held.fields.get("value") if isinstance(held, Obj) and held.tag == "Static" else held


def held_text(binding: Value, sources: Sources) -> str:
    """The text a slot holds, or ``""``."""
    held = held_value(binding, sources)
    return held if isinstance(held, str) else ""


def held_number(binding: Value, sources: Sources) -> float:
    """The number a slot holds, or ``0``."""
    number = _as_number(held_value(binding, sources))
    return 0.0 if number is None else number


def held_flag(binding: Value, sources: Sources) -> bool:
    """Whether a slot holds ``true``."""
    return held_value(binding, sources) is True


def held_texts(binding: Value, sources: Sources) -> list[str]:
    """The texts of the list a slot holds: none where one of its items is not text."""
    items = _items(held_value(binding, sources))
    return cast("list[str]", list(items)) if items and all(isinstance(t, str) for t in items) else []


def held_ends(binding: Value, sources: Sources, low: str, high: str) -> tuple[object, object]:
    """The two ends of the pair a slot holds, each ``None`` where nobody has given it: an object with the two
    members, or a list of two."""
    held = held_value(binding, sources)
    members = held.fields if isinstance(held, Obj) else held
    if isinstance(members, dict):
        return members.get(low), members.get(high)
    items = _items(held)
    return (items[0], items[1]) if items is not None and len(items) == 2 else (None, None)


def _items(held: object) -> Sequence[object] | None:
    if isinstance(held, Arr):
        return held.items
    return held if isinstance(held, (list, tuple)) else None


def _as_number(value: object) -> float | None:
    if isinstance(value, str) and value in ("NaN", "Infinity", "-Infinity"):
        return float(value)
    return _cell_value_to_float(value)


def _number_text(value: float) -> str:
    return _non_finite(value) or format_finite_double(value)


def _rounded_text(value: float, places: int) -> str:
    """``value`` to at most ``places`` decimals, a half rounded away from zero, with no trailing zeros."""
    spelled = _non_finite(value)
    if spelled is not None:
        return spelled
    shown = Decimal(f"{value:.14e}")
    if cast(int, shown.as_tuple().exponent) < -places:
        shown = shown.quantize(Decimal(1).scaleb(-places), ROUND_HALF_UP)
    text = f"{shown:f}"
    return text.rstrip("0").rstrip(".") if "." in text else text


# ── Options ──────────────────────────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class ChoiceOption:
    value: str
    label: str

    def html(self, chosen: bool = False) -> str:
        attrs = [("value", self.value)]
        if chosen:
            attrs.append(("selected", ""))
        return text_element("option", attrs, self.label)


def read_options(
    source: Value, sources: Sources, text: Callable[[Value], str], *, strict: bool = False
) -> list[ChoiceOption]:
    """The options a source holds, in order. The one that stands for a source that could not cross the wire
    (WIRE_FORMAT §5) is a placeholder and not an option. Where ``strict``, a list that holds anything but a
    value with a label is not a list of options, and holds none."""
    resolved = resolve_source(source, sources)
    options = []
    for item in resolved.items if isinstance(resolved, Arr) else ():
        if strict and not _is_option(item):
            return []
        if isinstance(item, Obj):
            value = item.fields.get("value", "")
            label = item.fields.get("label", value)
            if not (value == _OPAQUE and label == _OPAQUE):
                options.append(ChoiceOption(_printed(value), text(label)))
    return options


def _is_option(item: Value) -> bool:
    if not isinstance(item, Obj) or not isinstance(item.fields.get("value"), str):
        return False
    label = item.fields.get("label")
    return isinstance(label, str) or (isinstance(label, Obj) and label.tag is not None)


def _options(slot: Slot, name: str = "options") -> list[ChoiceOption]:
    def text(label: Value) -> str:
        try:
            return render_text(label, slot.sources)
        except WireSurvivabilityError:
            return ""

    try:
        return read_options(slot.kind.fields.get(name), slot.sources, text, strict=True)
    except WireSurvivabilityError:
        return []


# ── The constraints a field declares ─────────────────────────────────────────

_TEXT_INPUT_TYPES = frozenset({"email", "url", "tel", "password"})


def _text_input_type(rule: Value) -> str:
    """The input type a ``Text`` field's rule names by its ``format``, and ``text`` without one."""
    declared = rule.fields.get("format") if isinstance(rule, Obj) else None
    return declared if isinstance(declared, str) and declared in _TEXT_INPUT_TYPES else "text"


def rule_attrs(rule: Value, *, pattern: bool = True) -> Attrs:
    """The HTML constraint attributes a ``FormField.rule`` projects to (fuaran#864), so that the browser
    enforces the rule. HTML has no ``pattern`` on a ``<textarea>``. ``compare`` has no HTML form: its attribute
    declares the comparison and nothing in the platform reads it, so a server must check it again."""
    if not isinstance(rule, Obj):
        return []
    out: Attrs = []
    source = rule.fields.get("pattern")
    if pattern and isinstance(source, str):
        out.append(("pattern", source))
    for slot, attr in (("minLength", "minlength"), ("maxLength", "maxlength")):
        bound = rule.fields.get(slot)
        if isinstance(bound, int) and not isinstance(bound, bool):
            out.append((attr, _printed(bound)))
    compare = rule.fields.get("compare")
    if isinstance(compare, Obj) and isinstance(compare.fields.get("op"), str):
        against = compare.fields.get("against")
        key = against.fields.get("key") if isinstance(against, Obj) and against.tag == "State" else None
        out.append(("data-fuaran-field-compare", f"{compare.fields['op']}:{key if isinstance(key, str) else ''}"))
    return out


def _bounds(kind: Obj) -> Attrs:
    """A kind's own ``min`` / ``max`` / ``step``, a date's ends as the text they are written in."""
    out: Attrs = []
    for name in ("min", "max", "step"):
        bound = kind.fields.get(name)
        number = _as_number(bound)
        if number is not None:
            out.append((name, _number_text(number)))
        elif isinstance(bound, str):
            out.append((name, bound))
    return out


# ── The controls ─────────────────────────────────────────────────────────────


def _input(css: str, input_type: str, ident: Attrs, rest: Iterable[tuple[str, str]]) -> str:
    return void_element("input", [("class", css), *ident, ("type", input_type), *rest])


def _text(slot: Slot) -> str:
    input_type = _text_input_type(slot.rule)
    attrs = [*slot.required_attr, ("value", held_text(slot.value, slot.sources))]
    if input_type == "password":
        attrs += [("autocomplete", "off"), ("spellcheck", "false")]
    return _input("fuaran-form-input", input_type, slot.ident, [*attrs, *rule_attrs(slot.rule), *slot.disabled_attr])


def _text_area(slot: Slot) -> str:
    rows = slot.kind.fields.get("rows")
    attrs = [("class", "fuaran-form-textarea"), *slot.ident, *slot.required_attr]
    if isinstance(rows, int):
        attrs.append(("rows", _printed(rows)))
    attrs += rule_attrs(slot.rule, pattern=False)
    attrs += slot.disabled_attr
    return text_element("textarea", attrs, held_text(slot.value, slot.sources))


def _number(slot: Slot) -> str:
    """A ``Number``, and a ``RangedNumber`` with the bounds it declares."""
    value = _number_text(held_number(slot.value, slot.sources))
    rest = [*slot.required_attr, ("value", value), *_bounds(slot.kind), *rule_attrs(slot.rule), *slot.disabled_attr]
    return _input("fuaran-form-input", "number", slot.ident, rest)


def _slider(slot: Slot) -> str:
    """A slider stands inside its scale: at the end a value lies past, and at ``min`` for one that is not finite."""
    low = _as_number(slot.kind.fields.get("min"))
    high = _as_number(slot.kind.fields.get("max"))
    low, high = 0.0 if low is None else low, 100.0 if high is None else high
    raw = held_number(slot.value, slot.sources)
    shown = _number_text(min(high, max(low, raw)) if math.isfinite(raw) else low)
    attrs = [*slot.required_attr, ("value", shown), *_bounds(slot.kind)]
    attrs += [("aria-valuemin", _number_text(low)), ("aria-valuemax", _number_text(high)), ("aria-valuenow", shown)]
    unit = slot.kind.fields.get("unit")
    if isinstance(unit, str) and unit.strip():
        attrs += [("aria-valuetext", f"{shown} {unit}"), ("data-fuaran-slider-unit", unit)]
    return _input("fuaran-field-slider", "range", slot.ident, [*attrs, *rule_attrs(slot.rule), *slot.disabled_attr])


def _checkbox(slot: Slot) -> str:
    checked = [("checked", "")] if held_flag(slot.value, slot.sources) else []
    return _input(
        "fuaran-form-checkbox",
        "checkbox",
        slot.ident,
        [*checked, *rule_attrs(slot.rule), *slot.disabled_attr],
    )


def _toggle(slot: Slot) -> str:
    on = held_flag(slot.value, slot.sources)
    attrs = [
        ("role", "switch"),
        ("aria-checked", "true" if on else "false"),
        *([("checked", "")] if on else []),
        *slot.disabled_attr,
    ]
    return _input("fuaran-form-toggle", "checkbox", slot.ident, attrs)


def _choice(slot: Slot) -> str:
    """A ``<select>`` whose first option, ``—``, makes "no choice" something a reader can pick again."""
    chosen = held_text(slot.value, slot.sources)
    options = [ChoiceOption("", "—").html(chosen == "")]
    options += [o.html(chosen != "" and o.value == chosen) for o in _options(slot)]
    attrs = [("class", "fuaran-form-select"), *slot.ident, *slot.required_attr, *slot.disabled_attr]
    return element("select", attrs, "".join(options))


def _segmented_choice(slot: Slot) -> str:
    """Every option at once. Across, the default, a ``radiogroup`` of buttons with one tab stop: the chosen
    option, or the first while none is. Down, a fieldset of native radios. Neither can carry ``required``,
    which its label says."""
    options = _options(slot)
    chosen = held_text(slot.value, slot.sources)
    if slot.kind.fields.get("orientation") == "Vertical":
        rows = [text_element("legend", [("class", "fuaran-segmented-legend")], slot.id)]
        for k, o in enumerate(options):
            option_id = f"{slot.id}-opt-{k}"
            attrs = [("type", "radio"), ("id", option_id), ("name", slot.id), ("value", o.value)]
            if chosen != "" and o.value == chosen:
                attrs.append(("checked", ""))
            attrs += slot.disabled_attr
            row = void_element("input", attrs) + text_element("label", [("for", option_id)], o.label)
            rows.append(element("div", [("class", "fuaran-segmented-row")], row))
        return element(
            "fieldset",
            [
                ("class", "fuaran-segmented-vertical"),
                ("aria-orientation", "vertical"),
                ("data-fuaran-field", slot.id),
                *slot.aria_disabled_attr,
            ],
            "".join(rows),
        )
    active = next((k for k, o in enumerate(options) if chosen != "" and o.value == chosen), None)
    buttons = [
        text_element(
            "button",
            [
                ("class", "fuaran-segmented-option"),
                ("type", "button"),
                ("id", f"{slot.id}-opt-{k}"),
                ("aria-checked", "true" if k == active else "false"),
                ("role", "radio"),
                ("tabIndex", "0" if k == (active or 0) else "-1"),
                *slot.disabled_attr,
            ],
            o.label,
        )
        for k, o in enumerate(options)
    ]
    return element(
        "div",
        [
            ("class", "fuaran-segmented-horizontal"),
            ("id", slot.id),
            ("role", "radiogroup"),
            ("aria-orientation", "horizontal"),
            ("data-fuaran-field", slot.id),
            *slot.aria_disabled_attr,
        ],
        "".join(buttons),
    )


def _pair(first: str, second: str) -> str:
    separator = text_element("span", [("class", "fuaran-field-range-sep")], "–")
    return element("span", [("class", "fuaran-field-range")], first + separator + second)


def _range(slot: Slot) -> str:
    """Two number inputs over one pair. The first is the field: its label and its rule are for it."""
    ends = held_ends(slot.value, slot.sources, "min", "max")
    low, high = ("" if n is None or math.isnan(n) else _number_text(n) for n in map(_as_number, ends))
    return _pair(
        _input(
            "fuaran-field-range-min",
            "number",
            slot.ident,
            [("value", low), *rule_attrs(slot.rule), *slot.disabled_attr],
        ),
        _input("fuaran-field-range-max", "number", [], [("value", high), *slot.disabled_attr]),
    )


_DATE_INPUT_TYPES = {"Date": "date", "Time": "time", "DateTime": "datetime-local"}


def _date_input_type(kind: Obj) -> str:
    return _DATE_INPUT_TYPES.get(str(kind.fields.get("variant")), "date")


def _date_time(slot: Slot) -> str:
    rest = [*slot.required_attr, ("value", held_text(slot.value, slot.sources))]
    rest += [*_bounds(slot.kind), *rule_attrs(slot.rule), *slot.disabled_attr]
    return _input("fuaran-form-input fuaran-form-date", _date_input_type(slot.kind), slot.ident, rest)


def _date_time_range(slot: Slot) -> str:
    def end(css: str, ident: Attrs, held: object) -> str:
        value = ("value", held if isinstance(held, str) else "")
        rest = [*slot.required_attr, value, *_bounds(slot.kind), *slot.disabled_attr]
        return _input(f"fuaran-form-input fuaran-form-date {css}", _date_input_type(slot.kind), ident, rest)

    first, last = held_ends(slot.value, slot.sources, "from", "to")
    return _pair(end("fuaran-field-range-min", slot.ident, first), end("fuaran-field-range-max", [], last))


def _suggesting(slot: Slot, name: str, slot_name: str, value: str, constrained: bool) -> str:
    """A text input over a ``<datalist>`` of what ``slot_name`` offers, where the field declares it."""
    list_id = f"{slot.id}-{slot_name}"
    declared = slot.kind.fields.get(slot_name) is not None
    attrs = [("list", list_id)] if declared else []
    attrs += [("autocomplete", "off"), (f"data-fuaran-{name}-constrained", "true" if constrained else "false")]
    attrs += [*slot.required_attr, ("value", value), *slot.disabled_attr]
    control = _input(f"fuaran-form-field-control fuaran-{name}-input", "text", slot.ident, attrs)
    if declared:
        control += element("datalist", [("id", list_id)], "".join(o.html() for o in _options(slot, slot_name)))
    return element("span", [("class", f"fuaran-{name}"), *slot.aria_disabled_attr], control)


def _combobox(slot: Slot) -> str:
    constrained = slot.kind.fields.get("allowFreeText") is not True
    return _suggesting(slot, "combobox", "options", held_text(slot.value, slot.sources), constrained)


def _tokens(slot: Slot) -> str:
    constrained = slot.kind.fields.get("allowFreeText") is False
    return _suggesting(slot, "tokens", "suggestions", ", ".join(held_texts(slot.value, slot.sources)), constrained)


_HEX_COLOR = re.compile(r"#[0-9a-fA-F]{6}")


def _color(slot: Slot) -> str:
    """The platform's colour picker. It holds ``#rrggbb`` and nothing else, and has no empty state, so any other
    value is black, which every browser takes for "unset"."""
    held = held_text(slot.value, slot.sources)
    value = held if _HEX_COLOR.fullmatch(held) else "#000000"
    rest = [*slot.required_attr, ("value", value), *rule_attrs(slot.rule), *slot.disabled_attr]
    return _input("fuaran-form-input fuaran-color-input", "color", slot.ident, rest)


def _writes_back(binding: Value) -> bool:
    """Whether a change to a control over ``binding`` has somewhere to go."""
    for _ in range(MAX_NODE_DEPTH):
        if not isinstance(binding, Obj):
            return False
        if binding.tag != "Local":
            return binding.tag in ("State", "Filter")
        if binding.fields.get("commitTo") is not None or binding.fields.get("onCommit") is not None:
            return True
        binding = binding.fields.get("initialFrom")
    return False


def _rating(slot: Slot) -> str:
    """A row of stars, and beside it a radio for each value a reader can give where the rating can be changed."""
    declared = slot.kind.fields.get("max")
    top = declared if isinstance(declared, int) else 5
    held = held_number(slot.value, slot.sources)
    shown = min(held if held > 0.0 else 0.0, float(top))

    def name(value: float) -> str:
        return f"{_rounded_text(value, 2)} out of {top}"

    css = "fuaran-form-field-control fuaran-rating"
    # A scale is a number in the document and an element for each of its steps here, as a skeleton's rows are.
    drawn = top <= MAX_SKELETON_ROWS
    stars = "".join(
        element(
            "span",
            [
                (
                    "class",
                    "fuaran-rating-star fuaran-rating-star-"
                    + ("empty" if shown <= k else "full" if shown >= k + 1 else "partial"),
                ),
                ("aria-hidden", "true"),
            ],
        )
        for k in range(top if drawn else 0)
    )
    if not drawn or (slot.kind.fields.get("onChange") is None and not _writes_back(slot.value)):
        attrs = [("class", f"{css} fuaran-rating-static"), ("role", "img"), ("aria-label", name(shown))]
        return element("span", [*attrs, *slot.ident, *slot.aria_disabled_attr], stars)
    steps = 2 if slot.kind.fields.get("allowHalf") is True else 1
    choices = []
    for k in range(1, top * steps + 1):
        value = k / steps
        attrs = [("type", "radio"), ("name", slot.id), ("value", _number_text(value))]
        if abs(value - shown) < 1e-9:
            attrs.append(("checked", ""))
        attrs += slot.disabled_attr
        label = text_element("span", [("class", "fuaran-rating-choice-label")], name(value))
        choices.append(element("label", [("class", "fuaran-rating-choice")], void_element("input", attrs) + label))
    attrs = [
        ("class", f"{css} fuaran-rating-choices"),
        *slot.ident,
        ("data-fuaran-rating-value", name(shown)),
        *slot.aria_disabled_attr,
    ]
    return element("span", attrs, stars + "".join(choices))


# ── The curve ────────────────────────────────────────────────────────────────

_CURVE_WIDTH, _CURVE_HEIGHT, _CURVE_PAD = 320.0, 200.0, 10.0


def _figure(value: float) -> str:
    return _rounded_text(value, 4)


def _scale(value: Value) -> tuple[float, float]:
    ends = value.fields if isinstance(value, Obj) else {}
    low, high = _as_number(ends.get("min")), _as_number(ends.get("max"))
    return 0.0 if low is None else low, 1.0 if high is None else high


def _held_knots(slot: Slot, xs: tuple[float, float], ys: tuple[float, float]) -> list[Knot]:
    """The knots a slot holds, or the straight line across the scales where they are not a curve."""
    held = _items(held_value(slot.value, slot.sources))
    pairs = [_items(item) or () for item in held or ()]
    knots = read_knots([[_as_number(c) for c in pair] for pair in pairs])
    return seeded_curve(*xs, *ys) if isinstance(knots, str) or check_knots(knots) is not None else knots


def _curve(slot: Slot) -> str:
    """The curve drawn through its knots, for the eye alone, above a table of the knots in number inputs, which
    is what is read aloud and what a form sends."""
    xs, ys = _scale(slot.kind.fields.get("x")), _scale(slot.kind.fields.get("y"))
    knots = _held_knots(slot, xs, ys)

    def at(x: float, y: float) -> tuple[str, str]:
        return (
            _figure(_CURVE_PAD + (x - xs[0]) / (xs[1] - xs[0]) * (_CURVE_WIDTH - 2.0 * _CURVE_PAD)),
            _figure(_CURVE_PAD + (ys[1] - y) / (ys[1] - ys[0]) * (_CURVE_HEIGHT - 2.0 * _CURVE_PAD)),
        )

    dots = "".join(
        element("circle", [("class", "fuaran-curve-knot"), ("cx", cx), ("cy", cy), ("r", "5")])
        for cx, cy in (at(*knot) for knot in knots)
    )
    frame = element(
        "rect",
        [
            ("class", "fuaran-curve-frame"),
            ("x", _figure(_CURVE_PAD)),
            ("y", _figure(_CURVE_PAD)),
            ("width", _figure(_CURVE_WIDTH - 2.0 * _CURVE_PAD)),
            ("height", _figure(_CURVE_HEIGHT - 2.0 * _CURVE_PAD)),
        ],
    )
    path = element(
        "path", [("class", "fuaran-curve-line"), ("d", _curve_path(slot.kind.fields.get("method"), knots, at))]
    )
    drawing = element(
        "svg",
        [
            ("class", "fuaran-curve-plot"),
            ("viewBox", f"0 0 {_figure(_CURVE_WIDTH)} {_figure(_CURVE_HEIGHT)}"),
            ("aria-hidden", "true"),
            ("focusable", "false"),
        ],
        frame + path + dots,
    )

    def cell(k: int, axis: str, value: float, scale: tuple[float, float]) -> str:
        knot = f"knot {k + 1} of {len(knots)}, {axis}"
        attrs = [
            ("name", f"{slot.id}[{k}][{axis}]"),
            ("min", _figure(scale[0])),
            ("max", _figure(scale[1])),
            ("step", "any"),
            ("aria-label", f"{slot.label}, {knot}" if slot.label else knot),
            ("data-fuaran-curve-knot", str(k)),
            ("data-fuaran-curve-axis", axis),
            ("value", _figure(value)),
            *slot.disabled_attr,
        ]
        return element("td", [], _input("fuaran-form-input fuaran-curve-figure", "number", [], attrs))

    head = "".join(text_element("th", [("scope", "col")], axis) for axis in ("x", "y"))
    rows = "".join(element("tr", [], cell(k, "x", x, xs) + cell(k, "y", y, ys)) for k, (x, y) in enumerate(knots))
    table = element("thead", [], element("tr", [], head)) + element("tbody", [], rows)
    return element(
        "span",
        [("class", "fuaran-curve"), *slot.ident, *slot.aria_disabled_attr],
        element("span", [("class", "fuaran-curve-drawing")], drawing)
        + element("table", [("class", "fuaran-curve-table")], table),
    )


def _curve_path(method: Value, knots: list[Knot], at: Callable[[float, float], tuple[str, str]]) -> str:
    from ..charts import _curve_slopes

    def point(x: float, y: float) -> str:
        return " ".join(at(x, y))

    parts = [f"M {point(*knots[0])}"]
    slopes = _curve_slopes(knots) if method == "monotoneCubic" else []
    for k, ((xa, ya), (xb, yb)) in enumerate(zip(knots, knots[1:], strict=False)):
        if slopes:
            third = (xb - xa) / 3.0
            first = point(xa + third, ya + slopes[k] * (xb - xa) / 3.0)
            second = point(xb - third, yb - slopes[k + 1] * (xb - xa) / 3.0)
            parts.append(f"C {first}, {second}, {point(xb, yb)}")
        elif method == "step":
            parts.append(f"L {point(xb, ya)} L {point(xb, yb)}")
        else:
            parts.append(f"L {point(xb, yb)}")
    return " ".join(parts)


_CONTROLS: dict[str | None, Callable[[Slot], str]] = {
    "Text": _text,
    "TextArea": _text_area,
    "Number": _number,
    "RangedNumber": _number,
    "Slider": _slider,
    "Checkbox": _checkbox,
    "Toggle": _toggle,
    "Choice": _choice,
    "SegmentedChoice": _segmented_choice,
    "Range": _range,
    "DateTime": _date_time,
    "DateTimeRange": _date_time_range,
    "Combobox": _combobox,
    "Tokens": _tokens,
    "Rating": _rating,
    "Color": _color,
    "Curve": _curve,
}


def draw_control(slot: Slot) -> str:
    """The control of ``slot``'s kind. A kind this host does not know, which only a tree built in code can hold,
    is a text input."""
    return _CONTROLS.get(slot.kind.tag, _text)(slot)
