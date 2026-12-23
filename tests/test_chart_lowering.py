"""Chart → Drawing lowering — cross-host byte-parity (Phase 534, S4).

The Python lowering (:mod:`fuaran_ui.charts`) must reproduce the shared
``wire-format-fixtures/chart-lowering/*`` goldens byte-for-byte — the same
fixtures the F# reference (``Fuaran.UI.Charts.lower``) and the TypeScript host
certify against. Each case ships an ``<name>.input.json`` (the neutral ChartSpec
+ data contract) and an ``<name>.expected.json`` (the canonical themed Drawing
node JSON). Skipped when the corpus is absent (a standalone checkout), mirroring
the render-parity pattern.
"""

from __future__ import annotations

import dataclasses
import json
import pathlib
from collections.abc import Callable
from dataclasses import replace
from typing import Any
from xml.etree import ElementTree

import pytest

from _corpus import CORPUS_ROOT, corpus_available

# The Phase-882 calendar is a NORMATIVE cross-host spec (§4h), so its properties
# are asserted directly rather than inferred from pixel positions — which means
# reaching for the module-private helpers that implement it.
from fuaran_ui.charts import (
    MAX_SERIES,
    TABLE_ROW_LIMIT,
    ChartSeries,
    ChartSpec,
    ChartTable,
    RefusedChart,
    _choose_temporal_step,
    _civil_from_days,
    _days_from_civil,
    _decade_of,
    _is_leap_year,
    _nominal_days,
    _temporal_domain,
    _temporal_label,
    _temporal_ticks,
    _TemporalStep,
    _trunc_div,
    _try_parse_day,
    derived_series_fields,
    lower,
    lower_node,
    table_model,
    try_lower_with_diagnostics,
)
from fuaran_ui.model import Arr, Obj
from fuaran_ui.renderer.chart_table import ChartTablePolicy
from fuaran_ui.renderer.document import render_markdown
from fuaran_ui.renderer.render import Renderer, render_html
from fuaran_ui.schema import types as t
from fuaran_ui.schema.decode import decode_node
from fuaran_ui.schema.encode import encode_node
from fuaran_ui.ui import fuaran
from fuaran_ui.validator.validate import validate_node

_CHART_LOWERING_DIR = CORPUS_ROOT / "chart-lowering"


def _cases() -> list[str]:
    if not corpus_available() or not _CHART_LOWERING_DIR.is_dir():
        return []
    return sorted(p.name[: -len(".input.json")] for p in _CHART_LOWERING_DIR.glob("*.input.json"))


def _text_source(raw: object) -> object | None:
    """The corpus carries a ``TextSource`` in canonical wire JSON; the lowering
    takes this host's ``Value`` model. Every arm crosses the lowering unresolved
    (Phase 1143), so all three decode here; a binding arm no fixture uses raises
    rather than being invented, exactly as ``valueFormat`` refuses one.
    """
    if raw is None or isinstance(raw, str):
        # The bare string IS the canonical Literal form (WIRE_FORMAT 16).
        return raw
    assert isinstance(raw, dict), raw
    tag = raw.get("$type")
    if tag == "Literal":
        return raw["text"]
    if tag == "Bound":
        binding = raw["binding"]
        assert binding.get("$type") == "Static", f"unsupported Bound binding {binding.get('$type')}"
        return Obj("Bound", {"binding": Obj("Static", {"value": binding["value"]})})
    if tag == "I18n":
        return Obj("I18n", {"args": Obj(None, dict(raw.get("args") or {})), "key": raw["key"]})
    raise AssertionError(f"chart-lowering input: unsupported TextSource {tag}")


def _annotation_x(raw: dict) -> Obj:
    """The corpus carries an annotation's x address in canonical wire JSON; the
    lowering takes this host's ``Value`` model."""
    tag = raw.get("$type")
    if tag == "Category":
        return Obj("Category", {"key": raw["key"]})
    if tag == "Date":
        return Obj("Date", {"iso": raw["iso"]})
    raise AssertionError(f"chart-lowering input: unsupported ChartAnnotationX {tag}")


def _annotation_range(raw: dict) -> Obj:
    tag = raw.get("$type")
    if tag == "ValueRange":
        return Obj("ValueRange", {"from": raw["from"], "to": raw["to"]})
    if tag == "XRange":
        return Obj("XRange", {"from": _annotation_x(raw["from"]), "to": _annotation_x(raw["to"])})
    raise AssertionError(f"chart-lowering input: unsupported ChartAnnotationRange {tag}")


def _annotation(raw: dict) -> Obj:
    fields: dict = {}
    if "label" in raw:
        fields["label"] = _text_source(raw["label"])
    tag = raw.get("$type")
    if tag in ("ReferenceLine", "ReferenceLineX"):
        fields["value"] = raw["value"]
        return Obj(tag, fields)
    if tag == "EventMarker":
        fields["at"] = _annotation_x(raw["at"])
        return Obj("EventMarker", fields)
    if tag == "RangeBand":
        fields["range"] = _annotation_range(raw["range"])
        return Obj("RangeBand", fields)
    raise AssertionError(f"chart-lowering input: unsupported ChartAnnotation {tag}")


def _spec_and_rows(inp: dict) -> tuple[ChartSpec, list[dict]]:
    # Phase 876 — `valueFormat` is a WIRE field carried in canonical `Format`
    # JSON; `axisUnitMode` is a harness-only STYLE selector (the chart style is
    # a lowering parameter, never wire), present so the corpus can pin every
    # mode. Both absent on the pre-876 cases.
    #
    # Phase 878 — `xTitle` / `yTitle` / `subtitle` are WIRE fields carried in the
    # same `TextSource` vocabulary as `title`, omitted when the author declared
    # none. Absent on every pre-878 case. Phase 1143 — every ARM crosses, so the
    # corpus spells `Bound` and `I18n` here too and `_text_source` decodes them.
    #
    # Phase 880 — `legendPosition` is a WIRE field carried as the bare enum name
    # (`Top | Right | Bottom | None`). ABSENT means the host default (`Right`),
    # never "no legend", so it is omitted on every pre-880 case even though the
    # picture many of them lower to moved when the default did.
    #
    # Phase 881 — `dataLabels` is a WIRE field carried as the bare enum name
    # (`Off | Ends`). ABSENT means `Off`, which is also the default, so it is
    # omitted on every pre-881 case AND every pre-881 golden is unchanged.
    #
    # Phase 882 — `xScale` is a WIRE field carried as the bare enum name
    # (`Category | Temporal`). ABSENT means `Category`, which is also the
    # default, so it is omitted on every pre-882 case AND every pre-882 golden
    # is unchanged — not one `.expected.json` was rewritten by the phase.
    spec = ChartSpec(
        kind=inp["kind"],
        x_field=inp["xField"],
        y_fields=tuple(inp["yFields"]),
        title=_text_source(inp.get("title")),
        stacked=bool(inp.get("stacked", False)),
        value_format=inp.get("valueFormat"),
        axis_unit_mode=inp.get("axisUnitMode", "Words"),
        x_title=_text_source(inp.get("xTitle")),
        y_title=_text_source(inp.get("yTitle")),
        subtitle=_text_source(inp.get("subtitle")),
        legend_position=inp.get("legendPosition"),
        data_labels=inp.get("dataLabels"),
        x_scale=inp.get("xScale"),
        # Phase 1490/1491/1492 — `annotations` is a WIRE field carried in
        # canonical `$type` JSON, omitted when the author declared none (so every
        # pre-1490 case AND every pre-1490 golden is unchanged). Every label
        # crosses UNRESOLVED, whichever arm it carries — the Phase 1143 text
        # contract at a new slot.
        annotations=([_annotation(a) for a in inp["annotations"]] if inp.get("annotations") is not None else None),
        # Phase 2655 — `scale` is a WIRE field carried in canonical `$type` JSON
        # (the mapping the lowering reads), omitted when absent.
        scale=inp.get("scale"),
        # Phase 2809 — `withheldField` is a WIRE field carried as a string,
        # omitted when absent.
        withheld_field=inp.get("withheldField"),
        # Phase 2654 — the mark channels, WIRE fields omitted when absent.
        interval=(inp["interval"]["low"], inp["interval"]["high"]) if "interval" in inp else None,
        size_field=inp.get("sizeField"),
        sort_by=(inp["sortBy"]["field"], inp["sortBy"]["direction"]) if "sortBy" in inp else None,
        path_field=inp.get("pathField"),
        # Phase 2843 — the layout members, WIRE fields omitted when absent.
        orientation=inp.get("orientation"),
        facet_field=inp.get("facetField"),
    )
    return spec, list(inp["data"])


_cases_available = pytest.mark.skipif(
    not _cases(),
    reason=f"chart-lowering fixtures not found at {_CHART_LOWERING_DIR}",
)


@_cases_available
@pytest.mark.parametrize("name", _cases())
def test_lowers_byte_identical_to_golden(name: str) -> None:
    inp = json.loads((_CHART_LOWERING_DIR / f"{name}.input.json").read_text(encoding="utf-8"))
    expected = (_CHART_LOWERING_DIR / f"{name}.expected.json").read_text(encoding="utf-8")
    spec, rows = _spec_and_rows(inp)
    got = encode_node(lower_node(f"chart-{name}", spec, rows))
    assert got == expected, f"{name}: lowering drifted from golden"


@_cases_available
@pytest.mark.parametrize("name", _cases())
def test_lowering_is_order_independent(name: str) -> None:
    # The lowering reads row fields by name, so a reversed field-insertion order
    # must produce an identical Drawing.
    inp = json.loads((_CHART_LOWERING_DIR / f"{name}.input.json").read_text(encoding="utf-8"))
    spec, rows = _spec_and_rows(inp)
    reversed_rows = [dict(reversed(list(r.items()))) for r in rows]
    a = encode_node(lower_node("c", spec, rows))
    b = encode_node(lower_node("c", spec, reversed_rows))
    assert a == b, f"{name}: field-order-dependent"


def test_headless_chart_renders_real_inline_svg() -> None:
    # A Chart node with resolved embedded rows renders as first-party inline SVG
    # (via the lowering), not the client-hydration placeholder (Phase 534 wiring).
    from fuaran_ui.model import Arr, Node, Obj
    from fuaran_ui.renderer import render_html

    rows = Arr(
        [
            Obj(None, {"quarter": "Q1", "revenue": 120}),
            Obj(None, {"quarter": "Q2", "revenue": 150}),
        ]
    )
    chart = Node(
        id="chart-demo",
        kind=Obj(
            "Chart",
            {
                "kind": "Bar",
                "xField": "quarter",
                "yFields": Arr(["revenue"]),
                "title": Obj("Literal", {"text": "Revenue by quarter"}),
                "stacked": False,
                "source": Obj("Static", {"value": rows}),
            },
        ),
    )
    html = render_html(chart)
    assert "<svg" in html
    assert "fuaran-drawing" in html
    assert "ssr-placeholder" not in html
    # A bar rectangle from the series geometry made it into the SVG.
    assert "#1a86ac" in html


# ── SSR bridge coverage (the wire-node → ChartSpec seam) ─────────────────────
# The parametrized goldens above exercise the LOWERING with a hand-built
# ChartSpec; these pin the other half — that the renderer's `_lower_chart`
# bridge actually carries the declared wire fields (`valueFormat`, `xTitle`,
# `yTitle`, `subtitle`) into the spec, so a dropped field cannot silently
# regress to the lowering's defaults again (the Phase 876/878 SSR gap).

_SSR_NODE_FIXTURES: dict[str, tuple[str, ...]] = {
    # Phase 876 — Currency GBP: ticks carry the symbol only when the declared
    # format crossed the bridge (unformatted ticks are bare numbers).
    "chart-value-format": ("£",),
    # Phase 878 — the subtitle draws only when declared (it has no fallback).
    "chart-axis-titles": ("Millions of £",),
}


@pytest.mark.parametrize("name", sorted(_SSR_NODE_FIXTURES))
def test_ssr_bridge_carries_declared_wire_fields(name: str) -> None:
    from fuaran_ui import decode_node
    from fuaran_ui.renderer import render_html

    path = CORPUS_ROOT / "nodes" / f"{name}.json"
    if not path.is_file():
        pytest.skip(f"corpus fixture nodes/{name}.json not found under {CORPUS_ROOT}")
    result = decode_node(path.read_text(encoding="utf-8"))
    assert result.ok, getattr(result, "error", result)
    html = render_html(result.value)
    assert "<svg" in html and "ssr-placeholder" not in html
    for needle in _SSR_NODE_FIXTURES[name]:
        assert needle in html, f"{name}: declared wire field did not reach the SVG ({needle!r})"


def test_ssr_bridge_passes_all_declared_chart_fields() -> None:
    # Discriminating values: the axis titles DIFFER from the capitalised
    # field-name fallbacks and the format is Percent, so each assertion fails
    # individually if its field is dropped by the bridge (a corpus fixture
    # whose declared titles coincide with the fallbacks cannot catch that).
    from fuaran_ui import decode_node
    from fuaran_ui.renderer import render_html

    wire = json.dumps(
        {
            "id": "chart-bridge",
            "kind": {
                "$type": "Chart",
                "kind": "Bar",
                "xField": "quarter",
                "yFields": ["share"],
                "stacked": False,
                "title": "Market share",
                "subtitle": "Share of segment",
                "xTitle": "Fiscal quarter",
                "yTitle": "Segment share",
                "valueFormat": {"$type": "Percent"},
                "source": {
                    "$type": "Static",
                    "value": [
                        {"quarter": "Q1", "share": 0.42},
                        {"quarter": "Q2", "share": 0.55},
                    ],
                },
            },
        }
    )
    result = decode_node(wire)
    assert result.ok, getattr(result, "error", result)
    html = render_html(result.value)
    assert "<svg" in html and "ssr-placeholder" not in html
    assert "Fiscal quarter" in html  # x_title (fallback would be "Quarter")
    assert "Segment share" in html  # y_title (fallback would be "Share")
    assert "Share of segment" in html  # subtitle (absent without the bridge)
    assert ">0%<" in html  # value_format Percent (a bare "0" tick without it)


def test_ssr_bridge_carries_non_literal_text_sources() -> None:
    # Phase 1143 — the four TextSource-typed fields cross the bridge UNRESOLVED
    # and resolve at RENDER time. Until 1143 this bridge kept the LITERAL arm
    # only: a Bound title vanished from the picture entirely and a Bound axis
    # name was silently replaced by the capitalised column name, which is what
    # makes the second assertion below the discriminating one — the fallback
    # standing IS the old behaviour, and it reads as a perfectly ordinary chart.
    from fuaran_ui import decode_node
    from fuaran_ui.renderer import render_html

    bound = {"$type": "Bound", "binding": {"$type": "Static", "value": "Resolved at render time"}}
    wire = json.dumps(
        {
            "id": "chart-bound-titles",
            "kind": {
                "$type": "Chart",
                "kind": "Bar",
                "xField": "quarter",
                "yFields": ["share"],
                "stacked": False,
                "title": bound,
                "xTitle": {
                    "$type": "Bound",
                    "binding": {"$type": "Static", "value": "Bound axis name"},
                },
                "source": {
                    "$type": "Static",
                    "value": [{"quarter": "Q1", "share": 0.42}, {"quarter": "Q2", "share": 0.55}],
                },
            },
        }
    )
    result = decode_node(wire)
    assert result.ok, getattr(result, "error", result)
    html = render_html(result.value)
    assert "<svg" in html and "ssr-placeholder" not in html
    assert "Resolved at render time" in html, "a Bound title was dropped at the bridge"
    assert "Bound axis name" in html, "a Bound axis title was dropped at the bridge"
    # The capitalised-field-name fallback answers ABSENCE only: a declared arm
    # is never substituted for because the bridge could not resolve it.
    assert ">Quarter<" not in html


def test_ssr_bridge_passes_legend_position() -> None:
    # Phase 880. Two halves, each discriminating against the default (`Right`):
    # the corpus fixture declares `Bottom`, so its render must DIFFER from the
    # same node with the declaration stripped; and an explicit `"None"`
    # suppresses the legend, so the series labels a two-series default legend
    # would draw must be absent.
    from fuaran_ui import decode_node
    from fuaran_ui.renderer import render_html

    def render_wire(wire: str) -> str:
        result = decode_node(wire)
        assert result.ok, getattr(result, "error", result)
        html = render_html(result.value, chart_table="Off")  # the drawing alone (Phase 2804)
        assert "<svg" in html and "ssr-placeholder" not in html
        return html

    fixture = CORPUS_ROOT / "nodes" / "chart-legend-position.json"
    if fixture.is_file():
        declared = json.loads(fixture.read_text(encoding="utf-8"))
        assert declared["kind"].pop("legendPosition") == "Bottom"
        stripped_html = render_wire(json.dumps(declared))
        declared_html = render_wire(fixture.read_text(encoding="utf-8"))
        assert declared_html != stripped_html, "declared legendPosition did not move the legend"

    none_wire = json.dumps(
        {
            "id": "chart-legend-none",
            "kind": {
                "$type": "Chart",
                "kind": "Bar",
                "xField": "region",
                "yFields": ["alpha_series", "beta_series"],
                "stacked": False,
                "legendPosition": "None",
                "source": {
                    "$type": "Static",
                    "value": [
                        {"region": "North", "alpha_series": 80, "beta_series": 100},
                        {"region": "South", "alpha_series": 130, "beta_series": 110},
                    ],
                },
            },
        }
    )
    # The legend's labels are the raw series names AS TEXT CONTENT (`>name<`);
    # the series geometry also carries them in `data-fuaran-mark` attributes,
    # so the text-node form is the discriminator. Positive control first: the
    # default legend draws them, so their disappearance is the suppression —
    # not a vacuously-true substring.
    stripped = json.loads(none_wire)
    del stripped["kind"]["legendPosition"]
    default_html = render_wire(json.dumps(stripped))
    assert ">alpha_series<" in default_html and ">beta_series<" in default_html
    html = render_wire(none_wire)
    assert ">alpha_series<" not in html
    assert ">beta_series<" not in html


def test_ssr_bridge_passes_data_labels() -> None:
    # Phase 881. The discriminator is a POSITIVE CONTROL first: the same wire
    # with the declaration stripped must NOT carry the value as a text node, so
    # the assertion cannot pass vacuously on a substring that was there anyway.
    # `120` and `150` are the bar values, and they appear as text ONLY as data
    # labels — the axis ticks of this chart are 0/50/100/150, so `>150<` alone
    # would be ambiguous and `>120<` is the one that is not.
    from fuaran_ui import decode_node
    from fuaran_ui.renderer import render_html

    def render_wire(wire: str) -> str:
        result = decode_node(wire)
        assert result.ok, getattr(result, "error", result)
        html = render_html(result.value, chart_table="Off")  # the drawing alone (Phase 2804)
        assert "<svg" in html and "ssr-placeholder" not in html
        return html

    ends_wire = json.dumps(
        {
            "id": "chart-ends",
            "kind": {
                "$type": "Chart",
                "kind": "Bar",
                "xField": "quarter",
                "yFields": ["revenue"],
                "stacked": False,
                "dataLabels": "Ends",
                "source": {
                    "$type": "Static",
                    "value": [
                        {"quarter": "Q1", "revenue": 120},
                        {"quarter": "Q2", "revenue": 150},
                    ],
                },
            },
        }
    )
    stripped = json.loads(ends_wire)
    del stripped["kind"]["dataLabels"]
    off_html = render_wire(json.dumps(stripped))
    assert ">120<" not in off_html  # negative control: Off writes no values

    html = render_wire(ends_wire)
    assert ">120<" in html  # the cap label the bridge now carries
    # …and it is set at the data-label size, which no chrome label uses.
    assert 'font-size="12px"' in html
    assert 'font-size="12px"' not in off_html


# ── Phase 882 — the temporal x-axis ──────────────────────────────────────────
#
# The calendar arithmetic is tested DIRECTLY (it is a normative spec five hosts
# mirror, so its properties are worth asserting rather than inferring from pixel
# positions); the lowering behaviour is read back off the drawing.


def test_calendar_conversions_are_exact_inverses_across_four_centuries() -> None:
    # The property that matters: the two conversions round-trip for EVERY day,
    # including the negative side of the epoch and the century leap rules. A
    # coprime stride samples all residues rather than a lattice. The range runs
    # well past -719468 so the `z - 146096` negative-bias branch is exercised too
    # — the one Python's floor division gets wrong.
    failures = [d for d in range(-900000, 900000, 977) if _days_from_civil(*_civil_from_days(d)) != d]
    assert failures == [], f"{len(failures)} sampled days did not round-trip"

    # The anchors, stated so a port has fixed points to check.
    assert _civil_from_days(0) == (1970, 1, 1)
    assert _days_from_civil(1970, 1, 1) == 0
    assert _days_from_civil(1969, 12, 31) == -1

    # 2000 is a leap year (÷400), 1900 is not (÷100, not ÷400) — the pair a naive
    # four-year rule gets wrong.
    assert _is_leap_year(2000)
    assert not _is_leap_year(1900)
    assert _days_from_civil(2000, 3, 1) - _days_from_civil(2000, 2, 1) == 29
    assert _days_from_civil(1900, 3, 1) - _days_from_civil(1900, 2, 1) == 28

    # THE PYTHON-SPECIFIC HAZARD, pinned with its counterfactual so the guard
    # cannot be silently removed: `//` FLOORS, and the algorithms' two
    # negative-bias branches need TRUNCATION toward zero. A floor-divided
    # `days_from_civil` is off by one for a pre-year-0 date, which would put this
    # host's day numbers a day away from every other host's.
    def floored_days_from_civil(year: int, month: int, day: int) -> int:
        y = year - 1 if month <= 2 else year
        era = (y if y >= 0 else y - 399) // 400
        yoe = y - era * 400
        mp = month - 3 if month > 2 else month + 9
        doy = (153 * mp + 2) // 5 + day - 1
        doe = yoe * 365 + yoe // 4 - yoe // 100 + doy
        return era * 146097 + doe - 719468

    assert _trunc_div(-399, 400) == 0, "truncation toward zero, not the floor's -1"
    assert floored_days_from_civil(-220, 3, 15) != _days_from_civil(-220, 3, 15)
    assert floored_days_from_civil(2026, 1, 15) == _days_from_civil(2026, 1, 15), "identical where non-negative"


def test_iso_date_parser_is_strict_and_a_timestamp_keeps_only_its_date() -> None:
    assert _try_parse_day("2026-01-15") is not None  # the canonical form
    assert _try_parse_day("2000-02-29") is not None  # a real leap day

    # A timestamp's TIME-OF-DAY is discarded — the axis's unit is the day, so
    # 00:01 and 23:59 are the same value. That is the whole of the time-zone
    # policy, and it is why no host needs one.
    assert _try_parse_day("2026-01-15T10:30:00Z") == _try_parse_day("2026-01-15")

    # Refused: an impossible calendar date, a month out of range, a day the month
    # lacks, a locale spelling, a bare year, and the empty cell. Admitting any of
    # them would be the string-sniffing this axis exists to avoid.
    for bad in ("1900-02-29", "2026-13-01", "2026-00-10", "2026-01-32", "15/01/2026", "2026", ""):
        assert _try_parse_day(bad) is None, f"{bad!r} is not a canonical ISO date"

    # And an unparseable cell reads as the EPOCH rather than raising — the
    # lowering stays total; FUARAN097 is the loud part, upstream.
    unread, epoch = (
        lower(ChartSpec("Line", "d", ("v",), x_scale="Temporal"), [{"d": day, "v": 1.0}, {"d": "1970-01-05", "v": 2.0}])
        for day in ("not a date", "1970-01-01")
    )
    assert [s for s in unread.fields["shapes"].items if s.tag == "Polyline"] == [
        s for s in epoch.fields["shapes"].items if s.tag == "Polyline"
    ]


def test_tick_ladder_picks_a_calendar_nice_step_and_formats_to_the_granularity() -> None:
    if not _cases():
        pytest.skip("chart-lowering fixtures not found")

    def step_and_first(name: str) -> tuple[_TemporalStep, int]:
        inp = json.loads((_CHART_LOWERING_DIR / f"{name}.input.json").read_text(encoding="utf-8"))
        days = [_try_parse_day(str(r[inp["xField"]])) for r in inp["data"]]
        lo, hi = _temporal_domain(days)
        return _choose_temporal_step(6, lo, hi), days[0]

    def expect(name: str, unit: str, count: int, sample: str) -> None:
        step, first = step_and_first(name)
        assert (step.unit, step.count) == (unit, count), f"{name}: rung"
        assert _temporal_label(step, first) == sample, f"{name}: label shape"

    # The three granularity regimes, read off the CHOSEN RUNG rather than off the
    # picture: one rung decides both the positions and the format.
    expect("line-temporal-daily", "Days", 5, "05 Jan 26")
    expect("bar-temporal-monthly", "Months", 6, "Jan 26")
    expect("line-temporal-yearly", "Years", 2, "2017")

    # The FORMAT BOUNDARIES: the adjacent rungs the two thresholds separate. 10
    # days is the last nominal under 27; one month (30.436875) the first over. Six
    # months (182.6) is the last under 365; one year (365.2425) the first over.
    expect("line-temporal-format-day-boundary", "Days", 10, "02 Mar 26")
    expect("line-temporal-format-month-boundary", "Months", 1, "Jan 26")
    expect("line-temporal-format-halfyear-boundary", "Months", 6, "Jan 24")
    expect("line-temporal-format-year-boundary", "Years", 1, "2021")

    # The thresholds themselves, on the nominals, so the arithmetic is checkable
    # without a fixture.
    assert _nominal_days(_TemporalStep("Days", 10)) <= 27.0
    assert _nominal_days(_TemporalStep("Months", 1)) > 27.0  # 30.436875
    assert _nominal_days(_TemporalStep("Months", 6)) <= 365.0
    assert _nominal_days(_TemporalStep("Years", 1)) > 365.0  # 365.2425

    # The ladder is total: a millennium-wide domain still resolves, and it does so
    # without generating a tick per day on the way.
    wide = _choose_temporal_step(6, _days_from_civil(1000, 1, 1), _days_from_civil(2000, 1, 1))
    assert wide.unit == "Years"
    assert wide.count >= 200


def test_month_and_year_rungs_land_on_calendar_boundaries_not_data_offsets() -> None:
    # The quarters fall out of the alignment rule rather than being a case of
    # their own: `(month-1) % 3 == 0` IS Jan/Apr/Jul/Oct.
    quarters = [
        _civil_from_days(d)
        for d in _temporal_ticks(
            _TemporalStep("Months", 3), _days_from_civil(2026, 1, 15), _days_from_civil(2027, 12, 20)
        )
    ]
    assert all(d == 1 and (m - 1) % 3 == 0 for _, m, d in quarters)
    assert quarters[0] == (2026, 4, 1), "the first is INSIDE the domain, not at its start"

    # A year rung anchors on the January 1 of years divisible by the step — so a
    # decade chart ticks 2020, 2030, never 2021, 2031.
    decades = [
        _civil_from_days(d)[0]
        for d in _temporal_ticks(_TemporalStep("Years", 10), _days_from_civil(2013, 6, 1), _days_from_civil(2044, 6, 1))
    ]
    assert decades == [2020, 2030, 2040]

    # A DAY rung steps from the domain's own start, because a "nice" 5-day
    # boundary does not exist.
    assert _temporal_ticks(_TemporalStep("Days", 5), 100, 118) == [100, 105, 110, 115]


def _shapes_of(spec: ChartSpec, rows: list[dict]) -> list[Obj]:
    shapes = lower(spec, rows).fields["shapes"]
    assert isinstance(shapes, Arr)
    return [s for s in shapes.items if isinstance(s, Obj)]


def _fixture_spec(name: str) -> tuple[ChartSpec, list[dict]]:
    inp = json.loads((_CHART_LOWERING_DIR / f"{name}.input.json").read_text(encoding="utf-8"))
    return _spec_and_rows(inp)


@_cases_available
def test_temporal_axis_is_continuous_marks_at_the_dates_labels_centred_on_them() -> None:
    # The x tick marks are the short segments hanging below the spine — the same
    # reader the band/continuous split uses.
    spec, rows = _fixture_spec("line-temporal-daily")
    shapes = _shapes_of(spec, rows)

    def is_line(s: Obj) -> bool:
        return s.tag == "Line"

    spine_y = max(s.fields["y1"] for s in shapes if is_line(s) and s.fields["y1"] == s.fields["y2"])
    mark_xs = sorted(
        s.fields["x1"]
        for s in shapes
        if is_line(s) and s.fields["x1"] == s.fields["x2"] and s.fields["y1"] == spine_y and s.fields["y2"] > spine_y
    )
    # SIX ticks from thirty rows: the count follows the tick rule, not the row
    # count — which is the whole difference from a band axis, where it would be
    # thirty-one boundaries.
    assert len(mark_xs) == 6

    labelled = sorted(
        (s.fields["x"], s.fields["text"])
        for s in shapes
        if s.tag == "Label"
        and s.fields["y"] > spine_y
        and isinstance(s.fields.get("style"), Obj)
        and "opacity" in s.fields["style"].fields
        # `Middle`-anchored excludes the y axis's lowest tick label, which also
        # sits below the spine but is `End`-anchored in the left margin.
        and s.fields["style"].fields.get("textAnchor") == "Middle"
        and "rotation" not in s.fields["style"].fields
    )
    assert [x for x, _ in labelled] == mark_xs, "a continuous label sits AT its mark, not beside it"
    assert [t for _, t in labelled] == [
        "05 Jan 26",
        "10 Jan 26",
        "15 Jan 26",
        "20 Jan 26",
        "25 Jan 26",
        "30 Jan 26",
    ], "and reads at the data's own granularity"


@_cases_available
def test_vertical_gridlines_follow_from_the_axis_being_continuous() -> None:
    # A temporal BAR chart has them too — the rule is a property, not a kind
    # list. The GRID opacity (0.12) is the discriminator: the axis spines and the
    # tick marks carry the axis opacity.
    def vertical_rules(name: str) -> int:
        spec, rows = _fixture_spec(name)
        count = 0
        for s in _shapes_of(spec, rows):
            if s.tag != "Line" or s.fields["x1"] != s.fields["x2"] or s.fields["y2"] <= s.fields["y1"]:
                continue
            style = s.fields.get("style")
            if not isinstance(style, Obj):
                continue
            opacity = style.fields.get("opacity")
            if isinstance(opacity, Obj) and opacity.fields.get("value") == 0.12:
                count += 1
        return count

    assert vertical_rules("bar-temporal-monthly") == 4, "a temporal bar axis rules its dates"
    assert vertical_rules("bar-single") == 0, "a band axis has no positions to rule"


def test_a_dates_position_is_its_value_so_an_irregular_run_is_not_evenly_spaced() -> None:
    # The point of a temporal axis over a band one: 1 Jan, 2 Jan and 1 Feb are not
    # three equal steps. A band axis would draw them evenly and silently misstate
    # the data.
    rows = [
        {"day": "2026-01-01", "v": 1.0},
        {"day": "2026-01-02", "v": 2.0},
        {"day": "2026-02-01", "v": 3.0},
    ]
    base = ChartSpec(kind="Line", x_field="day", y_fields=("v",))

    def polyline_xs(spec: ChartSpec) -> list[float]:
        for s in _shapes_of(spec, rows):
            if s.tag == "Polyline":
                pts = s.fields["points"]
                assert isinstance(pts, Arr)
                return [p.fields["x"] for p in pts.items if isinstance(p, Obj)]
        raise AssertionError("no polyline")

    a, b, c = polyline_xs(ChartSpec(**{**base.__dict__, "x_scale": "Temporal"}))
    # One day out of thirty-one: the second point sits hard against the first,
    # and the third at the far edge.
    assert b - a < (c - b) / 10.0

    p, q, r = polyline_xs(base)
    assert round(q - p, 2) == round(r - q, 2), "a band axis spaces them evenly"


@_cases_available
def test_a_temporal_axis_suppresses_its_default_x_title_never_an_explicit_one() -> None:
    # §4e's rule, recorded by Phase 878 and wired here. The x-axis title is the
    # unrotated, opacity-free label on the canvas's bottom inset.
    def x_axis_title(spec: ChartSpec, rows: list[dict]) -> str:
        for s in _shapes_of(spec, rows):
            if s.tag != "Label" or s.fields["y"] != 388.0:
                continue
            style = s.fields.get("style")
            if isinstance(style, Obj) and "opacity" not in style.fields and "rotation" not in style.fields:
                text = s.fields["text"]
                assert isinstance(text, str)
                return text
        return ""

    spec, rows = _fixture_spec("line-temporal-daily")
    assert x_axis_title(spec, rows) == "", "no fallback title on a date axis"

    # The band twin of the same chart DOES title itself, so the suppression is
    # attributable to the scale and to nothing else.
    banded = ChartSpec(**{**spec.__dict__, "x_scale": None})
    assert x_axis_title(banded, rows) == "Day", "a category axis still falls back to the field name"

    # And an explicit title always draws — the author overriding the default,
    # which the rule never touches.
    titled_spec, titled_rows = _fixture_spec("bar-temporal-x-title")
    assert x_axis_title(titled_spec, titled_rows) == "Reporting month"


@_cases_available
def test_the_label_ladder_governs_a_temporal_axiss_tick_labels_too() -> None:
    # Every ordinary temporal fixture rests FLAT — six short date labels in a
    # comfortable pitch — and the crowded one escalates, uniformly. Keyed on the
    # x-label baseline exactly, because the y axis's lowest tick label also sits
    # below the plot bottom and a looser reader picks it up.
    def rotations(name: str) -> set[float | None]:
        spec, rows = _fixture_spec(name)
        shapes = _shapes_of(spec, rows)
        spine_y = max(
            s.fields["y1"]
            for s in shapes
            if s.tag == "Line" and s.fields["y1"] == s.fields["y2"] and s.fields["x1"] < s.fields["x2"]
        )
        baseline = round(spine_y + 20.0, 2)
        out: set[float | None] = set()
        for s in shapes:
            if s.tag != "Label" or s.fields["y"] != baseline:
                continue
            style = s.fields.get("style")
            if isinstance(style, Obj) and "opacity" in style.fields:
                rot = style.fields.get("rotation")
                out.add(rot if isinstance(rot, float) else None)
        return out

    assert rotations("line-temporal-daily") == {None}, "a roomy date axis reads flat"
    assert rotations("line-temporal-vertical-labels") == {-90.0}, "a crowded one goes vertical — never a mix"


@_cases_available
def test_an_absent_x_scale_is_byte_identical_to_an_explicit_category() -> None:
    # The stronger form the corpus cannot state: the default is not merely
    # similar to absence, it is the same bytes. Which is why every pre-882 golden
    # is unmoved.
    for name in _cases():
        inp = json.loads((_CHART_LOWERING_DIR / f"{name}.input.json").read_text(encoding="utf-8"))
        if inp.get("xScale") is not None:
            continue
        spec, rows = _spec_and_rows(inp)
        explicit = ChartSpec(**{**spec.__dict__, "x_scale": "Category"})
        assert encode_node(lower_node("c", explicit, rows)) == encode_node(lower_node("c", spec, rows)), (
            f"{name}: Category must be indistinguishable from absent"
        )


@_cases_available
def test_a_temporal_declaration_on_a_pie_is_inert() -> None:
    # Dead intent the lowering cannot honour, neutralised rather than
    # half-applied: a pie's picture must not depend on a scale it never reads.
    spec, rows = _fixture_spec("pie-quarters")
    temporal = ChartSpec(**{**spec.__dict__, "x_scale": "Temporal"})
    assert encode_node(lower_node("c", temporal, rows)) == encode_node(lower_node("c", spec, rows))


def test_ssr_bridge_passes_x_scale() -> None:
    # The bridge half. Positive control first: with the declaration stripped the
    # axis is a band one and falls back to the capitalised field name as its x
    # title; declared, the title is suppressed and the labels read as dates.
    from fuaran_ui import decode_node
    from fuaran_ui.renderer import render_html

    def render_wire(wire: str) -> str:
        result = decode_node(wire)
        assert result.ok, getattr(result, "error", result)
        html = render_html(result.value, chart_table="Off")  # the drawing alone (Phase 2804)
        assert "<svg" in html and "ssr-placeholder" not in html
        return html

    temporal_wire = json.dumps(
        {
            "id": "chart-temporal",
            "kind": {
                "$type": "Chart",
                "kind": "Line",
                "xField": "day",
                "yFields": ["sessions"],
                "stacked": False,
                "xScale": "Temporal",
                "source": {
                    "$type": "Static",
                    "value": [
                        {"day": "2026-01-05", "sessions": 1200},
                        {"day": "2026-01-12", "sessions": 1450},
                        {"day": "2026-01-19", "sessions": 1310},
                        {"day": "2026-01-26", "sessions": 1580},
                    ],
                },
            },
        }
    )
    stripped = json.loads(temporal_wire)
    del stripped["kind"]["xScale"]
    band_html = render_wire(json.dumps(stripped))
    assert ">Day<" in band_html, "negative control: a band axis titles itself from the field"
    assert ">2026-01-05<" in band_html, "and labels the raw cell strings"

    html = render_wire(temporal_wire)
    assert ">Day<" not in html, "the declared date axis suppresses its fallback title"
    assert ">2026-01-05<" not in html, "and labels calendar ticks, not the cells"
    assert ">05 Jan 26<" in html


# ── Phase 921 — the accessible summary + the root's announced name ────────────
#
# The goldens above already pin the summary byte-for-byte on every fixture (it is
# a field of the Drawing they encode). These pin the GRAMMAR's arms by name, so a
# rewrite that keeps the goldens passing by regenerating them still has to answer
# for each rule, and they pin the root wiring that gets it ANNOUNCED.


def _summary(spec: ChartSpec, rows: list[dict[str, object]]) -> str:
    from fuaran_ui.charts import lower

    # 0.2.0 — the bare JSON string IS the canonical TextSource.Literal form.
    desc = lower(spec, rows).fields.get("description")
    assert isinstance(desc, str), "the lowering generated no summary"
    return desc


def test_summary_grammar_arms() -> None:
    rows: list[dict[str, object]] = [
        {"region": "North", "sales": 80.0, "target": 100.0},
        {"region": "South", "sales": 130.0, "target": 110.0},
        {"region": "East", "sales": 60.0, "target": 90.0},
    ]
    summary = _summary(
        ChartSpec(kind="Bar", x_field="region", y_fields=("sales", "target"), title="Sales vs target"),
        rows,
    )
    assert summary == ("Bar chart. 2 series: sales, target. 3 categories: North to East. Peak sales at South, 130.")

    # `stacked` earns a word only where it changes the geometry, and the peak is
    # a DATUM, never the stack total.
    stacked = _summary(
        ChartSpec(kind="Bar", x_field="region", y_fields=("sales", "target"), title="Sales", stacked=True),
        rows,
    )
    assert stacked.startswith("Stacked bar chart.")
    assert stacked.endswith("Peak sales at South, 130.")

    # …and not on a kind where the flag is ignored.
    line = _summary(ChartSpec(kind="Line", x_field="region", y_fields=("sales",), stacked=True), rows)
    assert line.startswith("Line chart.")


def test_summary_series_folding_and_clamp() -> None:
    five = [f"s{i}" for i in range(5)]
    rows: list[dict[str, object]] = [{"region": "North", **{f: 1.0 for f in five}}]
    summary = _summary(ChartSpec(kind="Bar", x_field="region", y_fields=tuple(five)), rows)
    assert "5 series: s0, s1, s2, s3, and 1 more" in summary

    # The per-name clamp is exactly 32 units INCLUDING the ellipsis.
    long_name = "monthly_recurring_revenue_in_pounds_sterling"
    clamped = _summary(
        ChartSpec(kind="Bar", x_field="region", y_fields=(long_name,)),
        [{"region": "a region name comfortably past the clamp", long_name: 1.0}],
    )
    assert "1 series: monthly_recurring_revenue_in_po…" in clamped
    assert "a region name comfortably past …" in clamped
    assert len("monthly_recurring_revenue_in_po…") == 32
    assert len(clamped) <= 320


def test_refused_pie_announces_nothing() -> None:
    # A refused pie draws no geometry and no legend, because either would be a
    # claim about data the drawing declined to show. A summary is the same claim.
    from fuaran_ui.charts import lower

    refused = lower(
        ChartSpec(kind="Pie", x_field="slice", y_fields=("a", "b")),
        [{"slice": "A", "a": 1.0, "b": 2.0}],
    )
    assert refused.fields.get("description") is None


def test_drawing_root_announces_its_description() -> None:
    # `role="img"` presents the drawing as ONE graphic and does not traverse into
    # it, and `<desc>` is not uniformly mapped to the accessible description — so
    # the root composes title + description into `aria-label`, the accessible NAME
    # every assistive technology announces. Byte-parity with the F# builder.
    from fuaran_ui import decode_node
    from fuaran_ui.renderer import render_html

    def render_drawing(title: str | None, description: str | None) -> str:
        kind: dict[str, object] = {
            "$type": "Drawing",
            "viewBox": {"minX": 0, "minY": 0, "width": 200, "height": 100},
            "shapes": [],
            "style": {},
        }
        if title is not None:
            kind["title"] = title
        if description is not None:
            kind["description"] = description
        result = decode_node(json.dumps({"id": "d", "kind": kind}))
        assert result.ok, getattr(result, "error", result)
        return render_html(result.value)

    both = render_drawing("Sales vs target", "Bar chart. 2 series: sales, target.")
    assert (
        '<svg class="fuaran-drawing" role="img" viewBox="0 0 200 100" '
        'aria-label="Sales vs target. Bar chart. 2 series: sales, target.">'
        "<title>Sales vs target</title>"
        "<desc>Bar chart. 2 series: sales, target.</desc></svg>"
    ) in both

    # The title is terminated only when it needs to be.
    assert 'aria-label="Really? D."' in render_drawing("Really?", "D.")
    assert 'aria-label="Plain. D."' in render_drawing("Plain", "D.")
    assert 'aria-label="D."' in render_drawing("", "D.")

    # A title-only or bare root is byte-identical to pre-921.
    assert ('<svg class="fuaran-drawing" role="img" viewBox="0 0 200 100"><title>Bars</title></svg>') in render_drawing(
        "Bars", None
    )
    assert "aria-label" not in render_drawing(None, None)

    # A description-only root announces the description alone.
    assert 'aria-label="One filled circle."' in render_drawing(None, "One filled circle.")

    # Hostile text is inert inside the ATTRIBUTE — the builder emits raw markup,
    # so its own XML escape is the whole defence.
    hostile = render_drawing('a"b', "<script>alert('x') & \"y\"</script>")
    assert ('aria-label="a&quot;b. &lt;script&gt;alert(&#39;x&#39;) &amp; &quot;y&quot;&lt;/script&gt;"') in hostile
    assert "<script>" not in hostile


# ── Phase 2568 — series read from the rows (`chart-lowering/derived-series/`, WIRE_FORMAT §3.6.29) ──
#
# A subfamily, so the top-level enumeration above does not reach it: an empty
# ``yFields`` plots every numeric column but ``xField``, Ordinal-ordered and named
# by column, and a table over the series cap is the refusal drawing.

_DERIVED_DIR = _CHART_LOWERING_DIR / "derived-series"


def _derived_cases() -> list[str]:
    if not corpus_available() or not _DERIVED_DIR.is_dir():
        return []
    return sorted(p.name[: -len(".input.json")] for p in _DERIVED_DIR.glob("*.input.json"))


def _derived_input(name: str) -> tuple[ChartSpec, list[dict]]:
    return _spec_and_rows(json.loads((_DERIVED_DIR / f"{name}.input.json").read_text(encoding="utf-8")))


_derived_available = pytest.mark.skipif(
    not _derived_cases(),
    reason=f"chart-lowering/derived-series fixtures not found at {_DERIVED_DIR}",
)


@_derived_available
def test_derived_series_subfamily_is_whole() -> None:
    names = _derived_cases()
    assert sorted(p.name[: -len(".expected.json")] for p in _DERIVED_DIR.glob("*.expected.json")) == names
    assert {"derived-no-numeric", "derived-one-numeric", "derived-over-series-cap"} <= set(names)


@_derived_available
@pytest.mark.parametrize("name", _derived_cases())
def test_derived_series_lower_byte_identical_to_golden(name: str) -> None:
    expected = (_DERIVED_DIR / f"{name}.expected.json").read_text(encoding="utf-8")
    spec, rows = _derived_input(name)
    assert spec.y_fields == ()
    assert encode_node(lower_node(f"chart-{name}", spec, rows)) == expected, f"{name}: drifted from golden"


@_derived_available
@pytest.mark.parametrize("name", _derived_cases())
def test_derived_series_ignore_the_column_order_the_document_writes(name: str) -> None:
    spec, rows = _derived_input(name)
    reversed_rows = [dict(reversed(list(r.items()))) for r in rows]
    assert encode_node(lower_node("c", spec, reversed_rows)) == encode_node(lower_node("c", spec, rows))


@_derived_available
@pytest.mark.parametrize("name", [n for n in _derived_cases() if n != "derived-over-series-cap"])
def test_derived_series_lower_to_the_bytes_of_the_chart_naming_the_same_columns(name: str) -> None:
    spec, rows = _derived_input(name)
    named = replace(spec, y_fields=tuple(derived_series_fields(spec.x_field, rows)))
    assert encode_node(lower_node("c", spec, rows)) == encode_node(lower_node("c", named, rows))


@_derived_available
def test_over_the_series_cap_is_the_refusal_never_a_truncation() -> None:
    spec, rows = _derived_input("derived-over-series-cap")
    assert len(derived_series_fields(spec.x_field, rows)) == MAX_SERIES + 1
    got = encode_node(lower_node("c", spec, rows))
    assert f"33 series exceeds the limit of {MAX_SERIES}" in got
    assert table_model(spec, rows) is None


def test_derived_series_read_numeric_columns_only_ordinal_ignoring_empty_cells() -> None:
    import datetime

    e_acute, astral, fullwidth_tilde = chr(0xE9), chr(0x1F600), chr(0xFF5E)
    rows = [
        {"x": "a", "b": 1, "a": 2.5, "t": "text", "f": True, "n": None, "d": datetime.date(2026, 1, 1), "o": [1]},
        {"x": "b", "b": None, "a": 3, "t": "more", "f": False, "n": 4, e_acute: 1, astral: 2, fullwidth_tilde: 3},
    ]
    # Ordinal is UTF-16 code units: the astral character's lead surrogate sorts
    # before U+FF5E, where a code-point sort would put it after.
    assert derived_series_fields("x", rows) == ["a", "b", "n", e_acute, astral, fullwidth_tilde]


# ── Phase 2655 — the Heatmap arm (`chart-lowering/heatmap/`, WIRE_FORMAT §3.6.35) ──
#
# A subfamily, so the top-level enumeration above does not reach it: a cell grid
# under a declared scale, binned onto the ramp; an absent pair or an empty value
# cell draws the surface; a grid over the cell budget is the refusal drawing.

_HEATMAP_DIR = _CHART_LOWERING_DIR / "heatmap"


def _heatmap_cases() -> list[str]:
    if not corpus_available() or not _HEATMAP_DIR.is_dir():
        return []
    return sorted(p.name[: -len(".input.json")] for p in _HEATMAP_DIR.glob("*.input.json"))


_heatmap_available = pytest.mark.skipif(
    not _heatmap_cases(),
    reason=f"chart-lowering/heatmap fixtures not found at {_HEATMAP_DIR}",
)


@_heatmap_available
@pytest.mark.parametrize("name", _heatmap_cases())
def test_heatmap_lowers_byte_identical_to_golden(name: str) -> None:
    inp = json.loads((_HEATMAP_DIR / f"{name}.input.json").read_text(encoding="utf-8"))
    expected = (_HEATMAP_DIR / f"{name}.expected.json").read_text(encoding="utf-8")
    spec, rows = _spec_and_rows(inp)
    assert spec.kind == "Heatmap"
    got = encode_node(lower_node(f"chart-{name}", spec, rows))
    assert got == expected, f"{name}: heatmap lowering drifted from golden"


@_heatmap_available
@pytest.mark.parametrize("name", _heatmap_cases())
def test_heatmap_lowering_is_order_independent(name: str) -> None:
    inp = json.loads((_HEATMAP_DIR / f"{name}.input.json").read_text(encoding="utf-8"))
    spec, rows = _spec_and_rows(inp)
    reversed_rows = [dict(reversed(list(r.items()))) for r in rows]
    assert encode_node(lower_node("c", spec, rows)) == encode_node(lower_node("c", spec, reversed_rows))


def test_heatmap_is_a_lowered_kind() -> None:
    from fuaran_ui.charts import LOWERED_KINDS

    assert "Heatmap" in LOWERED_KINDS


# Phase 2810 — a withheld cell is drawn apart from an absent one. The goldens above
# carry the byte-parity; these say what the bytes mean.


@_heatmap_available
def test_heatmap_withheld_vectors_are_present() -> None:
    names = _heatmap_cases()
    for name in ("heatmap-withheld-cells", "heatmap-withheld-diverging", "heatmap-withheld-only"):
        assert name in names


@_heatmap_available
def test_heatmap_withheld_cell_is_tipped_and_keyed_without_its_number() -> None:
    inp = json.loads((_HEATMAP_DIR / "heatmap-withheld-cells.input.json").read_text(encoding="utf-8"))
    spec, rows = _spec_and_rows(inp)
    got = encode_node(lower_node("c", spec, rows))
    assert "Q2 · A · withheld" in got
    assert '"text":"withheld"' in got
    assert "3 values withheld" in got
    assert "5 cells empty" in got
    assert "500" not in got


@_heatmap_available
@pytest.mark.parametrize("name", [n for n in _heatmap_cases() if not n.startswith("heatmap-withheld")])
def test_heatmap_declared_withheld_field_no_row_sets_is_byte_unchanged(name: str) -> None:
    inp = json.loads((_HEATMAP_DIR / f"{name}.input.json").read_text(encoding="utf-8"))
    spec, rows = _spec_and_rows(inp)
    flagged = [{**r, "suppressed": False} for r in rows]
    declared, _ = _spec_and_rows({**inp, "withheldField": "suppressed"})
    assert encode_node(lower_node("c", declared, flagged)) == encode_node(lower_node("c", spec, rows))


# ── Phase 2809 — missing and withheld values (`chart-lowering/withheld/`, WIRE_FORMAT §3.6.36) ──
#
# A subfamily for the heatmap's reason. A missing value is a gap on every arm,
# never a zero; a withheld row draws an outlined placeholder with its own mark and
# a "withheld" readout, and the summary counts it.

_WITHHELD_DIR = _CHART_LOWERING_DIR / "withheld"


def _withheld_cases() -> list[str]:
    if not corpus_available() or not _WITHHELD_DIR.is_dir():
        return []
    return sorted(p.name[: -len(".input.json")] for p in _WITHHELD_DIR.glob("*.input.json"))


_withheld_available = pytest.mark.skipif(
    not _withheld_cases(),
    reason=f"chart-lowering/withheld fixtures not found at {_WITHHELD_DIR}",
)


def _withheld_input(name: str) -> dict:
    return json.loads((_WITHHELD_DIR / f"{name}.input.json").read_text(encoding="utf-8"))


@_withheld_available
@pytest.mark.parametrize("name", _withheld_cases())
def test_withheld_lowers_byte_identical_to_golden(name: str) -> None:
    expected = (_WITHHELD_DIR / f"{name}.expected.json").read_text(encoding="utf-8")
    spec, rows = _spec_and_rows(_withheld_input(name))
    got = encode_node(lower_node(f"chart-{name}", spec, rows))
    assert got == expected, f"{name}: withheld lowering drifted from golden"


@_withheld_available
@pytest.mark.parametrize("name", _withheld_cases())
def test_withheld_lowering_is_order_independent(name: str) -> None:
    spec, rows = _spec_and_rows(_withheld_input(name))
    reversed_rows = [dict(reversed(list(r.items()))) for r in rows]
    assert encode_node(lower_node("c", spec, rows)) == encode_node(lower_node("c", spec, reversed_rows))


@_withheld_available
def test_a_declared_withheld_field_no_row_sets_changes_nothing() -> None:
    spec, rows = _spec_and_rows(_withheld_input("bar-missing"))
    flagged = [{**r, "suppressed": False} for r in rows]
    declared = dataclasses.replace(spec, withheld_field="suppressed")
    assert encode_node(lower_node("c", declared, flagged)) == encode_node(lower_node("c", spec, rows))


@_withheld_available
def test_a_withheld_number_reaches_no_tip_and_no_summary() -> None:
    spec, rows = _spec_and_rows(_withheld_input("bar-withheld"))
    got = encode_node(lower_node("c", spec, rows))
    assert "900" not in got
    assert "train · 10-20 · withheld" in got
    assert "2 values withheld" in got


# ── Phase 2654 — the mark channels (`chart-lowering/channels/`, WIRE_FORMAT §3.6.37, D39) ──
#
# The interval, the size, the declared order, the path and the x reference line. A
# subfamily for the heatmap's reason: the top-level enumeration above does not reach it.

_CHANNELS_DIR = _CHART_LOWERING_DIR / "channels"


def _channel_cases() -> list[str]:
    if not corpus_available() or not _CHANNELS_DIR.is_dir():
        return []
    return sorted(p.name[: -len(".input.json")] for p in _CHANNELS_DIR.glob("*.input.json"))


_channels_available = pytest.mark.skipif(
    not _channel_cases(),
    reason=f"chart-lowering/channels fixtures not found at {_CHANNELS_DIR}",
)


def _channel_input(name: str) -> dict:
    return json.loads((_CHANNELS_DIR / f"{name}.input.json").read_text(encoding="utf-8"))


@_channels_available
@pytest.mark.parametrize("name", _channel_cases())
def test_channels_lower_byte_identical_to_golden(name: str) -> None:
    expected = (_CHANNELS_DIR / f"{name}.expected.json").read_text(encoding="utf-8")
    spec, rows = _spec_and_rows(_channel_input(name))
    got = encode_node(lower_node(f"chart-{name}", spec, rows))
    assert got == expected, f"{name}: channel lowering drifted from golden"


@_channels_available
@pytest.mark.parametrize("name", _channel_cases())
def test_channel_lowering_is_order_independent(name: str) -> None:
    spec, rows = _spec_and_rows(_channel_input(name))
    reversed_rows = [dict(reversed(list(r.items()))) for r in rows]
    assert encode_node(lower_node("c", spec, rows)) == encode_node(lower_node("c", spec, reversed_rows))


@_channels_available
@pytest.mark.parametrize("name", [n for n in _channel_cases() if n.endswith("-neutralised")])
def test_a_neutralised_channel_lowers_as_its_absence(name: str) -> None:
    spec, rows = _spec_and_rows(_channel_input(name))
    annotations = [a for a in (spec.annotations or ()) if a.tag != "ReferenceLineX"]
    plain = replace(
        spec,
        interval=None,
        size_field=None,
        sort_by=None,
        path_field=None,
        annotations=annotations or None,
    )
    assert encode_node(lower_node("c", spec, rows)) == encode_node(lower_node("c", plain, rows))


@_channels_available
def test_a_withheld_row_reaches_no_channel_readout() -> None:
    spec, rows = _spec_and_rows(_channel_input("bar-interval"))
    got = encode_node(lower_node("c", spec, rows))
    assert "11 – 19" not in got
    assert "effect · E · 6 – 13" in got


# ── Phase 2843 — the layout members (`chart-lowering/layout/`, WIRE_FORMAT §3.6.43, D86) ──
#
# A horizontal Bar and the facet grid. A subfamily for the channels' reason: the
# top-level enumeration above does not reach it.

_LAYOUT_DIR = _CHART_LOWERING_DIR / "layout"


def _layout_cases() -> list[str]:
    if not corpus_available() or not _LAYOUT_DIR.is_dir():
        return []
    return sorted(p.name[: -len(".input.json")] for p in _LAYOUT_DIR.glob("*.input.json"))


_layout_available = pytest.mark.skipif(
    not _layout_cases(),
    reason=f"chart-lowering/layout fixtures not found at {_LAYOUT_DIR}",
)


def _layout_input(name: str) -> dict:
    return json.loads((_LAYOUT_DIR / f"{name}.input.json").read_text(encoding="utf-8"))


@_layout_available
@pytest.mark.parametrize("name", _layout_cases())
def test_layout_lowers_byte_identical_to_golden(name: str) -> None:
    expected = (_LAYOUT_DIR / f"{name}.expected.json").read_text(encoding="utf-8")
    spec, rows = _spec_and_rows(_layout_input(name))
    got = encode_node(lower_node(f"chart-{name}", spec, rows))
    assert got == expected, f"{name}: layout lowering drifted from golden"


@_layout_available
@pytest.mark.parametrize("name", [n for n in _layout_cases() if n.endswith("-neutralised")])
def test_a_neutralised_layout_member_lowers_as_its_absence(name: str) -> None:
    spec, rows = _spec_and_rows(_layout_input(name))
    plain = replace(spec, orientation=None, facet_field=None)
    assert encode_node(lower_node("c", spec, rows)) == encode_node(lower_node("c", plain, rows))


@_layout_available
def test_a_horizontal_bar_drops_event_markers_and_range_bands() -> None:
    spec, rows = _spec_and_rows(_layout_input("bar-horizontal-grouped"))
    marked = replace(
        spec,
        annotations=[
            Obj("EventMarker", {"at": Obj("Category", {"key": "South"})}),
            Obj("RangeBand", {"range": Obj("ValueRange", {"from": 10, "to": 20})}),
        ],
    )
    assert encode_node(lower_node("c", marked, rows)) == encode_node(
        lower_node("c", replace(spec, annotations=[]), rows)
    )


@_layout_available
def test_a_faceted_chart_past_the_cap_is_refused() -> None:
    spec, rows = _spec_and_rows(_layout_input("scatter-facets-refused"))
    assert "Chart not rendered: 13 facets exceeds the limit of 12." in encode_node(lower_node("c", spec, rows))
    # The picture would be unreadable; its values are not (Phase 3130).
    table = table_model(spec, rows)
    assert table is not None and table.row_count == len(rows)


@_layout_available
def test_a_panel_mark_carries_its_facet_key_and_the_table_names_the_panel() -> None:
    spec, rows = _spec_and_rows(_layout_input("bar-facets"))
    assert '"markId":"online|South|Q1"' in encode_node(lower_node("c", spec, rows))
    table = table_model(spec, rows)
    assert table is not None
    assert table.columns == ("quarter", "region", "online", "store")


# ── Phase 2804 — the data-table alternative ──────────────────────────────────
#
# The table model against the corpus's ``chart-lowering/table-model/`` goldens
# (the reference host's Phase 2776 subfamily: each case a byte copy of an existing
# input beside ``<name>.table.json``, the model in canonical JSON or ``null`` where
# the cost caps refuse the chart), and the renderer's markup against the reference
# SERVER renderer's bytes for the documents in ``tests/fixtures/chart_table/``
# (``<name>.reference.txt``, produced by ``render-oracle.fsx`` there; its header
# carries the command).

_TABLE_MODEL_DIR = _CHART_LOWERING_DIR / "table-model"
_CHART_TABLE_FIXTURES = pathlib.Path(__file__).parent / "fixtures" / "chart_table"


def _table_model_cases() -> list[str]:
    if not corpus_available() or not _TABLE_MODEL_DIR.is_dir():
        return []
    return sorted(p.name[: -len(".input.json")] for p in _TABLE_MODEL_DIR.glob("*.input.json"))


def _table_json(table: ChartTable | None) -> str:
    if table is None:
        return "null"
    assert isinstance(table.caption, str), "a table-model caption is a Literal in every corpus case"
    model = {
        "caption": table.caption,
        "columns": list(table.columns),
        "rowCount": table.row_count,
        "rows": [list(r) for r in table.rows],
    }
    return json.dumps(model, ensure_ascii=False, separators=(",", ":"))


_table_model_available = pytest.mark.skipif(
    not _table_model_cases(), reason=f"chart-lowering/table-model fixtures not found at {_TABLE_MODEL_DIR}"
)


@_table_model_available
def test_table_model_subfamily_is_whole() -> None:
    names = _table_model_cases()
    goldens = sorted(p.name[: -len(".table.json")] for p in _TABLE_MODEL_DIR.glob("*.table.json"))
    assert goldens == names
    # A subfamily that lost its cases would make the sweep below vacuous, and an
    # exclusion naming a case that is gone would outlive its reason.
    assert len(names) >= 25
    # The two charts that name no series: certified below with the rest (Phase 2872).
    assert set(names) >= {"derived-mixed-columns", "derived-over-series-cap"}


@_table_model_available
@pytest.mark.parametrize("name", _table_model_cases())
def test_table_model_byte_identical_to_golden(name: str) -> None:
    inp = json.loads((_TABLE_MODEL_DIR / f"{name}.input.json").read_text(encoding="utf-8"))
    expected = (_TABLE_MODEL_DIR / f"{name}.table.json").read_text(encoding="utf-8")
    spec, rows = _spec_and_rows(inp)
    assert _table_json(table_model(spec, rows)) == expected, f"{name}: table model drifted from golden"


def test_table_caption_is_the_title_unresolved_or_minted_from_the_kind() -> None:
    rows = [{"x": "p", "a": 1.0, "b": 2.0}]
    bound = Obj("Bound", {"binding": Obj("State", {"key": "title"})})
    titled = table_model(ChartSpec(kind="Bar", x_field="x", y_fields=("a", "b"), title=bound), rows)
    assert titled is not None
    assert titled.caption is bound
    untitled = table_model(ChartSpec(kind="Area", x_field="x", y_fields=("a", "b"), stacked=True), rows)
    assert untitled is not None
    assert untitled.caption == "Stacked area chart data"


def test_no_rows_or_a_refused_chart_offers_no_table() -> None:
    assert table_model(ChartSpec(kind="Bar", x_field="x", y_fields=("v",)), []) is None
    many = tuple(f"s{i}" for i in range(33))
    wide = [{"x": "q", **dict.fromkeys(many, 1.0)}]
    assert table_model(ChartSpec(kind="Bar", x_field="x", y_fields=many), wide) is None
    deep = [{"x": f"r{i}", "v": float(i)} for i in range(10_001)]
    assert table_model(ChartSpec(kind="Line", x_field="x", y_fields=("v",)), deep) is None


def test_past_the_row_limit_the_table_holds_the_first_rows_and_states_the_count() -> None:
    rows = [{"x": f"r{i}", "v": float(i)} for i in range(TABLE_ROW_LIMIT + 3)]
    table = table_model(ChartSpec(kind="Line", x_field="x", y_fields=("v",)), rows)
    assert table is not None
    assert len(table.rows) == TABLE_ROW_LIMIT
    assert table.row_count == TABLE_ROW_LIMIT + 3


def _chart_table_documents() -> list[str]:
    return sorted(p.stem for p in _CHART_TABLE_FIXTURES.glob("*.json"))


def _render_doc(doc: str, chart_table: ChartTablePolicy = "Offer") -> str:
    decoded = decode_node(doc)
    assert decoded.value is not None, "decode failed"
    return render_html(decoded.value, chart_table=chart_table)


def _render_fixture(name: str, chart_table: ChartTablePolicy = "Offer") -> str:
    return _render_doc((_CHART_TABLE_FIXTURES / f"{name}.json").read_text(encoding="utf-8"), chart_table)


def test_chart_table_fixtures_are_whole() -> None:
    names = _chart_table_documents()
    assert len(names) >= 8
    references = sorted(p.name[: -len(".reference.txt")] for p in _CHART_TABLE_FIXTURES.glob("*.reference.txt"))
    assert references == names


@pytest.mark.parametrize("name", _chart_table_documents())
def test_chart_table_html_is_the_reference_server_renderers(name: str) -> None:
    expected = (_CHART_TABLE_FIXTURES / f"{name}.reference.txt").read_text(encoding="utf-8")
    assert _render_fixture(name) == expected


_PRE_PHASE = sorted(p.name[: -len(".pre-phase.txt")] for p in _CHART_TABLE_FIXTURES.glob("*.pre-phase.txt"))


@pytest.mark.parametrize("name", _PRE_PHASE)
def test_chart_table_off_renders_the_pre_phase_bytes(name: str) -> None:
    # ``<name>.pre-phase.txt`` is THIS renderer's output for the document on the
    # tree before the phase (a lowered chart drawn inside two wrapping elements
    # where the reference draws one: a pre-existing difference the policy leaves).
    assert len(_PRE_PHASE) >= 7
    expected = (_CHART_TABLE_FIXTURES / f"{name}.pre-phase.txt").read_text(encoding="utf-8")
    assert _render_fixture(name, "Off") == expected


def test_chart_table_cells_are_the_exact_readout() -> None:
    stacked = _render_fixture("bar-stacked-currency")
    assert "<td>£3,400.25</td>" in stacked
    assert '<th scope="row">South &lt;&amp;&gt; &quot;quoted&quot; &apos;x&apos;</th>' in stacked
    assert '<tr><th scope="row">B</th><td>withheld</td></tr></tbody>' in _render_fixture("bar-withheld-sorted")
    assert '<th scope="row">2026-01-03</th><td></td>' in _render_fixture("line-temporal")
    limited = _render_fixture("line-limit")
    assert limited.count('<th scope="row">') == 1000
    assert '<p class="fuaran-chart-table-limit">Rows 1–1000 of 1003</p>' in limited
    assert "<script" not in limited


def test_chart_with_no_rows_offers_no_table() -> None:
    doc = (
        '{"id":"e","kind":{"$type":"Chart","kind":"Bar",'
        '"source":{"$type":"Static","value":[]},"xField":"q","yFields":["v"]}}'
    )
    assert "fuaran-chart-table" not in _render_doc(doc)


# The accessibility contract's ``chartTable`` rules, each checked over every
# document's disclosure; a rule the contract names that this suite has no check
# for fails, so the contract and this tier cannot drift apart.

Element = ElementTree.Element


def _disclosure(html: str) -> Element:
    start = html.index('<details class="fuaran-chart-table"')
    stop = html.index("</details>", start) + len("</details>")
    return ElementTree.fromstring(html[start:stop].replace("&apos;", "&#39;"))


def _table(d: Element) -> Element | None:
    return d.find("table")


def _header(d: Element) -> list[Element]:
    row = d.find("table/thead/tr")
    return [] if row is None else list(row)


def _body(d: Element) -> list[Element]:
    return d.findall("table/tbody/tr")


def _check_summary(_: str, d: Element) -> list[str]:
    return [] if len(d) and d[0].tag == "summary" and d[0].text else ["the first child is not a summary with text"]


def _check_referenced(html: str, d: Element) -> list[str]:
    ident = d.get("id") or ""
    if not ident:
        return ["the disclosure carries no id"]
    out = [] if html.count(f'id="{ident}"') == 1 else [f"the id {ident} is not unique"]
    if f'<svg class="fuaran-drawing" role="img" aria-details="{ident}"' not in html:
        out.append("the drawing does not name it")
    return out


def _check_one_table(_: str, d: Element) -> list[str]:
    return [] if len(d.findall("table")) == 1 else ["not exactly one table"]


def _check_caption(_: str, d: Element) -> list[str]:
    t = _table(d)
    ok = t is not None and len(t) and t[0].tag == "caption" and t[0].text
    return [] if ok else ["the table does not open with a caption with text"]


def _check_column_headers(_: str, d: Element) -> list[str]:
    cells = _header(d)
    ok = cells and all(c.tag == "th" and c.get("scope") == "col" and c.text for c in cells)
    return [] if ok else ["the header row is not all th scope=col with text"]


def _check_row_headers(_: str, d: Element) -> list[str]:
    def good(r: Element) -> bool:
        return len(r) > 0 and r[0].tag == "th" and r[0].get("scope") == "row" and all(c.tag == "td" for c in r[1:])

    return [] if all(good(r) for r in _body(d)) else ["a body row does not lead with th scope=row then td cells"]


def _check_rectangular(_: str, d: Element) -> list[str]:
    width = len(_header(d))
    return [] if all(len(r) == width for r in _body(d)) else ["a body row is not as wide as the header"]


def _check_no_empty_body(_: str, d: Element) -> list[str]:
    return [] if _body(d) else ["the body holds no row"]


_CHART_TABLE_CHECKS: dict[str, Callable[[str, Element], list[str]]] = {
    "disclosure-summary": _check_summary,
    "referenced-from-chart": _check_referenced,
    "one-table": _check_one_table,
    "caption": _check_caption,
    "column-headers": _check_column_headers,
    "row-headers": _check_row_headers,
    "rectangular": _check_rectangular,
    "no-empty-body": _check_no_empty_body,
}


@pytest.mark.skipif(not corpus_available(), reason="the corpus's a11y-contract.json is not available")
@pytest.mark.parametrize("name", _chart_table_documents())
def test_a11y_contract_chart_table_rules_hold(name: str) -> None:
    contract = json.loads((CORPUS_ROOT / "a11y-contract.json").read_text(encoding="utf-8"))["chartTable"]
    rules = [r["id"] for r in contract["rules"]]
    assert len(rules) >= 8
    assert set(rules) <= set(_CHART_TABLE_CHECKS)
    html = _render_fixture(name)
    disclosure = _disclosure(html)
    assert [f"{rule}: {f}" for rule in rules for f in _CHART_TABLE_CHECKS[rule](html, disclosure)] == []


# ─── What a chart's layout cost its reader (Phase 3124, WIRE_FORMAT §3.6.46) ─
#
# ``chart-lowering/diagnostics/``: each input is a chart in the shape of the family
# it comes from, and its golden the diagnostics' canonical JSON, or the refusal's.
# This host lowers every kind the family holds, so no case is listed as not lowered.

_DIAGNOSTICS_DIR = _CHART_LOWERING_DIR / "diagnostics"


def _diagnostics_cases() -> list[str]:
    if not corpus_available() or not _DIAGNOSTICS_DIR.is_dir():
        return []
    return sorted(p.name[: -len(".input.json")] for p in _DIAGNOSTICS_DIR.glob("*.input.json"))


def _diagnostics_input(name: str) -> tuple[ChartSpec, list[dict]]:
    return _spec_and_rows(json.loads((_DIAGNOSTICS_DIR / f"{name}.input.json").read_text(encoding="utf-8")))


def _finding_codes(name: str) -> list[str]:
    result = try_lower_with_diagnostics(*_diagnostics_input(name))
    return [] if isinstance(result, RefusedChart) else [f.code for f in result.diagnostics.findings]


@pytest.mark.skipif(not corpus_available(), reason="wire-format-fixtures corpus not found")
def test_the_diagnostics_subfamily_is_whole() -> None:
    names = _diagnostics_cases()
    goldens = sorted(p.name[: -len(".expected.json")] for p in _DIAGNOSTICS_DIR.glob("*.expected.json"))
    assert goldens == names
    assert len(names) >= 21


@pytest.mark.skipif(not corpus_available(), reason="wire-format-fixtures corpus not found")
@pytest.mark.parametrize("name", _diagnostics_cases())
def test_diagnostics_are_byte_identical_to_golden(name: str) -> None:
    result = try_lower_with_diagnostics(*_diagnostics_input(name))
    answer = result.refusal if isinstance(result, RefusedChart) else result.diagnostics
    assert answer.to_json() == (_DIAGNOSTICS_DIR / f"{name}.expected.json").read_text(encoding="utf-8")


@pytest.mark.skipif(not corpus_available(), reason="wire-format-fixtures corpus not found")
@pytest.mark.parametrize("name", _diagnostics_cases())
def test_a_diagnosed_chart_draws_what_lower_draws(name: str) -> None:
    spec, rows = _diagnostics_input(name)
    assert try_lower_with_diagnostics(spec, rows).drawing == lower(spec, rows)


@pytest.mark.skipif(not corpus_available(), reason="wire-format-fixtures corpus not found")
def test_a_clean_chart_has_no_finding_and_every_finding_is_raised_by_some_case() -> None:
    assert _finding_codes("clean") == []
    assert sorted({code for name in _diagnostics_cases() for code in _finding_codes(name)}) == [
        "annotation-labels-suppressed",
        "category-labels-truncated",
        "data-labels-suppressed",
        "legend-band-overflowed",
        "legend-entries-hidden",
        "legend-labels-truncated",
        "plot-area-starved",
        "scatter-overplotted",
        "tick-labels-truncated",
        "x-labels-vertical",
    ]


# ── Phase 3126 — the series stated one by one (`chart-lowering/series/`, WIRE_FORMAT §3.6.47, D90),
#    and Phase 3127 — the analytical forms (`chart-lowering/forms/`, §3.6.48, D91) ──
#
# Each case is a chart NODE and its rows, so the decoder and the bridge a page's chart
# goes through are certified with the lowering. Its three goldens are the drawing, what
# the layout cost, and the data table.

_NODE_FAMILIES = ("series", "forms", "marks")


def _node_cases() -> list[str]:
    """Every case of the three families, as ``<family>/<name>``."""
    if not corpus_available():
        return []
    return sorted(
        f"{family}/{p.name[: -len('.input.json')]}"
        for family in _NODE_FAMILIES
        for p in (_CHART_LOWERING_DIR / family).glob("*.input.json")
    )


_node_cases_available = pytest.mark.skipif(
    not _node_cases(), reason=f"chart-lowering/series, /forms and /marks fixtures not found at {_CHART_LOWERING_DIR}"
)


def _node_input(name: str) -> tuple[ChartSpec, list[dict]]:
    inp = json.loads((_CHART_LOWERING_DIR / f"{name}.input.json").read_text(encoding="utf-8"))
    decoded = decode_node(json.dumps(inp["node"]))
    assert decoded.value is not None, f"{name}: decode failed"
    bridged = Renderer(None, {})._chart_spec_and_rows(
        # A page draws a chart of no rows as its placeholder, so one stands in for them here.
        decoded.value.kind.fields,
        Arr([Obj(None, row) for row in inp["data"] or [{}]]),
    )
    assert bridged is not None, f"{name}: not bridged"
    return bridged if inp["data"] else (bridged[0], [])


def _node_golden(name: str, kind: str) -> str:
    return (_CHART_LOWERING_DIR / f"{name}.{kind}.json").read_text(encoding="utf-8")


@_node_cases_available
def test_node_subfamilies_are_whole() -> None:
    names = _node_cases()
    for kind in ("expected", "diagnostics", "table"):
        held = [
            f"{family}/{p.name[: -len(f'.{kind}.json')]}"
            for family in _NODE_FAMILIES
            for p in (_CHART_LOWERING_DIR / family).glob(f"*.{kind}.json")
        ]
        assert sorted(held) == names
    assert {"series/bar-line-right-axis", "series/bar-normalized", "series/fact-bar", "series/facets"} <= set(names)
    assert sum(name.startswith("forms/") for name in names) >= 99


@_node_cases_available
@pytest.mark.parametrize("name", _node_cases())
def test_node_cases_lower_byte_identical_to_golden(name: str) -> None:
    spec, rows = _node_input(name)
    node_id = f"chart-{name.split('/')[1]}"
    assert encode_node(lower_node(node_id, spec, rows)) == _node_golden(name, "expected")
    result = try_lower_with_diagnostics(spec, rows)
    answer = result.refusal if isinstance(result, RefusedChart) else result.diagnostics
    assert answer.to_json() == _node_golden(name, "diagnostics")
    assert result.drawing == lower(spec, rows)
    assert _table_json(table_model(spec, rows)) == _node_golden(name, "table")


# ── Phase 3129 — what a reader may drag (`chart-lowering/handles/`, WIRE_FORMAT §3.6.50, D94) ──
#
# Each golden holds the chart at rest and as state holds it. A static host lowers no state,
# so it certifies against the first.

_HANDLES_DIR = _CHART_LOWERING_DIR / "handles"


def _handle_cases() -> list[str]:
    return sorted(p.name[: -len(".input.json")] for p in _HANDLES_DIR.glob("*.input.json"))


@pytest.mark.skipif(not corpus_available(), reason="wire-format-fixtures corpus not found")
def test_the_handles_subfamily_is_whole() -> None:
    assert sorted(p.name[: -len(".expected.json")] for p in _HANDLES_DIR.glob("*.expected.json")) == _handle_cases()
    assert len(_handle_cases()) >= 11


@pytest.mark.skipif(not corpus_available(), reason="wire-format-fixtures corpus not found")
@pytest.mark.parametrize("name", _handle_cases())
def test_a_chart_with_handles_is_drawn_at_rest(name: str) -> None:
    spec, rows = _node_input(f"handles/{name}")
    rest = json.loads((_HANDLES_DIR / f"{name}.expected.json").read_text(encoding="utf-8"))["rest"]
    assert json.loads(encode_node(lower_node(f"chart-{name}", spec, rows))) == rest["drawing"]
    assert json.loads(_table_json(table_model(spec, rows))) == rest["table"]


def test_a_handle_the_chart_cannot_draw_draws_no_line_either() -> None:
    line = Obj("ReferenceLine", {"value": 5.0, "min": 0.0, "max": 9.0})
    good = Obj(None, {"label": "Target", "moves": line, "stateKey": "target"})
    rows = [{"q": "a", "v": 1}, {"q": "b", "v": 2}]
    spec = ChartSpec(kind="Bar", x_field="q", y_fields=("v",))
    plain = lower(spec, rows)
    assert lower(dataclasses.replace(spec, handles=[good]), rows) != plain
    refused = Obj(None, {**good.fields, "stateKey": "host.target"})
    assert lower(dataclasses.replace(spec, handles=[refused]), rows) == plain


_TARGET = t.ChartHandle("Target", t.MoveReferenceLine(25, min=0, max=60), "target")
_MONDAY = t.ChartHandle("Monday", t.MovePoint("orders", "Mon", min=0, max=60), "monday")
_JANUARY = t.ChartHandle("M", t.MoveEventMarker("2026-01-15", "2026-01-01", "2026-02-01"), "m")


def _handle_findings(*handles: t.ChartHandle, **change: Any) -> str:
    authored: dict[str, Any] = {"kind": "Line", "x_field": "day", "y_fields": ["orders"], "viewport_state_key": "win"}
    chart = fuaran.chart("c", source=t.Static([]), handles=handles, **{**authored, **change})
    return "\n".join(f.message for f in validate_node(chart.to_wire()) if f.code == "FUARAN217")


@pytest.mark.parametrize(
    "words,handles,change",
    [
        *(("nothing to move", [_TARGET], {"kind": kind}) for kind in ("Pie", "Donut", "Heatmap")),
        ("in every panel", [_TARGET], {"facet_field": "region"}),
        ("no series", [t.ChartHandle("P", t.MovePoint("away", "Mon", 0, 1), "p")], {}),
        (
            "histogram",
            [t.ChartHandle("P", t.MovePoint("people", "0", 0, 1), "p")],
            {"kind": "Histogram", "x_field": "from", "y_fields": ["people"], "bin_end_field": "to"},
        ),
        ("numeric x axis", [t.ChartHandle("X", t.MoveReferenceLineX(0.5, 0, 1), "x")], {}),
        ("dates or instants", [_JANUARY], {}),
        ("dates or instants", [_JANUARY], {"kind": "Bar", "orientation": "Horizontal", "x_scale": "Temporal"}),
        ("part of a stack", [_MONDAY], {"kind": "Bar", "stacked": True}),
        ("part of a stack", [_MONDAY], {"kind": "Area", "stacked": True}),
        ("in order", [t.ChartHandle("T", t.MoveReferenceLine(25, 60, 0), "t")], {}),
        ("in order", [t.ChartHandle("T", t.MoveReferenceLine(5, 5, 5), "t")], {}),
        ("rests outside", [t.ChartHandle("T", t.MoveReferenceLine(90, 0, 60), "t")], {}),
        ("logarithmic", [_TARGET], {"y_scale": t.Log10Scale()}),
        ("above zero", [replace(_TARGET, step=0)], {}),
        ("whole number of days", [replace(_JANUARY, step=0.5)], {"x_scale": "Temporal"}),
        ("empty stateKey", [replace(_TARGET, state_key=" ")], {}),
        ("'host.t'", [replace(_TARGET, state_key="host.t")], {}),
        ("stretch of its x axis", [replace(_TARGET, state_key="win")], {}),
        ("handles[0] does", [_TARGET, replace(_MONDAY, state_key="target")], {}),
        ("handles[0] moves", [_MONDAY, replace(_MONDAY, state_key="again")], {}),
        ("empty label", [replace(_TARGET, label=" ")], {}),
    ],
)
def test_fuaran217_names_what_a_handle_lacks(words: str, handles: list[t.ChartHandle], change: dict[str, Any]) -> None:
    assert words in _handle_findings(*handles, **change)


def test_fuaran217_passes_a_handle_a_reader_can_drag() -> None:
    assert _handle_findings(_TARGET, _MONDAY) == ""
    assert _handle_findings(_JANUARY, x_scale="Temporal") == ""
    # A line is never part of a stack, whatever the chart says.
    assert _handle_findings(_MONDAY, stacked=True) == ""


def test_an_empty_list_of_handles_is_an_absent_one() -> None:
    doc = {"id": "c", "kind": {"$type": "Chart", "kind": "Bar", "handles": [], "xField": "x", "yFields": []}}
    doc["kind"]["source"] = {"$type": "Static", "value": []}  # type: ignore[index]
    decoded = decode_node(json.dumps(doc))
    assert decoded.value is not None and "handles" not in encode_node(decoded.value)


def test_a_page_with_handles_draws_no_control_and_names_no_key() -> None:
    chart = fuaran.chart(
        "c",
        source=t.Static([{"day": "Mon", "orders": 12}, {"day": "Tue", "orders": 30}]),
        x_field="day",
        y_fields=["orders"],
        handles=[replace(_TARGET, state_key="secret.target"), _MONDAY],
    )
    html = render_html(chart.to_wire())
    assert "Target" in html
    for absent in ("secret.target", "monday", "slider", "tabindex", "fuaran-drawing-handle"):
        assert absent not in html


@_node_cases_available
def test_a_series_fact_column_wins_over_the_charts() -> None:
    rows = [{"q": "Q1", "a": 1, "b": 2, "own": "own-0", "other": "other-0"}]
    stated = [ChartSeries("a", fact_field="own"), ChartSeries("b")]
    drawn = encode_node(lower_node("c", ChartSpec("Bar", "q", (), series=stated, fact_field="other"), rows))
    assert drawn.count('"factId":"own-0"') == 1
    assert drawn.count('"factId":"other-0"') == 1


def test_a_stated_series_reaches_the_page_as_a_dash_and_a_fact_id() -> None:
    fact = "f\"<&'"
    chart = {
        "$type": "Chart",
        "kind": "Bar",
        "source": {
            "$type": "Static",
            "value": [{"q": "Q1", "a": 3, "b": 4, "id": fact}, {"q": "Q2", "a": 5, "b": 6, "id": "f2"}],
        },
        "xField": "q",
        "yFields": [],
        "series": [{"field": "a", "factField": "id"}, {"field": "b", "kind": "Line", "role": "Forecast"}],
    }
    html = _render_doc(json.dumps({"id": "c", "kind": chart}))
    assert 'data-fuaran-mark="a|Q1" data-fuaran-fact="f&quot;&lt;&amp;&' in html
    assert fact not in html
    assert html.count("data-fuaran-fact=") == 2
    assert 'stroke-width="2" stroke-dasharray="6 6"' in html
    decoded = decode_node(json.dumps({"id": "c", "kind": chart}))
    assert decoded.value is not None
    assert "Q2" in render_markdown(decoded.value)


def test_the_search_for_a_decade_ends_past_the_greatest_double() -> None:
    """Two finite values can stand further apart than a double can say, and a power of ten
    that has overflowed is never above infinity: the search must stop by itself."""
    assert _decade_of(float("inf")) == 400
    assert _decade_of(1e308) == 308
