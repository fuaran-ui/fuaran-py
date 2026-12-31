"""Render-time ``Chart`` → ``Drawing`` lowering (the Python host of the S4 parity leg).

``Chart`` stays a **semantic** wire kind; this module is the bounded layout engine
that turns a resolved chart spec + data rows into a canonical ``Drawing`` subtree
(scales, ticks, axes, gridlines, legend, series geometry) — so a chart renders as
first-party inline SVG on every host, headless included, and a new chart type is a
lowering rule + fixtures rather than bespoke per-host drawing.

Lowered arms: ``Bar`` (grouped + stacked), ``Line``, ``Area`` (overlaid +
stacked bands, Phase 637), ``Scatter`` (linear numeric x-scale, point marks,
Phase 636), ``Pie`` (polar, cubic-approximated wedges, Phase 638), ``Heatmap``
(Phase 2655), ``Donut`` and ``Histogram`` (Phase 3127), and ``BoxPlot``,
``RangeBar``, ``Treemap``, ``Sankey`` (Phase 3130) and ``Choropleth`` (Phase 3131,
:mod:`.marks`). Data-bearing shapes carry a derivation-based ``markId`` (Phase 642 — ``series|category``,
stable under row reorder) that renders as ``data-fuaran-mark``.

The layout math is deterministic (R2): a fixed pixel viewBox, a ``{1,2,5}·10ⁿ``
nice-tick rule, and round-half-up coordinate rounding to 2 dp, so the output
depends only on the spec + data (never on enumeration order or platform float
print). This is a **byte-for-byte port of the F# reference** ``Fuaran.UI.Charts.lower``;
the shared ``wire-format-fixtures/chart-lowering/*`` corpus certifies the parity.

Chrome + text ink is surface-relative (``currentColor`` + per-role opacity), never a
spec wire field; series (categorical data) colours stay hex. See
``docs/CHARTS-DRAWING-PRIMITIVE-DESIGN.md`` (S4, D8).
"""

from __future__ import annotations

import dataclasses
import datetime
import math
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from ..canonical import encode_value, format_finite_double
from ..model import Arr, Node, Obj, Value

# ── Layout constants (the fixed canonical drawing space) ─────────────────────

_W = 640.0
_H = 400.0
_MARGIN_TOP = 64.0  # title + legend band
_MARGIN_RIGHT = 28.0
# Phase 879 — both of these are now the FLOOR of an autosized margin, not the
# margin itself: the left one is derived from the widest FORMATTED y tick, the
# bottom one from the drop a tilted (or vertical) category label needs. The
# plot rectangle is therefore NOT a module constant — it depends on the text
# the chart is going to print, so it is computed per lowering.
_MARGIN_BOTTOM = 56.0  # x-axis category labels + x-axis title
_MARGIN_LEFT = 64.0  # right-aligned y-axis tick labels

# Ceilings on the autosized margins, as a share of the canvas.
_MARGIN_LEFT_MAX_SHARE = 0.3
_MARGIN_BOTTOM_MAX_SHARE = 0.35
# Breathing room between an autosized margin's content and the canvas edge —
# also absorbs the few percent by which a real font differs from the table.
_AXIS_LABEL_PADDING = 6.0

# A fixed, deterministic categorical palette (series index → colour).
#
# Palette v2 (default chart style v2) — 8 slots, fixed assignment order.
# Validated on BOTH surfaces (light #fcfcfb, dark #1a1a19) against the OKLab
# gate set: lightness band, chroma floor, adjacent-pair CVD ΔE (protan +
# deutan, Machado 2009 at severity 1.0), adjacent-pair normal-vision ΔE. Every
# slot sits in the INTERSECTION of the two lightness bands (OKLCH L
# 0.48-0.67), which is what lets one hex set serve both themes. The
# ASSIGNMENT ORDER is load-bearing — the gates are measured over ADJACENT
# pairs, so re-ordering the tuple can drop a passing set below the floor. Do
# not cycle or sort it. Mirrors the F# `ChartStyle.defaults.Palette`.
_PALETTE = (
    "#1a86ac",  # loch blue
    "#bf831c",  # ochre
    "#a51574",  # magenta
    "#21a766",  # green
    "#6454e5",  # violet
    "#af153d",  # crimson
    "#21a2b2",  # teal
    "#d3241b",  # vermilion
)


def _colour_for(i: int) -> str:
    return _PALETTE[i % len(_PALETTE)]


def ink_on(fill: str) -> str:
    """The ink words are written in on a mark of ``fill``, a ``#rrggbb`` literal (Phase 3130,
    D95): black or white, whichever stands out more. One of the two always clears WCAG's
    4.5:1. The luminance is a cubic within a hundredth of sRGB's own curve, so that every
    host reaches the same answer by adding and multiplying."""

    def linear(at: int) -> float:
        c = int(fill[at : at + 2], 16) / 255.0
        return c * (c * (c * 0.305306011 + 0.682171111) + 0.012522878)

    level = 0.2126 * linear(1) + 0.7152 * linear(3) + 0.0722 * linear(5) + 0.05
    # Black's own level is 0.05 and white's 1.05.
    return "#ffffff" if level * level < 1.05 * 0.05 else "#000000"


# ── Surface-relative ink (theme-aware chart lowering, S4 / D8) ───────────────
_INK = "currentColor"
_AXIS_OPACITY = 0.8
_GRID_OPACITY = 0.12
_LABEL_OPACITY = 0.66

# The chart's own font stack — carried in the wire so a lowered chart is
# self-contained + legible on every host without host CSS.
_CHART_FONT = "system-ui, -apple-system, 'Segoe UI', Roboto, sans-serif"

# Typography + label geometry (Phase 879 reads these).
_TICK_LABEL_BASELINE_DY = 4.0  # the middle of a line of tick labels → its baseline
_TICK_LABEL_GAP = 12.0  # y-axis spine → right edge of a tick label
_TICK_FONT_SIZE = 13.0  # tick / category / axis-title / legend text
_TEXT_LINE_HEIGHT_FACTOR = 1.2  # a line's height as a multiple of its font size
_CATEGORY_LABEL_OFFSET_Y = 20.0  # x-axis spine → category-label baseline
_AXIS_TITLE_BOTTOM_OFFSET = 12.0  # canvas bottom → x-axis title BASELINE
# The MAGNITUDE of the MIDDLE RUNG of the category-label angle ladder. The ladder
# is fit-driven and UNIFORM per axis: flat while every label fits its band, all at
# this angle when any does not, all vertical when this angle no longer packs
# either. (Phase 879 read the tilt as the resting state; Phase 903's correction
# makes it the middle rung.) A zero angle opts out of rotation entirely — flat at
# every label length, never escalated instead. The vertical rung takes one line
# height per label whatever its length, so it packs at any category count.
_LABEL_TILT_DEGREES = 30.0
_VERTICAL_TILT_DEGREES = 90.0
# Phase 878 — the subtitle + the rotated y-axis title.
# The subtitle sits deliberately BELOW the 18.0 title size: it is a qualifier on
# the title, and a qualifier set at the same size competes with what it
# qualifies. Its baseline sits directly under the title's, sharing its x + anchor
# so the pair reads as one block.
_SUBTITLE_FONT_SIZE = 13.0
_SUBTITLE_BASELINE_Y = 38.0
# x of the ROTATED y-axis title's baseline, measured from the canvas LEFT EDGE —
# not from the autosized margin, so the title does not slide about as tick widths
# change. A rotated-by `-_Y_AXIS_TITLE_DEGREES` label's ascenders extend LEFT of
# its baseline, which is why this sits near the outer edge of the reserved band
# rather than at it.
_Y_AXIS_TITLE_OFFSET_X = 18.0
# The MAGNITUDE of the y-axis title's rotation. Emitted as `rotation =
# -_Y_AXIS_TITLE_DEGREES`: `rotation` is clockwise (SVG's convention), so the
# negative angle reads BOTTOM-UP — the conventional treatment, and the same sign
# convention `_VERTICAL_TILT_DEGREES` already uses.
_Y_AXIS_TITLE_DEGREES = 90.0
# Legend geometry (Phase 880 — ONE legend, four placements).
#
# Both shapes live here because both are reachable from any arm: a horizontal
# BAND (the ``Top`` / ``Bottom`` arms — Phase 879's per-entry pitch) and a
# vertical COLUMN (``Right``, the default — one row per entry, the plot
# shrinking by the column's width). The pie arm draws through exactly these
# constants too since Phase 880; its own pie-legend literals are retired into
# them at their own values, so no pie geometry was restyled by the unification.
_LEGEND_LABEL_OFFSET_X = 15.0
# BAND arms only. Horizontal padding after an entry's label, before the next
# entry's swatch. The pitch is PER ENTRY since Phase 879 (swatch offset + the
# entry's own measured name width + this gap), never a fixed stride.
_LEGEND_ENTRY_GAP = 24.0
# BAND arms only. Top y of a legend swatch in the TOP band, measured from the
# canvas top; the ``Bottom`` band mirrors from the canvas bottom via
# ``_LEGEND_LABEL_BASELINE_DY``, so it needs no second constant.
_LEGEND_SWATCH_Y = 34.0
_LEGEND_SWATCH_SIZE = 10.0
_LEGEND_SWATCH_CORNER_RADIUS = 2.0
# BAND arms only. Baseline y of a legend label in the TOP band.
_LEGEND_LABEL_BASELINE_Y = 43.0
# COLUMN arms only. Vertical pitch between legend rows.
_LEGEND_ROW_PITCH_Y = 20.0
# BAND arms, Phase 3126. How many rows a legend that says a role or an axis may
# wrap to before it falls back to the column.
_LEGEND_BAND_MAX_ROWS = 3
# COLUMN arms (and the ``Bottom`` band). Baseline nudge from a legend row's TOP
# to its label's baseline — the relation that lets a row be placed by its top
# edge and still read as one line.
_LEGEND_LABEL_BASELINE_DY = 9.0
# COLUMN arms only. Gap between the plot's edge and the legend column's
# swatches. The column's own trailing clearance to the canvas edge is
# ``_MARGIN_RIGHT``, which is what it always was.
_LEGEND_COLUMN_GAP = 16.0
# Ceiling on the legend column's width, as a share of the canvas width. Same
# posture as the margin autosizes: a pathological series name is truncated with
# the deterministic ellipsis rather than allowed to eat the plot.
_LEGEND_COLUMN_MAX_SHARE = 0.3

LEGEND_POSITIONS = ("Top", "Right", "Bottom", "None", "EndsWithSeries")
"""Which edge the legend occupies — or ``None``, which suppresses it. A WIRE
vocabulary (``ChartSpec.legend_position``); the geometry that realises it is the
host's, above. ``EndsWithSeries`` (Phase 3127, D91) is no edge: each name stands beside
its line's last point."""

_LEGEND_POSITION_DEFAULT = "Right"
"""The host default an absent ``ChartSpec.legend_position`` resolves to (Phase
880). A VERTICAL COLUMN, and that is a structural choice rather than a taste:
a band's width is the SUM of its entries, so it runs off a 640 px canvas once
the names are long enough or numerous enough — silently, with no refusal and no
ellipsis. A column's width is the MAX of its entries, bounded by
``_LEGEND_COLUMN_MAX_SHARE`` and truncated at it, and its height is one
``_LEGEND_ROW_PITCH_Y`` per entry into 400 px of canvas. Neither term grows
without limit, so the eight-slot palette legends itself by construction."""

DATA_LABEL_MODES = ("Off", "Ends")
"""Whether a chart writes its values onto the picture, and where (Phase 881). A
WIRE vocabulary (``ChartSpec.data_labels``); the type size, the offsets and the
fit rule that realise it are the host's, below.

THE SET IS TWO, AND THAT IS THE POINT. There is deliberately no all-points
value: a number on every interior point is the clutter this vocabulary exists to
avoid, so no shape of the API can request one. ``"Ends"`` names the selective
placements that read — a bar's cap, a line's last point — and the set is closed
there."""

_DATA_LABEL_MODE_DEFAULT = "Off"
"""What an absent ``ChartSpec.data_labels`` resolves to — and the shipped
default. The one place this differs from ``legend_position``, deliberately: a
legend is chrome an author opts OUT of, where a data label is ink an author opts
IN to. So an absent field lowers to the pre-881 picture byte-for-byte."""

# Phase 881 — the data-label geometry. NONE of these feeds a margin: a data
# label never makes the plot smaller, it either fits the room the picture
# already has or it is suppressed. That is what keeps ``Off`` byte-identical to
# the pre-881 layout rather than merely visually similar.
#
# The font size is one point BELOW the tick size, and a constant of its own: a
# tick sits OUTSIDE the plot in a column, where a data label sits INSIDE it
# competing with the mark it describes.
_DATA_LABEL_FONT_SIZE = 12.0
# Clearance between a bar's cap and the nearest ink of its label, in BOTH
# directions — one constant used twice, so the two placements are mirrors.
_DATA_LABEL_OFFSET_Y = 5.0
# Clearance a label keeps from the plot edge, and half the clearance it keeps
# from its neighbour's. Feeds the fit gate only.
_DATA_LABEL_PADDING = 2.0
# Gap from a line/area endpoint to the left edge of its label.
_DATA_LABEL_END_OFFSET_X = 6.0
# Rise from a line/area endpoint to its label's baseline — the nudge that takes
# the text off the line it belongs to.
_DATA_LABEL_END_NUDGE_Y = 5.0

# ── Annotation ink + geometry (Phase 1490/1491/1492 — §4l) ───────────────────
#
# §4l's "never geometry, never style" prohibition has two halves with two owners,
# and this is the second: an annotation carries an ADDRESS and a LABEL, and every
# pixel and every drop of ink it draws with comes from here. That is what makes a
# data-addressed annotation survive a theme flip and a restyle where a placed
# overlay does not.
#
# The LABEL constants are named for the FAMILY, not for the reference line: all
# three members label under exactly the same rule (carried text source, fit-gated,
# suppressed on no-fit), so one set serves them all and a later member adds only
# its own INK. The four match their Phase-881 data-label counterparts by VALUE
# rather than by reference — an annotation label and a data label are the same
# size of thing in the same space.

# Stroke width of a reference line. Between the grid's and the series': an
# annotation is more than chrome and less than data.
_REFERENCE_STROKE_WIDTH = 1.5
# Per-role opacity for a reference line's ink. Well above ``_GRID_OPACITY`` — a
# threshold a reader is meant to see — and below ``_AXIS_OPACITY``, because it is
# not a boundary of the space.
_REFERENCE_OPACITY = 0.55
# Phase 1491 — the event marker's ink, matching the reference line's by VALUE
# rather than by reference: the two are the same weight of statement across the
# two axes, but a host that wanted to distinguish them must be able to without
# moving the horizontal one.
_EVENT_STROKE_WIDTH = 1.5
_EVENT_OPACITY = 0.55
# Phase 1492 — the range band's FILL opacity. The LOWEST in the module, below
# ``_GRID_OPACITY``, and that is the point rather than timidity: every other role
# inks a hairline or a glyph, this one inks an AREA. A band is a tint of the
# surface saying "this region", not a fill saying "this value".
_BAND_OPACITY = 0.08
# Font size of an annotation's label — one step below the tick size.
_ANNOTATION_LABEL_FONT_SIZE = 12.0
# Inset from the plot's LEFT edge to an annotation label's left edge. Left, not
# right: the right edge is where the series-endpoint labels live.
_ANNOTATION_LABEL_OFFSET_X = 6.0
# Rise from an annotation's line to its label's baseline.
_ANNOTATION_LABEL_NUDGE_Y = 5.0
# Clearance an annotation label must keep from the edge of its budget. Feeds the
# fit gate only; a label that cannot hold it is SUPPRESSED.
_ANNOTATION_LABEL_PADDING = 2.0

X_SCALES = ("Category", "Temporal", "Instant")
"""What a chart's x column MEANS (Phase 882) — discrete ``Category`` bands,
``Temporal`` dates on a continuous day-scale, or ``Instant`` timestamps to the
millisecond in UTC (Phase 3127, D91). A WIRE vocabulary
(``ChartSpec.x_scale``) that is DECLARED, never inferred, so the pre-emit
validator can ground it against the column type (FUARAN097) instead of the
lowering guessing from cell strings."""

_X_SCALE_DEFAULT = "Category"
"""What an absent ``ChartSpec.x_scale`` resolves to — and the shipped default, so
every pre-882 chart lowers byte-for-byte unchanged."""

# The analytical forms (Phase 3127, D91).
_DONUT_INNER_RATIO = 0.6  # a ``Donut``'s hole as a share of its radius, where none is stated
_CENTRE_VALUE_FONT_SIZE = 24.0  # the total in a ``Donut``'s hole; its label is at ``_TICK_FONT_SIZE``
_HISTOGRAM_BAR_GAP = 1.0  # enough to part two bars, too little to read as a gap in the scale
_SERIES_END_LEADER_OPACITY = 0.6  # the line joining a name to a point it was moved away from
_TITLE_BASELINE_Y = 22.0
_TITLE_FONT_SIZE = 18.0

_TARGET_TICK_COUNT = 5.0
"""The value axis's tick target (``_nice_domain``). The temporal ladder's ceiling
is this PLUS ONE (rule 3 below): a continuous step can be tuned to hit a target,
a calendar rung jumps by 2–3× and cannot, so rounding a rung down loses roughly
half the ticks."""


# ── Deterministic numeric helpers ────────────────────────────────────────────


def _r2(x: float) -> float:
    """Round-half-up to 2 dp — the single deterministic rule every host reproduces.

    The reference spells it ``floor (x * 100.0 + 0.5) / 100.0``, where ``floor``
    is TOTAL on floats: a non-finite passes through unchanged and the division
    carries it out. Python's :func:`math.floor` is not — it returns an ``int``
    and *raises* on ``nan`` (``ValueError``) and on ``±inf`` (``OverflowError``)
    — so the non-finite branch below is what makes this function the same
    function, not a defensive extra. It is reached by the ``Sparkline`` lowering,
    whose series may carry the §5/§7 non-finite sentinels and which propagates
    them through the geometry rather than filtering them (``sparkline-lowering/
    nonfinite-sentinel``). The scaled value is what is tested, not ``x``, because
    a finite ``x`` above ~1e306 overflows in the multiply and the reference
    yields ``inf`` there too.
    """
    scaled = x * 100.0 + 0.5
    if not math.isfinite(scaled):
        return scaled / 100.0
    return math.floor(scaled) / 100.0


# ── Deterministic text metrics (Phase 879) ───────────────────────────────────
#
# A byte-for-byte MIRROR of the F# reference table
# (``Fuaran.UI.Charts.TextMetrics``) — mirrored, never re-derived, because the
# margins, the legend pitch and the label rotations it decides are all pinned
# by the shared ``chart-lowering/*`` corpus.
#
# THE APPROXIMATION IS THE SPEC. No host measures text: this one has no font
# engine at all, and a browser's measurement depends on which member of the
# font stack actually resolved — either would make the lowering's output a
# function of the host, destroying the byte-identical cross-host property the
# corpus rests on. So the widths come from a FIXED table of per-character
# advance widths as a fraction of the font size (em), approximating a typical
# sans-serif. A real font differs by a few percent; ``_AXIS_LABEL_PADDING``
# absorbs it.
#
#   1. Five width classes; an unlisted character (including every non-ASCII
#      one) takes the DEFAULT, which is what makes the table total.
#   2. Width = font_size × Σ advance_em(ch), summed LEFT TO RIGHT (float
#      addition is not associative — the order is part of the spec), rounded
#      once at the end.
#   3. Line height = font_size × _TEXT_LINE_HEIGHT_FACTOR.
#   4. Truncation keeps the longest prefix that still fits with the ellipsis;
#      when nothing fits the result is a bare "…", never the empty string.

_THIN_EM = 0.28
_NARROW_EM = 0.33
_DEFAULT_EM = 0.55
_WIDE_EM = 0.7
_EXTRA_WIDE_EM = 0.9
_ELLIPSIS = "…"

_THIN_CHARS = " !',.:;Iijl|"
_NARROW_CHARS = '"()*-/\\[]{}frt'
_EXTRA_WIDE_CHARS = "%@MWm"


def _advance_em(ch: str) -> float:
    """One character's advance width as a fraction of the font size.

    Total: an unlisted character takes ``_DEFAULT_EM``, so no host enumerates
    Unicode."""
    if ch in _THIN_CHARS:
        return _THIN_EM
    if ch in _NARROW_CHARS:
        return _NARROW_EM
    if ch in _EXTRA_WIDE_CHARS:
        return _EXTRA_WIDE_EM
    if ch in ("J", "L"):
        return _DEFAULT_EM
    if "A" <= ch <= "Z":
        return _WIDE_EM
    if ch == "w":
        return _WIDE_EM
    return _DEFAULT_EM


def _advance_em_of(text: str) -> float:
    """A string's advance width in em — summed LEFT TO RIGHT (rule 2)."""
    acc = 0.0
    for ch in text:
        acc += _advance_em(ch)
    return acc


def _text_width(font_size: float, text: str) -> float:
    """The estimated rendered width of ``text`` at ``font_size``, rounded once."""
    return _r2(font_size * _advance_em_of(text))


def _text_line_height(font_size: float, line_height_factor: float) -> float:
    """The estimated line height at ``font_size`` (rule 3)."""
    return _r2(font_size * line_height_factor)


def text_fits_box(font_size: float, line_height_factor: float, max_width: float, max_height: float, text: str) -> bool:
    """Does ``text`` fit a box ``max_width`` × ``max_height`` at ``font_size``?

    The single predicate a data-label gate answers inside/outside/suppress
    with, so a label can never disagree with the margin that made room for
    it."""
    return _text_width(font_size, text) <= max_width and _text_line_height(font_size, line_height_factor) <= max_height


def _truncate_to_width(font_size: float, max_width: float, text: str) -> str:
    """Deterministic ellipsis truncation to ``max_width`` (rule 4).

    A string that already fits comes back unchanged, so a host that never hits
    a bound never sees a "…"."""
    if _text_width(font_size, text) <= max_width:
        return text
    budget = max_width - _text_width(font_size, _ELLIPSIS)
    if budget < 0.0:
        return _ELLIPSIS
    acc = 0.0
    take = 0
    for i, ch in enumerate(text):
        nxt = acc + _advance_em(ch)
        if _r2(font_size * nxt) > budget:
            break
        acc = nxt
        take = i + 1
    return text[:take] + _ELLIPSIS


# ── Powers of ten and logarithms by ``+ - * /`` alone (Phase 3127, D91) ──────
#
# A host's own ``log10`` and ``pow`` are not required to agree with another's in the
# last bit, and a tick that lands on a decade in one host and just short of it in the
# next is a different picture. These agree because IEEE arithmetic does.


def _pow10(k: int) -> float:
    """``10^k``, exact for ``|k| <= 22`` going up and correctly rounded going down."""
    p = 1.0
    for _ in range(abs(k)):
        p *= 10.0
    return 1.0 / p if k < 0 else p


def _decade_of(x: float) -> int:
    """The greatest whole ``k`` with ``10^k <= x``, for a finite ``x`` above zero."""
    k, p = 0, 1.0
    if x >= 1.0:
        while p * 10.0 <= x and k < 400:
            p *= 10.0
            k += 1
    else:
        while 1.0 / p > x and k > -400:
            p *= 10.0
            k -= 1
    return k


_LN_2 = 0.6931471805599453
_LN_10 = 2.302585092994046


def _log10(x: float) -> float:
    """``log10 x`` for a finite ``x`` above zero: the decade, and the logarithm of what is
    left of it by the area-tangent series, whose eighteenth term is below a double's last
    bit once the mantissa is under two."""
    if not x > 0.0:
        return -400.0
    decade = _decade_of(x)
    m = x / _pow10(decade)
    halvings = 0
    while m >= 2.0:
        m /= 2.0
        halvings += 1
    t = (m - 1.0) / (m + 1.0)
    t2 = t * t
    acc = 0.0
    for k in range(18, -1, -1):
        acc = acc * t2 + 1.0 / float(2 * k + 1)
    return float(decade) + (float(halvings) * _LN_2 + 2.0 * t * acc) / _LN_10


def _nice_num(x: float, round_it: bool) -> float:
    """A "nice" ``{1,2,5}·10ⁿ`` number for the magnitude of ``x`` (axis ticks)."""
    if x <= 0.0:
        return 0.0
    magnitude = _pow10(_decade_of(x))
    f = x / magnitude
    if round_it:
        if f < 1.5:
            nf = 1.0
        elif f < 3.0:
            nf = 2.0
        elif f < 7.0:
            nf = 5.0
        else:
            nf = 10.0
    elif f <= 1.0:
        nf = 1.0
    elif f <= 2.0:
        nf = 2.0
    elif f <= 5.0:
        nf = 5.0
    else:
        nf = 10.0
    return nf * magnitude


def _wrap_to_width(font_size: float, max_width: float, text: str) -> list[str]:
    """``text`` in lines no wider than ``max_width``, broken at its spaces; a word wider
    than a line is cut to it."""
    lines: list[str] = []
    for word in text.split(" "):
        if word == "":
            continue
        if lines and _text_width(font_size, f"{lines[-1]} {word}") <= max_width:
            lines[-1] = f"{lines[-1]} {word}"
        else:
            lines.append(word)
    return [_truncate_to_width(font_size, max_width, line) for line in lines]


def _nice_domain(lo: float, hi: float) -> tuple[float, float, float, list[float]]:
    """A nice value domain + its TICK STEP + its tick values for ``[lo, hi]``.

    The step is returned because the axis's decimal precision derives from it
    (Phase 876) — precision follows the axis, not the data.
    """
    if hi == lo:
        hi = lo + 1.0
    target_ticks = _TARGET_TICK_COUNT
    rng = _nice_num(hi - lo, False)
    step = _nice_num(rng / (target_ticks - 1.0), True)
    nice_lo = math.floor(lo / step) * step
    nice_hi = math.ceil(hi / step) * step
    # A tick is a whole number of steps, unrounded (Phase 3127, D91): a step under a
    # hundredth is finer than two decimals.
    first = int(round(nice_lo / step))
    count = int(round((nice_hi - nice_lo) / step))
    ticks = [float(first + i) * step for i in range(count + 1)]
    return nice_lo, nice_hi, step, ticks


def _format_num(n: float) -> str:
    """Canonical number form for a label/measure — whole values drop the decimal.

    Mirrors the F# ``DrawingSvg.formatNum`` (and the canonical wire float form): a
    whole value renders as a plain integer, else the shortest round-trip layout.
    """
    if math.isnan(n) or math.isinf(n):
        return "0"
    if n == math.floor(n) and abs(n) < 1e15:
        return str(int(n))
    return format_finite_double(n)


# ── The canonical invariant number formatter (Phase 876) ─────────────────────
#
# A byte-for-byte port of the F# reference spec. The chart lowering does NOT
# inherit the locale-aware rendering other surfaces give ``Format``: a chart's
# ticks are part of a drawing whose bytes must be identical on every host, so
# the rendering here is locale-INVARIANT by definition — period decimal
# separator, comma thousands separator, no locale data anywhere.
#
#   1. Decimals come from the TICK STEP, never the data (``_dps_of_step``).
#   2. The base render is round-half-up on the magnitude at that precision,
#      grouped in threes, zero-padded to exactly d places, a leading ``-`` only
#      when the rounded magnitude is non-zero.
#   3. The ``Format`` arms layer meaning over that base; ``Date`` /
#      ``RelativeTime`` / ``Duration`` are not value-axis formats and fall
#      through to the base render.
#   4. Display-unit scaling divides BOTH the value and the step by 10**n.
#   5. THE INTEGER PART IS RENDERED IN POSITIONAL NOTATION AT EVERY MAGNITUDE,
#      by an expansion this module owns — never by inheriting a host's default
#      float→string switch. Grouping walks decimal digits, so handing it an
#      exponent form corrupts it silently (``_group_thousands("1E+17")`` is
#      ``"1E,+17"``), and the hosts do not agree on WHEN that form appears: the
#      .NET ``"R"`` layout that ``format_finite_double`` mirrors (and that the
#      wire format pins) goes scientific once the leading-digit exponent passes
#      16, i.e. at 1e17, while JavaScript's ``Number.prototype.toString`` stays
#      positional until 1e21. So above 1e17 four hosts drew a grouped exponent
#      and one drew correct digits: the same chart, different bytes.
#      ``_expand_to_fixed`` re-lays any ``d[.ddd]E±NN`` mantissa/exponent pair
#      (JavaScript's lower-case ``e+NN`` included) as its digits zero-padded to
#      ``exp + 1`` places, and leaves an already-positional form untouched — so
#      every host groups the same digit string and nothing below 1e17 moves.
#      NOTE the threshold is 1e17, not the 1e15 in ``_format_num`` — that
#      constant bounds the exact integer fast path, not the notation switch.
#      The expansion is over the SHORTEST-ROUND-TRIP digits, the canonical
#      decimal identity of the float, not its exact binary value: 1e21 reads
#      ``1,000,000,000,000,000,000,000``, never
#      ``999,999,999,999,999,916,000``. Only the INTEGER part needs this — the
#      fraction is bounded by ``10**d <= 10**6`` by rule 1's cap.


def _dps_of_step(step: float) -> int:
    """Decimal places implied by a tick step: the smallest ``d <= 6`` for which
    ``step * 10**d`` is (within relative float tolerance) an integer."""
    s = abs(step)
    if not (s > 0.0) or math.isnan(s) or math.isinf(s):
        return 0
    scaled = s
    for d in range(6):
        if abs(scaled - math.floor(scaled + 0.5)) <= 1e-9 * max(1.0, scaled):
            return d
        scaled *= 10.0
    return 6


def _group_thousands(digits: str) -> str:
    """Group an integral digit string in threes from the right with ``,``."""
    n = len(digits)
    if n <= 3:
        return digits
    head = n % 3
    parts: list[str] = []
    if head > 0:
        parts.append(digits[:head])
    for i in range(head, n - 2, 3):
        parts.append(digits[i : i + 3])
    return ",".join(parts)


def _expand_to_fixed(s: str) -> str:
    """Expand a canonical round-trip number form into POSITIONAL notation (rule 5).

    ``s`` is whatever the host's shortest-round-trip formatter produced for a
    non-negative INTEGER-valued float: positional at small magnitudes, and
    ``d[.ddd]E±NN`` — or JavaScript's lower-case ``e+NN`` — above whichever
    magnitude that host switches at. Total by construction: a form carrying no
    exponent is returned unchanged, as is the negative-exponent form an integer
    part cannot produce.
    """
    e_idx = s.find("E")
    if e_idx < 0:
        e_idx = s.find("e")
    if e_idx < 0:
        return s
    mant = s[:e_idx]
    try:
        exp = int(s[e_idx + 1 :])
    except ValueError:
        return s
    if exp < 0:
        return s
    dot = mant.find(".")
    digits = mant if dot < 0 else mant[:dot] + mant[dot + 1 :]
    # An integer-valued float's shortest round-trip always has at least as many
    # places as digits; the guard keeps the function total rather than
    # describing a reachable case.
    if len(digits) >= exp + 1:
        return digits
    return digits + "0" * (exp + 1 - len(digits))


def _render_fixed(dps: int, v: float) -> str:
    """Render ``v`` with EXACTLY ``dps`` decimals — round-half-up on the
    magnitude, comma thousands separators, period decimal point, invariant."""
    if math.isnan(v) or math.isinf(v):
        return "0"
    d = 0 if dps < 0 else (6 if dps > 6 else dps)
    scale = 10.0**d
    units = math.floor(abs(v) * scale + 0.5)
    int_part = math.floor(units / scale)
    frac_part = units - int_part * scale
    # Rule 5 — expand before grouping. ``_format_num`` alone would hand the
    # grouper an exponent form above the host's own switch magnitude.
    int_str = _group_thousands(_expand_to_fixed(_format_num(float(int_part))))
    body = int_str
    if d > 0:
        raw = _format_num(float(frac_part))
        body = int_str + "." + "0" * max(0, d - len(raw)) + raw
    return "-" + body if v < 0.0 and units > 0 else body


# ISO-4217 code -> symbol, the invariant table. An unlisted code renders as the
# code itself — deterministic, and never a wrong symbol.
_CURRENCY_SYMBOLS: dict[str, str] = {
    "EUR": "€",
    "USD": "$",
    "GBP": "£",
    "JPY": "¥",
    "CNY": "¥",
    "CHF": "CHF",
    "AUD": "$",
    "CAD": "$",
    "NZD": "$",
    "HKD": "$",
    "SGD": "$",
    "INR": "₹",
    "KRW": "₩",
    "BRL": "R$",
    "RUB": "₽",
    "ZAR": "R",
    "SEK": "kr",
    "NOK": "kr",
    "DKK": "kr",
    "PLN": "zł",
    "CZK": "Kč",
    "HUF": "Ft",
    "TRY": "₺",
    "MXN": "$",
    "THB": "฿",
    "ILS": "₪",
}


def _currency_symbol(iso: str) -> str:
    return _CURRENCY_SYMBOLS.get(iso, iso)


def _format_unit_symbol(fmt: Mapping[str, object] | None) -> str:
    """The unit symbol a ``Format`` contributes to an axis-unit label."""
    if fmt is not None and fmt.get("$type") == "Currency":
        return _currency_symbol(str(fmt.get("isoCode", "")))
    return ""


def _format_value_scale(fmt: Mapping[str, object] | None) -> float:
    """The x100 a ``Format.Percent`` applies to BOTH the value and the step."""
    return 100.0 if fmt is not None and fmt.get("$type") == "Percent" else 1.0


def _format_value(
    fmt: Mapping[str, object] | None,
    divisor: float,
    drop_symbol: bool,
    step: float,
    v: float,
) -> str:
    """Render one value-axis number. ``divisor`` is the display unit (1.0 when
    no scaling applies); ``drop_symbol`` suppresses a currency symbol on the
    ticks because the axis-unit label already states it once."""
    pct = _format_value_scale(fmt)
    dv = v * pct / divisor
    ds = step * pct / divisor
    kind = None if fmt is None else fmt.get("$type")
    pinned = fmt.get("decimals") if fmt is not None and kind in ("Number", "Percent") else None
    dps = int(pinned) if isinstance(pinned, (int, float)) else _dps_of_step(ds)
    body = _render_fixed(dps, dv)
    if kind == "Percent":
        return body + "%"
    if kind == "Currency" and not drop_symbol:
        sym = _currency_symbol(str(fmt.get("isoCode", "")))  # type: ignore[union-attr]
        return "-" + sym + body[1:] if body.startswith("-") else sym + body
    return body


def _exact_value_text(fmt: Mapping[str, object] | None, v: float) -> str:
    """A value's exact readout: unscaled, at its own precision, as a tip and a table give it."""
    return _format_value(fmt, 1.0, False, v, v)


def _decade_tick_text(fmt: Mapping[str, object] | None, lettered: bool, v: float) -> str:
    """A number on a logarithmic axis (Phase 3127, D91), where one step's precision fits no
    two ticks: three significant figures and no trailing zeros, with the decimals the
    chart's format declares as the fewest. ``lettered`` gives each value of a thousand or
    more its own letter, for an axis tall enough to need them. A value under a millionth
    is written with its exponent."""
    pct = _format_value_scale(fmt)
    scaled = abs(v * pct)
    if scaled == 0.0:
        return _format_value(fmt, 1.0, False, 1.0, v)
    decade = _decade_of(scaled)
    kind = None if fmt is None else fmt.get("$type")
    percent = kind == "Percent"
    if decade < -6:
        sign = "-" if v < 0.0 else ""
        mantissa = _format_num(_r2(scaled / _pow10(decade)))
        return f"{sign}{_format_unit_symbol(fmt)}{mantissa}e{decade}{'%' if percent else ''}"
    exponent = min(15, decade // 3 * 3) if not percent and lettered and decade >= 3 else 0
    divisor = _pow10(exponent)
    places = max(0, 2 - (decade - exponent))
    unit = _pow10(places)
    rounded = math.floor(scaled / divisor * unit + 0.5) / unit
    declared = fmt.get("decimals") if fmt is not None and kind in ("Number", "Percent") else None
    if fmt is not None and isinstance(declared, (int, float)):
        fmt = {**fmt, "decimals": max(int(declared), min(places, _dps_of_step(rounded)))}
    return _format_value(fmt, divisor, False, rounded * divisor / pct, v) + _UNIT_COMPACT.get(exponent, "")


# ── Display units (Phase 876) ────────────────────────────────────────────────
#
# The operator's prefix table: thresholds sit at 1 + 3k and the selected
# threshold ``t`` for a magnitude of exponent ``e`` satisfies
# ``e - 1 <= t < e + 2``, giving the unit exponent ``n = t - 1``. Each unit
# covers three exponents — Thousands for e in {3,4,5}, Millions for {6,7,8} —
# which is why a 12-million axis and a 900-million axis both read in millions.

AXIS_UNIT_MODES = ("Words", "WordsWithSymbol", "SIAbbreviation", "CompactPerTick", "Off")
"""How a value axis states its display unit once scaling applies."""

DISPLAY_UNIT_MIN_EXPONENT = 6
"""The smallest unit exponent that triggers scaling at the shipped default — the
operator's ``unit > 3`` gate, so scaling begins at MILLIONS and a
thousands-range axis still reads ``12,500`` in full."""

_UNIT_WORDS = {3: "Thousands", 6: "Millions", 9: "Billions", 12: "Trillions", 15: "Quadrillions"}
_UNIT_SI = {3: "k", 6: "M", 9: "G", 12: "T", 15: "P"}
_UNIT_COMPACT = {3: "K", 6: "M", 9: "B", 12: "T", 15: "Q"}


def _unit_exponent_of(max_abs: float) -> int:
    if not (max_abs > 0.0) or math.isnan(max_abs) or math.isinf(max_abs):
        return 0
    e = int(math.floor(math.log10(max_abs) + 0.5))
    n = 3 * int(math.ceil((e - 2) / 3.0))
    return -15 if n < -15 else (15 if n > 15 else n)


def _resolve_display_unit(
    mode: str,
    min_exponent: int,
    fmt: Mapping[str, object] | None,
    max_abs: float,
) -> tuple[float, str, bool, str]:
    """(divisor, tick suffix, drop-symbol, axis unit label) for a value axis
    whose PRINTED magnitudes peak at ``max_abs`` (already through any x100)."""
    n = _unit_exponent_of(max_abs)
    threshold = 3 if mode == "CompactPerTick" else min_exponent
    words = _UNIT_WORDS.get(n, "")
    if mode == "Off" or n < 3 or n < threshold or words == "":
        return 1.0, "", False, ""
    symbol = _format_unit_symbol(fmt)
    divisor = 10.0**n
    if mode == "WordsWithSymbol":
        return divisor, "", symbol != "", (words if symbol == "" else words + " of " + symbol)
    if mode == "SIAbbreviation":
        return divisor, "", symbol != "", _UNIT_SI.get(n, "") + symbol
    if mode == "CompactPerTick":
        return divisor, _UNIT_COMPACT.get(n, ""), False, ""
    return divisor, "", False, words


# ─── The temporal x-axis (Phase 882) ─────────────────────────────────────────
#
# NORMATIVE CROSS-HOST SPEC (R2), the same standing as the text metrics and the
# number formatter above: every conformant host reproduces this section exactly,
# and ``docs/CHARTS-DRAWING-PRIMITIVE-DESIGN.md`` §4h carries it as the
# language-neutral statement. The ``chart-lowering/*`` goldens pin it.
#
# FIVE RULES, and each one exists to remove a way two hosts could disagree.
#
#   1. THE UNIT IS THE DAY, and a date is an INTEGER: days since 1970-01-01 in
#      the PROLEPTIC GREGORIAN calendar. Nothing here reads a host date type, a
#      locale, a time zone, or a clock — the conversions are the fixed integer
#      algorithms below (Howard Hinnant's ``days_from_civil`` /
#      ``civil_from_days``, public domain), which are exact for every date they
#      admit and need no leap-year table. A timestamp cell's TIME-OF-DAY IS
#      DISCARDED: the value is its UTC date. That is the whole of the axis's
#      time-zone policy, and it is stated rather than inherited, because
#      inheriting it from a host would make the picture depend on where it was
#      drawn.
#
#      Integer division must TRUNCATE TOWARD ZERO (F#, Rust, Go and C all do;
#      JavaScript needs ``Math.trunc(a / b)``). PYTHON'S ``//`` FLOORS, which is
#      a DIFFERENT answer for the two negative-bias branches (``y - 399`` and
#      ``z - 146096``) — so every division in the two algorithms goes through
#      ``_trunc_div``. The algorithms bias their operands into the non-negative
#      range precisely so that truncation is the only convention they need.
#
#   2. THE DOMAIN IS THE DATA'S OWN EXTENT, UNEXPANDED — ``[min, max]``, so the
#      first and last points sit on the plot's edges. It is NOT snapped outward
#      to a tick boundary (the value axis's ``_nice_domain`` posture), because a
#      calendar boundary is a coarse thing to round to: nicing a 30-day domain
#      to whole months would add a month of empty plot at each end to make room
#      for ticks nobody asked for. The ticks come to the domain instead. A
#      degenerate domain (every row the same date, or no rows) becomes
#      ``[lo, lo+1]``, the same guard ``_nice_domain`` applies for the same
#      reason.
#
#   3. THE TICKS ARE CALENDAR-ALIGNED INSTANTS INSIDE THE DOMAIN, at a step
#      drawn from a FIXED LADDER — the ``{1,2,5}·10ⁿ`` rule's analogue for units
#      that are not decimal:
#
#        1, 2, 5, 10 DAYS · 1, 2, 3, 6 MONTHS · {1,2,5}·10ⁿ YEARS (n ≤ 6)
#
#      The chosen rung is the FIRST whose in-domain tick count fits the
#      ceiling; the coarsest rung is the fallback nothing else fits. Day rungs
#      step from the DOMAIN'S OWN START (a "nice" 2-day or 5-day boundary does
#      not exist — days are uniform, so the honest anchor is the first datum);
#      month rungs land on month starts where ``(month-1) % k == 0``, which
#      makes ``k = 3`` the calendar quarters and ``k = 6`` January and July;
#      year rungs land on the January 1 of years where ``year % k == 0``.
#
#      The ceiling is ``_TARGET_TICK_COUNT + 1`` (6 at the shipped default)
#      rather than the target itself — see that constant. Counts are computed
#      WITHOUT generating the ticks, so the ladder can be walked from its
#      densest rung on a millennium-wide domain without unbounded work.
#
#   4. THE FORMAT FOLLOWS THE STEP'S NOMINAL LENGTH, at the operator's
#      thresholds: ``> 365`` days ⇒ ``yyyy``, ``> 27`` ⇒ ``mmm yy``, else
#      ``dd mmm yy``. Nominal, not measured: a month is
#      ``365.2425 / 12 = 30.436875`` days and a year ``365.2425``, so the rung
#      decides the format and the DATA cannot. Measuring the actual tick gaps
#      instead would put the year rung's average at exactly 365.0 across a run
#      of non-leap years (1900–1903, say) and flip a decade chart from ``yyyy``
#      to ``mmm yy`` on a property of the calendar nobody was asking about. The
#      thresholds are calibrated for this: the 1-month rung clears 27 and the
#      6-month rung does not clear 365, so each threshold separates two
#      ADJACENT rungs.
#
#   5. THE MONTH NAMES ARE PART OF THE SPEC. English three-letter
#      abbreviations, invariant, never a locale lookup — an i18n date axis is a
#      different feature with its own vocabulary, and a chart whose golden bytes
#      changed with the host's culture would not be certifiable at all.

_MONTH_NAMES = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
"""The English three-letter month abbreviations, in calendar order. INVARIANT —
part of the wire-visible spec (rule 5), never a locale lookup."""

TEMPORAL_UNITS = ("Days", "Months", "Years")
"""The calendar unit a tick step counts in."""


def _trunc_div(a: int, b: int) -> int:
    """Integer division TRUNCATING TOWARD ZERO — the convention rule 1 requires.

    Python's ``//`` floors, so ``-399 // 400`` is ``-1`` where the calendar
    algorithms need ``0``. Every division inside them goes through here, which is
    what makes this host's day numbers identical to the other four.
    """
    q = abs(a) // abs(b)
    return -q if (a < 0) != (b < 0) else q


def _trunc_mod(a: int, b: int) -> int:
    """The remainder that pairs with :func:`_trunc_div` — i.e. the sign of ``a``.

    Python's ``%`` takes the sign of the DIVISOR (``-1 % 12 == 11``) where the
    reference hosts' ``%`` takes the sign of the dividend (``-1``). Only the two
    call sites where the operand can be negative (a pre-epoch month index, a
    two-digit year) use this; a divisibility test (``x % k == 0``) is unaffected
    by the convention and is left as the plain operator.
    """
    return a - _trunc_div(a, b) * b


@dataclass(frozen=True)
class _TemporalStep:
    """One rung of the ladder: ``count`` of ``unit`` (rule 3)."""

    unit: str
    count: int


def _is_leap_year(y: int) -> bool:
    """Gregorian leap year (proleptic — the rule applies to every year the parser
    admits, with no historical exception)."""
    return (y % 4 == 0 and y % 100 != 0) or y % 400 == 0


def _days_in_month(y: int, m: int) -> int:
    """Days in a month — the one place the calendar's irregularity is written
    down, used by the PARSER only (the conversions below need no table)."""
    if m == 2:
        return 29 if _is_leap_year(y) else 28
    if m in (4, 6, 9, 11):
        return 30
    return 31


def _days_from_civil(year: int, month: int, day: int) -> int:
    """``(y, m, d)`` → days since 1970-01-01. Hinnant's ``days_from_civil``: exact
    for every proleptic-Gregorian date, no leap table, integer-only. Division
    truncates toward zero — the operands are biased so that is the only
    convention needed (rule 1)."""
    y = year - 1 if month <= 2 else year
    era = _trunc_div(y if y >= 0 else y - 399, 400)
    yoe = y - era * 400  # [0, 399]
    mp = month - 3 if month > 2 else month + 9  # March-based month
    doy = _trunc_div(153 * mp + 2, 5) + day - 1  # [0, 365]
    doe = yoe * 365 + _trunc_div(yoe, 4) - _trunc_div(yoe, 100) + doy  # [0, 146096]
    return era * 146097 + doe - 719468


def _civil_from_days(days: int) -> tuple[int, int, int]:
    """Days since 1970-01-01 → ``(y, m, d)``. Hinnant's ``civil_from_days``, the
    exact inverse of :func:`_days_from_civil`."""
    z = days + 719468
    era = _trunc_div(z if z >= 0 else z - 146096, 146097)
    doe = z - era * 146097  # [0, 146096]
    yoe = _trunc_div(doe - _trunc_div(doe, 1460) + _trunc_div(doe, 36524) - _trunc_div(doe, 146096), 365)  # [0, 399]
    y = yoe + era * 400
    doy = doe - (365 * yoe + _trunc_div(yoe, 4) - _trunc_div(yoe, 100))  # [0, 365]
    mp = _trunc_div(5 * doy + 2, 153)  # [0, 11], March-based
    d = doy - _trunc_div(153 * mp + 2, 5) + 1  # [1, 31]
    m = mp + 3 if mp < 10 else mp - 9  # [1, 12]
    return (y + 1 if m <= 2 else y), m, d


def _try_parse_day(text: str) -> int | None:
    """Parse a canonical ISO-8601 date to days since epoch — ``YYYY-MM-DD``,
    optionally followed by ``T…``, whose time-of-day is DISCARDED (rule 1).

    STRICT by shape and by calendar: four digits, two, two, both hyphens, a month
    in 1–12 and a day the month actually has. ``None`` for everything else,
    including a locale spelling ("15/01/2026") and a bare year — admitting either
    would be the string-sniffing this axis exists to avoid.
    """

    def digits(start: int, length: int) -> int | None:
        if start + length > len(text):
            return None
        acc = 0
        for k in range(start, start + length):
            c = text[k]
            if not ("0" <= c <= "9"):
                return None
            acc = acc * 10 + (ord(c) - ord("0"))
        return acc

    if len(text) < 10:
        return None
    if text[4] != "-" or text[7] != "-":
        return None
    if len(text) > 10 and text[10] != "T":
        return None
    y = digits(0, 4)
    m = digits(5, 2)
    d = digits(8, 2)
    if y is None or m is None or d is None:
        return None
    if not (1 <= m <= 12) or not (1 <= d <= _days_in_month(y, m)):
        return None
    return _days_from_civil(y, m, d)


_DAY_MS = 86400000

_TIME_OF_DAY = re.compile(
    r"([01][0-9]|2[0-3]):([0-5][0-9])(?::([0-5][0-9])(?:\.([0-9]+))?)?"
    r"(?:Z|([+-])([01][0-9]|2[0-3]):([0-5][0-9]))?"
)


def _try_parse_instant(text: str) -> int | None:
    """The instant a timestamp names, as whole milliseconds since 1970-01-01 UTC (Phase
    3127, D91). ``YYYY-MM-DD``, or that and ``THH:MM``, with seconds, a fraction of a
    second (cut to the millisecond) and an offset (``Z``, ``±HH:MM``) each optional. An
    offset is converted; without one the time is read as UTC, and a bare date is that
    day's midnight. ``None`` for everything else: no locale spelling, no ``24:00``, no
    sixty-first second."""
    day = _try_parse_day(text)
    if day is None:
        return None
    if len(text) == 10:
        return day * _DAY_MS
    time = _TIME_OF_DAY.fullmatch(text, 11)
    if time is None:
        return None
    hour, minute, second, fraction, sign, offset_hours, offset_minutes = time.groups()
    # Minutes east of UTC.
    offset = 0 if sign is None else (-1 if sign == "-" else 1) * (int(offset_hours) * 60 + int(offset_minutes))
    return (
        day * _DAY_MS
        + (int(hour) * 60 + int(minute) - offset) * 60000
        + int(second or 0) * 1000
        + int((fraction or "")[:3].ljust(3, "0"))
    )


def _nominal_days(step: _TemporalStep) -> float:
    """The step's NOMINAL length in days (rule 4) — a mean Gregorian month and
    year, so the FORMAT is a property of the rung rather than of the data."""
    if step.unit == "Days":
        return float(step.count)
    if step.unit == "Months":
        return float(step.count) * 30.436875  # 365.2425 / 12
    return float(step.count) * 365.2425


_TEMPORAL_LADDER: tuple[_TemporalStep, ...] = (
    _TemporalStep("Days", 1),
    _TemporalStep("Days", 2),
    _TemporalStep("Days", 5),
    _TemporalStep("Days", 10),
    _TemporalStep("Months", 1),
    _TemporalStep("Months", 2),
    _TemporalStep("Months", 3),
    _TemporalStep("Months", 6),
    _TemporalStep("Years", 1),
    _TemporalStep("Years", 2),
    _TemporalStep("Years", 5),
    _TemporalStep("Years", 10),
    _TemporalStep("Years", 20),
    _TemporalStep("Years", 50),
    _TemporalStep("Years", 100),
    _TemporalStep("Years", 200),
    _TemporalStep("Years", 500),
    _TemporalStep("Years", 1000),
    _TemporalStep("Years", 2000),
    _TemporalStep("Years", 5000),
    _TemporalStep("Years", 10000),
    _TemporalStep("Years", 20000),
    _TemporalStep("Years", 50000),
    _TemporalStep("Years", 100000),
    _TemporalStep("Years", 200000),
    _TemporalStep("Years", 500000),
    _TemporalStep("Years", 1000000),
    _TemporalStep("Years", 2000000),
    _TemporalStep("Years", 5000000),
)
"""The ladder, ascending (rule 3). Written out rather than generated: it is a
pinned vocabulary five hosts mirror, and an explicit list cannot drift on a
difference of opinion about exponentiation."""


def _ceil_to(k: int, i: int) -> int:
    """Round an index UP to the next multiple of ``k`` (both non-negative)."""
    return _trunc_div(i + k - 1, k) * k


def _month_window(k: int, lo: int, hi: int) -> tuple[int, int]:
    """The aligned window a month rung covers: ``(first aligned month index,
    count)`` over ``[lo, hi]``, in month-index space (``year·12 + month - 1``).
    Closed-form, so a count never generates a tick."""
    y0, m0, d0 = _civil_from_days(lo)
    # A `lo` past the 1st means `lo`'s own month start is outside the domain.
    first_idx = (y0 * 12 + m0 - 1) + (1 if d0 > 1 else 0)
    first = _ceil_to(k, first_idx)
    y1, m1, _ = _civil_from_days(hi)
    # `hi`'s own month start is always inside the domain (its day >= 1).
    last = _trunc_div(y1 * 12 + m1 - 1, k) * k
    if last < first:
        return first, 0
    return first, _trunc_div(last - first, k) + 1


def _year_window(k: int, lo: int, hi: int) -> tuple[int, int]:
    """The year rung's twin of :func:`_month_window`, in year space."""
    y0, m0, d0 = _civil_from_days(lo)
    first_year = y0 + (0 if (m0 == 1 and d0 == 1) else 1)
    first = _ceil_to(k, first_year)
    y1, _, _ = _civil_from_days(hi)
    last = _trunc_div(y1, k) * k
    if last < first:
        return first, 0
    return first, _trunc_div(last - first, k) + 1


def _tick_count(step: _TemporalStep, lo: int, hi: int) -> int:
    """How many ``step``-aligned ticks fall in ``[lo, hi]`` — closed-form, never by
    generation (rule 3), so walking the ladder is O(rungs) whatever the span."""
    if hi < lo:
        return 0
    if step.unit == "Days":
        return _trunc_div(hi - lo, step.count) + 1
    if step.unit == "Months":
        return _month_window(step.count, lo, hi)[1]
    return _year_window(step.count, lo, hi)[1]


def _temporal_ticks(step: _TemporalStep, lo: int, hi: int) -> list[int]:
    """The ``step``-aligned ticks in ``[lo, hi]``, ascending."""
    if hi < lo:
        return []
    if step.unit == "Days":
        return [lo + i * step.count for i in range(_trunc_div(hi - lo, step.count) + 1)]
    if step.unit == "Months":
        first, count = _month_window(step.count, lo, hi)
        out = []
        for i in range(count):
            idx = first + i * step.count
            out.append(_days_from_civil(_trunc_div(idx, 12), _trunc_mod(idx, 12) + 1, 1))
        return out
    first, count = _year_window(step.count, lo, hi)
    return [_days_from_civil(first + i * step.count, 1, 1) for i in range(count)]


def _choose_temporal_step(max_ticks: int, lo: int, hi: int) -> _TemporalStep:
    """The chosen rung: the FIRST whose in-domain tick count fits ``max_ticks``,
    else the coarsest (rule 3). Total — the ladder is never empty."""
    for s in _TEMPORAL_LADDER:
        if _tick_count(s, lo, hi) <= max_ticks:
            return s
    return _TEMPORAL_LADDER[-1]


def _temporal_domain(days: Sequence[int]) -> tuple[int, int]:
    """The domain: the data's own extent, unexpanded, with the degenerate guard
    (rule 2). No rows ⇒ ``[0, 1]`` — the epoch day and the one after it, which
    draws an axis rather than dividing by zero."""
    if not days:
        return 0, 1
    lo = min(days)
    hi = max(days)
    return (lo, lo + 1) if hi == lo else (lo, hi)


def _pad(width: int, v: int) -> str:
    s = str(v)
    if len(s) >= width:
        return s
    return "0" * (width - len(s)) + s


def _day_text(day: int) -> str:
    """A day in words, as a daily tick writes it."""
    return _temporal_label(_TemporalStep("Days", 1), day)


def _temporal_label(step: _TemporalStep, day: int) -> str:
    """The tick label for ``day`` under ``step`` — the granularity-adaptive format
    (rule 4). ``yyyy`` past a year, ``mmm yy`` past 27 days, else ``dd mmm yy``."""
    y, m, d = _civil_from_days(day)
    nominal = _nominal_days(step)
    if nominal > 365.0:
        return _pad(4, y)
    yy = _pad(2, _trunc_mod(y, 100))
    mmm = _MONTH_NAMES[m - 1]
    if nominal > 27.0:
        return mmm + " " + yy
    return _pad(2, d) + " " + mmm + " " + yy


# ── The ``Instant`` x axis (Phase 3127, D91, WIRE_FORMAT §3.6.48) ─────────────
#
# The same calendar as ``Temporal``, to the millisecond and in UTC. Below a day the ticks
# stand on whole multiples of a clock step; from a day up they are ``Temporal``'s own, over
# whole UTC days. No clock, no locale, no reader's time zone.

_HOUR_MS = 3600000

_InstantStep = int | _TemporalStep
"""How far apart the ticks stand: a clock step in milliseconds, or one of the calendar's."""

_INSTANT_LADDER: tuple[_InstantStep, ...] = (
    *(1, 2, 5, 10, 20, 50, 100, 200, 500),
    *(seconds * 1000 for seconds in (1, 2, 5, 10, 15, 30)),
    *(minutes * 60000 for minutes in (1, 2, 5, 10, 15, 30)),
    *(hours * _HOUR_MS for hours in (1, 2, 3, 6, 12)),
    *_TEMPORAL_LADDER,
)


def _midnights(lo: int, hi: int) -> tuple[int, int]:
    """The whole UTC days whose midnights lie inside ``[lo, hi]``."""
    return -(-lo // _DAY_MS), hi // _DAY_MS


def _instant_tick_count(step: _InstantStep, lo: int, hi: int) -> int:
    if isinstance(step, _TemporalStep):
        return _tick_count(step, *_midnights(lo, hi))
    return hi // step + (-lo // step) + 1


def _instant_ticks(step: _InstantStep, lo: int, hi: int) -> list[int]:
    """The instants the axis is ticked at under ``step``, all inside ``[lo, hi]``."""
    if isinstance(step, _TemporalStep):
        return [day * _DAY_MS for day in _temporal_ticks(step, *_midnights(lo, hi))]
    first = -(-lo // step)
    return [(first + i) * step for i in range(_instant_tick_count(step, lo, hi))]


def _choose_instant_step(max_ticks: int, lo: int, hi: int) -> _InstantStep:
    """The finest step that ticks the domain at most ``max_ticks`` times."""
    return next((s for s in _INSTANT_LADDER if _instant_tick_count(s, lo, hi) <= max_ticks), _INSTANT_LADDER[-1])


def _instant_domain(instants: Sequence[int]) -> tuple[int, int]:
    """The axis's domain: exactly the instants it holds. One instant is given the hour
    after it, so that it has a scale to stand on."""
    if not instants:
        return 0, _HOUR_MS
    lo, hi = min(instants), max(instants)
    return (lo, lo + _HOUR_MS) if hi == lo else (lo, hi)


def _instant_time_text(step_ms: int, ms: int) -> str:
    """The time of day under ``step_ms``: hours and minutes, and seconds and milliseconds
    only where the ticks stand that close."""
    in_day = ms % _DAY_MS
    text = f"{in_day // _HOUR_MS:02d}:{in_day // 60000 % 60:02d}"
    if step_ms < 60000:
        text += f":{in_day // 1000 % 60:02d}"
    return text + f".{in_day % 1000:03d}" if step_ms < 1000 else text


def _instant_day_text(ms: int) -> str:
    """The day an instant falls on, as a daily tick writes it."""
    return _day_text(ms // _DAY_MS)


def _instant_label(step: _InstantStep, ms: int) -> str:
    """An instant written alone, to the precision the axis is ticked at."""
    if isinstance(step, _TemporalStep):
        return _temporal_label(step, ms // _DAY_MS)
    return f"{_instant_day_text(ms)} {_instant_time_text(step, ms)}"


def _exact_instant_text(ms: int) -> str:
    """An instant to the minute, or finer where it is."""
    return _instant_label(next((step for step in (60000, 1000) if ms % step == 0), 1), ms)


# ── DrawStyle builders (untagged style objects; only Some fields emitted) ─────


def _static(value: Value) -> Obj:
    return Obj("Static", {"value": value})


def _style_fill(fill: str) -> Obj:
    return Obj(None, {"fill": _static(fill)})


def _style_stroke(stroke: str, width: float) -> Obj:
    return Obj(None, {"stroke": _static(stroke), "strokeWidth": _static(width)})


# A translucent categorical fill (Phase 637 — area bands). The gridlines stay
# legible through the band; the series' full-strength Polyline edge on top
# carries the categorical colour at full contrast. Dropped to a wash (default
# chart style v2): at 0.35 two overlaid bands read as a third colour and the
# chrome beneath them disappears.
_AREA_FILL_OPACITY = 0.12

# Mark-geometry constants (default chart style v2).
_BAR_MAX_THICKNESS = 28.0  # hard pixel ceiling on a single bar's thickness
_BAR_GROUP_WIDTH_FRACTION = 0.7  # the share of a category's band its bars take between them
_STACK_SEGMENT_GAP = 2.0  # geometric gap between consecutive stacked-bar segments
_WEDGE_GAP_DEGREES = 0.75  # geometric angular padding between pie wedges

# Length of the small OUTSIDE tick marks on both axes: y-axis marks run left
# from the spine, x-axis marks run down from it, so neither eats plot area.
_TICK_MARK_LENGTH = 5.0


def _bar_thickness(slot: float) -> float:
    """How thick a bar is in its own slot."""
    return _r2(min(slot * 0.9, _BAR_MAX_THICKNESS))


def _style_fill_opacity(fill: str, opacity: float) -> Obj:
    return Obj(None, {"fill": _static(fill), "opacity": _static(opacity)})


def _with_mark(style: Obj, mark_id: str) -> Obj:
    """Phase 642 — stamp a derivation-based mark identity onto a data-bearing
    shape's style (`series-field|category-key`, or the series field alone for a
    one-shape-per-series mark). Chrome deliberately stays unstamped — its
    identity is structural, not data-borne."""
    return Obj(style.tag, {**style.fields, "markId": mark_id})


def _with_fact(style: Obj, fact_id: str | None) -> Obj:
    """Phase 3126 (D90) — the fact a mark was drawn from, on the marks that are one
    datum each: a bar or a stack's segment, a scatter point, a pie slice, a heatmap
    cell. A line or an area is one mark over many facts and carries none."""
    return style if fact_id is None else Obj(style.tag, {**style.fields, "factId": fact_id})


# Phase 883 — the separator between the three parts of a hover readout. A middle
# dot with spaces of its own: not a character a series or category name is likely
# to contain (a hyphen, a slash and a comma all are), and it reads as a separator
# rather than as punctuation belonging to either side.
_TIP_SEPARATOR = " · "


def _with_tip(style: Obj, text: str) -> Obj:
    """Phase 883 — stamp the hover readout onto a data-bearing shape's style.

    An EMPTY readout is dropped rather than encoded: an empty SVG ``<title>``
    suppresses the native tooltip AND overrides the element's accessible name
    with nothing, which is worse than having no title at all.
    """
    if text == "":
        return style
    return Obj(style.tag, {**style.fields, "tip": text})


def _style_stroke_ink(opacity: float, width: float) -> Obj:
    """Surface-relative structural stroke (``currentColor`` at a per-role opacity)."""
    return Obj(None, {"stroke": _static(_INK), "strokeWidth": _static(width), "opacity": _static(opacity)})


def _text_style(opacity: float | None, anchor: str, size: float, emphasis: str, rotation: float | None = None) -> Obj:
    """Surface-relative text-label style: ``currentColor`` + optional per-role opacity.

    ``rotation`` (Phase 879) is the clockwise rotation in degrees about the
    label's own anchor point; omitted when ``None``, so an unrotated drawing is
    byte-unchanged."""
    fields: dict[str, Value] = {
        "fill": _static(_INK),
        "textAnchor": anchor,
        "fontSize": size,
        "emphasis": emphasis,
        "fontFamily": _CHART_FONT,
    }
    if opacity is not None:
        fields["opacity"] = _static(opacity)
    if rotation is not None:
        fields["rotation"] = rotation
    return Obj(None, fields)


def _literal(text: str) -> Value:
    # 0.2.0 — the bare JSON string IS the canonical TextSource.Literal form.
    return text


def _literal_text_of(source: Value) -> str | None:
    """The text behind a ``Literal`` text source, or ``None`` for the ``Bound``
    and ``I18n`` arms. Both literal spellings answer — the bare string is
    canonical (§16) and the ``{"$type":"Literal","text":…}`` envelope stays
    decode-accepted — so a host that has not normalised its input still measures
    the text it will draw."""
    if isinstance(source, str):
        return source
    if isinstance(source, Obj) and source.tag == "Literal":
        text = source.fields.get("text")
        return text if isinstance(text, str) else None
    return None


def _bound_text(font_size: float, extent: float, t: Value, suffix: str = "") -> Value:
    """Bound a title, and what is said after it, to the extent it runs along. Only a ``Literal`` can be
    truncated — the text behind a ``Bound`` or ``I18n`` arm is not known here — and that is the honest
    boundary: those pass through and may overrun, which is a visible fact rather than a silently wrong
    measurement (the text contract, clause 4, identical on every host)."""
    literal = _literal_text_of(t)
    if literal is None:
        return t
    room = max(0.0, extent - _text_width(font_size, suffix))
    return _literal(_truncate_to_width(font_size, room, literal) + suffix)


# ── Shape builders (tagged ``$type`` objects) ────────────────────────────────


def _line(x1: float, y1: float, x2: float, y2: float, style: Obj) -> Obj:
    return Obj("Line", {"x1": x1, "y1": y1, "x2": x2, "y2": y2, "style": style})


def _rectangle(x: float, y: float, w: float, h: float, corner: float | None, style: Obj) -> Obj:
    fields: dict[str, Value] = {"x": x, "y": y, "width": w, "height": h, "style": style}
    if corner is not None:
        fields["cornerRadius"] = corner
    return Obj("Rectangle", fields)


def _label(x: float, y: float, text: Value, style: Obj) -> Obj:
    return Obj("Label", {"x": x, "y": y, "text": text, "style": style})


def _polyline(points: list[tuple[float, float]], style: Obj) -> Obj:
    pts = Arr([Obj(None, {"x": px, "y": py}) for px, py in points])
    return Obj("Polyline", {"points": pts, "style": style})


def _polygon(points: list[tuple[float, float]], style: Obj) -> Obj:
    pts = Arr([Obj(None, {"x": px, "y": py}) for px, py in points])
    return Obj("Polygon", {"points": pts, "style": style})


def _circle(cx: float, cy: float, r: float, style: Obj) -> Obj:
    return Obj("Circle", {"cx": cx, "cy": cy, "r": r, "style": style})


def _curve(commands: list[Obj], style: Obj) -> Obj:
    return Obj("Curve", {"commands": Arr(list(commands)), "style": style})


def _pt(x: float, y: float) -> Obj:
    return Obj(None, {"x": x, "y": y})


# ── The chart spec (the neutral cross-host lowering input) ────────────────────


@dataclass(frozen=True)
class ChartSeries:
    """Phase 3126 (D90, WIRE_FORMAT §3.6.47) — one series stated in
    :attr:`ChartSpec.series`: its column, and what else is said about it. Absent
    members read as a ``y_fields`` column's: the chart's own kind, the left axis,
    ``"Actual"`` values, the column's name."""

    field: str
    label: Value | None = None
    kind: str | None = None
    axis: str | None = None
    stack_group: str | None = None
    interval: tuple[str, str] | None = None
    role: str | None = None
    fact_field: str | None = None


@dataclass(frozen=True)
class ChartSpec:
    """The resolved chart layout inputs — the neutral lowering contract.

    Mirrors the F# ``ChartSpec`` fields the lowering reads: ``kind`` (``Bar``
    grouped + stacked, ``Line``, ``Area`` overlaid + stacked, ``Scatter``,
    ``Pie`` and — Phase 2655 — ``Heatmap`` are lowered), the ``x_field``
    category (Scatter: numeric) column, the ``y_fields`` series columns, the
    optional ``title``, and ``stacked`` (Bar/Area geometry only).

    Phase 1143 — the four ``TextSource``-typed fields (``title``, ``x_title``,
    ``y_title``, ``subtitle``) carry a wire ``TextSource``: the bare string that
    is the canonical ``Literal`` form (§16), or a tagged ``Obj`` for the
    ``Literal`` envelope / ``Bound`` / ``I18n`` arms. Every arm CROSSES into the
    drawing unresolved and resolves at RENDER time; none is dropped, and none is
    resolved here. They were ``str`` until 1143, which made that unrepresentable
    and silently dropped every non-literal arm at the bridge. The cross-host
    statement is the reference host's ``docs/CHART-LOWERING-TEXT-CONTRACT.md``.
    """

    kind: str
    x_field: str
    y_fields: tuple[str, ...]
    title: Value | None = None
    stacked: bool = field(default=False)
    # Phase 878 — the axis names + the subtitle. WIRE fields, on the same side
    # of the D8 line as ``title``: what an axis is CALLED is the author's
    # meaning, where and how it is drawn stays the host's. All three are
    # optional, and the axis titles are DEFAULT-ON — an absent one falls back to
    # the capitalised field name, so an axis is never nameless.
    x_title: Value | None = None
    y_title: Value | None = None
    subtitle: Value | None = None
    # Phase 880 — WHERE the legend sits, and whether it sits anywhere at all.
    # A WIRE field for the same reason the titles above are (D8): the edge an
    # author wants the legend on is their meaning; the column widths and pitches
    # that realise it are the host's, above.
    #
    # Absent means "the host default" (``_LEGEND_POSITION_DEFAULT``, which is
    # ``Right``) — NOT "no legend"; suppression is the explicit ``"None"``. So
    # absence stays the ordinary shape and is omitted on the wire, and an author
    # who wants no legend has to say so.
    legend_position: str | None = None
    # Phase 881 — whether the values are written onto the picture. A WIRE field
    # in the same way: whether a reader is meant to read the NUMBERS or the
    # shape is the author's meaning; the type size, the offsets and the fit rule
    # that decide whether a given label draws are the host's, above.
    #
    # Absent means ``"Off"``, which is also the default, so an absent field
    # lowers to the pre-881 picture byte-for-byte. ``"Ends"`` is the only other
    # value there is.
    data_labels: str | None = None
    # Phase 882 — what the x column MEANS: discrete ``Category`` bands or
    # ``Temporal`` dates on a continuous day-scale. A WIRE field, and a DECLARED
    # one: what a column is is the author's meaning, and inferring it (from the
    # column type, or worse from the cell strings) would make one wire tree draw
    # a band axis or a temporal one depending on where its rows came from.
    #
    # Absent means ``"Category"``, which is also the default, so an absent field
    # lowers to the pre-882 picture byte-for-byte. ``"Temporal"`` is the only
    # other value there is, and the pre-emit validator grounds it against the
    # column type where the schema is statically known (FUARAN097).
    x_scale: str | None = None
    # Phase 1490/1491/1492 — the data-addressed annotations (§4l): reference
    # lines, event markers and range bands, one closed union carried as its
    # canonical wire mapping (``{"$type": "ReferenceLine", "value": 140}``). A
    # WIRE field, and semantic through and through: WHERE in the data a threshold
    # or an episode sits is the author's meaning; the stroke weights, opacities
    # and label offsets that draw it are the host's, above.
    #
    # Absent (and empty) draws nothing, so a pre-1490 chart lowers byte-for-byte.
    annotations: Sequence[Obj] | None = None
    # Phase 2655 — a ``Heatmap``'s DECLARED colour scale, carried as its
    # canonical wire mapping (``{"$type": "Diverging", "min": -1, "max": 1}``):
    # sequential from a floor, or diverging about a midpoint. The author states
    # what the value means; the lowering picks the ramp stop. No colour crosses
    # the wire. Absent means sequential over the data's extent.
    scale: Mapping[str, object] | None = None
    #: Phase 2809 (D38) — the column whose boolean ``True`` marks a row WITHHELD
    #: by a disclosure gate: the row draws a placeholder, never its value and
    #: never a zero. ``None`` means nothing is withheld.
    withheld_field: str | None = None
    #: Phase 2654 (D39) — the mark channels: ``interval`` is ``(low, high)`` column
    #: names on the single series; ``size_field`` sizes a Scatter point by area;
    #: ``sort_by`` is ``(field, "asc" | "desc")``; ``path_field`` joins a Scatter
    #: series' points in that column's order. A channel on a kind that does not read
    #: it is NEUTRALISED.
    interval: tuple[str, str] | None = None
    size_field: str | None = None
    sort_by: tuple[str, str] | None = None
    path_field: str | None = None
    #: Phase 2843 (D86) — the layout members: ``orientation="Horizontal"`` lays a
    #: ``Bar``'s categories down the left with its bars extending right (``None``
    #: means ``"Vertical"``); ``facet_field`` draws one panel per distinct value of
    #: the column under shared scales (Bar, Line, Area, Scatter). A member the kind
    #: does not read is NEUTRALISED.
    orientation: str | None = None
    facet_field: str | None = None
    #: Phase 3126 (D90) — the series stated one by one, in place of ``y_fields``:
    #: each with its own mark, axis, stack, interval, role, label and fact column.
    #: ``y2_title`` and ``y2_format`` describe the right axis; ``normalized`` draws
    #: the left axis's stacks as shares; ``fact_field`` is the column of the
    #: identifier a mark carries. What a chart cannot draw is NEUTRALISED.
    series: Sequence[ChartSeries] | None = None
    normalized: bool = False
    y2_title: Value | None = None
    y2_format: Mapping[str, object] | None = None
    fact_field: str | None = None
    #: Phase 3127 (D91, WIRE_FORMAT §3.6.48) — the analytical forms. ``y_scale`` and
    #: ``y2_scale`` (``{"$type": "IncludeZero" | "FitData" | "Log10" | "SymLog",
    #: "linearThreshold": …}``) scale the value axes, where every mark on the axis is a
    #: line or a point; ``curve`` and ``markers`` say how a line or an area is drawn;
    #: ``inner_radius`` is a ``Donut``'s hole as a share of its radius and
    #: ``centre_label`` names the total written in it; ``bin_end_field`` is where each of
    #: a ``Histogram``'s bins ends. What a chart cannot draw is NEUTRALISED.
    y_scale: Mapping[str, object] | None = None
    y2_scale: Mapping[str, object] | None = None
    curve: str | None = None
    markers: bool = False
    inner_radius: float | None = None
    centre_label: Value | None = None
    bin_end_field: str | None = None
    #: Phase 3129 (D94, WIRE_FORMAT §3.6.50) — what a reader may drag, each its canonical
    #: wire record, and the two keys the chart holds a stretch of its x axis under, which
    #: no handle may share.
    handles: Sequence[Obj] = ()
    viewport_state_key: str | None = None
    brush_state_key: str | None = None
    # Phase 876 — the VALUE axis's number format, reusing the existing
    # ``Format`` vocabulary, carried as its canonical wire mapping
    # (``{"$type": "Currency", "isoCode": "GBP"}``). A WIRE field: a semantic
    # declaration, not an appearance.
    value_format: Mapping[str, object] | None = None
    #: Phase 3130 (D95) — the column of a BoxPlot's outliers, one a row; and the column of the
    #: group each of a Treemap's tiles stands in.
    outlier_field: str | None = None
    group_field: str | None = None
    #: Phase 3131 (D96) — the regions a Choropleth colours, each its canonical wire record.
    regions: Sequence[Obj] = ()
    #: Phase 2656 (D106) — six statistical and comparison chart kinds.
    series2: str | None = None
    stages: tuple[str, ...] | None = None
    funnel_base: str | None = None
    steps: Sequence[Obj] | None = None
    mover_threshold: float | None = None
    row_field: str | None = None
    column_field: str | None = None
    inertia: tuple[float, ...] | None = None
    # Phase 876 — the axis-unit mode + gate. NOT wire fields: the chart style is
    # a lowering parameter, so a display-unit convention is the host's choice.
    axis_unit_mode: str = "Words"
    display_unit_min_exponent: int = DISPLAY_UNIT_MIN_EXPONENT


MARK_KINDS = frozenset({"BoxPlot", "RangeBar", "Treemap", "Sankey", "Choropleth"})
"""The kinds drawn from what their rows hold rather than a value a category (Phase 3130, D95;
Phase 3131, D96)."""

PROMOTED_KINDS = frozenset({"Fan", "NestedFunnel", "Dumbbell", "Waterfall", "Slope", "CorrespondenceMap"})
"""Phase 2656 (D106) — six statistical and comparison chart kinds, validated pre-emit (FUARAN217 /
FUARAN218) and rendered as the declared chart placeholder on this static SSR host."""

LOWERED_KINDS = MARK_KINDS | {"Bar", "Line", "Area", "Scatter", "Pie", "Heatmap", "Donut", "Histogram"}
"""The ``ChartKind``s this module lowers to a real ``Drawing`` (the render
dispatch consults THIS, so the first-party render branch and the lowering's
arm set can never drift apart). Every kind, since ``Heatmap`` gained its arm
(Phase 2655)."""


def chart_spec_of(kind: str, fields: dict[str, Value]) -> ChartSpec | None:
    """A chart's declared wire members as the lowering's ``ChartSpec``, or ``None`` where it
    names no x column. One statement, read by the page, the table and the validator."""
    x_field = fields.get("xField")
    y_fields_raw = fields.get("yFields")
    if not isinstance(x_field, str) or not isinstance(y_fields_raw, Arr):
        return None
    y_fields = tuple(y for y in y_fields_raw.items if isinstance(y, str))

    # Phase 1143 — the four TextSource-typed fields (title, xTitle, yTitle,
    # subtitle) cross the bridge UNRESOLVED, whichever arm they carry. The
    # lowering reaches its labels with the text source itself and a Bound or
    # I18n arm resolves at RENDER time, where this host's sources and
    # catalogue are; the lowering reserves space by the PRESENCE of these
    # fields and never by their text, which is what makes that affordable.
    #
    # This bridge kept the LITERAL arm only until 1143 and dropped the rest,
    # so an authored I18n title vanished from a localised chart and a bound
    # axis name was silently replaced by a capitalised column name. The
    # cross-host statement is the reference host's
    # ``docs/CHART-LOWERING-TEXT-CONTRACT.md``; a bare string is still the
    # canonical Literal spelling and needs no unwrapping — an absent field
    # is absent, which is what ``.get`` already yields.
    stacked = fields.get("stacked") is True

    # Phase 876 — the declared value-axis number format crosses the bridge
    # as its canonical wire mapping (the shape the lowering reads).
    # `axisUnitMode` is a STYLE selector, not a wire field — never read here.
    def tagged_field(key: str) -> dict[str, object] | None:
        src = fields.get(key)
        return {"$type": src.tag, **src.fields} if isinstance(src, Obj) and isinstance(src.tag, str) else None

    # Phase 880 — the legend edge (bare enum name; absent means the host
    # default, the explicit "None" suppresses the legend).
    legend_position_src = fields.get("legendPosition")
    legend_position = legend_position_src if isinstance(legend_position_src, str) else None

    # Phase 881 — whether the values are written onto the picture (bare enum
    # name; absent means "Off", which is also the default, so a headless
    # render of a pre-881 tree is byte-unchanged).
    data_labels_src = fields.get("dataLabels")
    data_labels = data_labels_src if isinstance(data_labels_src, str) else None

    # Phase 882 — what the x column MEANS (bare enum name; absent means
    # "Category", which is also the default, so a headless render of a
    # pre-882 tree is byte-unchanged).
    x_scale_src = fields.get("xScale")
    x_scale = x_scale_src if isinstance(x_scale_src, str) else None

    # Phase 1490/1491/1492 — the data-addressed annotations (§4l). Semantic
    # through and through: WHERE in the data a threshold, an episode or a
    # shock sits is the author's meaning, and the lowering owns every pixel
    # that draws it. Each annotation's LABEL crosses UNRESOLVED, whichever arm
    # it carries, on the Phase 1143 text contract — the lowering's fit gate is
    # confined to the literal arm precisely so it never measures text it
    # cannot know. Absent stays absent, so a pre-1490 tree lowers unchanged.
    annotations_src = fields.get("annotations")
    annotations = [a for a in annotations_src.items if isinstance(a, Obj)] if isinstance(annotations_src, Arr) else None

    # Phase 2655 — a heatmap's declared colour scale crosses the bridge as its
    # canonical wire mapping, the shape the lowering reads. Absent stays
    # absent: sequential over the data's extent.
    scale = tagged_field("scale")

    # Phase 2809 — the withheld flag column, carried as declared: the lowering
    # reads each row's flag and never a withheld row's values.
    withheld_src = fields.get("withheldField")
    withheld_field = withheld_src if isinstance(withheld_src, str) else None

    # Phase 2654 — the mark channels, carried as declared: the lowering reads
    # each only on the kinds that admit it.
    def str_field(obj: Value, key: str) -> str | None:
        v = obj.fields.get(key) if isinstance(obj, Obj) else None
        return v if isinstance(v, str) else None

    def interval_of(src: Value) -> tuple[str, str] | None:
        low, high = str_field(src, "low"), str_field(src, "high")
        return (low, high) if low is not None and high is not None else None

    sort_src = fields.get("sortBy")
    sort_field, sort_direction = str_field(sort_src, "field"), str_field(sort_src, "direction")
    sort_by = (sort_field, sort_direction) if sort_field is not None and sort_direction is not None else None
    size_src = fields.get("sizeField")
    path_src = fields.get("pathField")
    # Phase 2843 — the layout members, carried as declared: the lowering reads
    # each only on the kinds that admit it.
    orientation_src = fields.get("orientation")
    facet_src = fields.get("facetField")

    # Phase 3126 — the series stated one by one, and what reads against them,
    # carried as declared: the lowering settles the list, and a series' label
    # crosses unresolved as every other text does.
    series_src = fields.get("series")
    series = (
        [
            ChartSeries(
                field=str_field(s, "field") or "",
                label=s.fields.get("label"),
                kind=str_field(s, "kind"),
                axis=str_field(s, "axis"),
                stack_group=str_field(s, "stackGroup"),
                interval=interval_of(s.fields.get("interval")),
                role=str_field(s, "role"),
                fact_field=str_field(s, "factField"),
            )
            for s in series_src.items
            if isinstance(s, Obj)
        ]
        if isinstance(series_src, Arr)
        else None
    )
    fact_src = fields.get("factField")
    handles_src = fields.get("handles")
    regions_src = fields.get("regions")
    stages_src = fields.get("stages")
    steps_src = fields.get("steps")
    mover_src = fields.get("moverThreshold")
    inertia_src = fields.get("inertia")
    # Phase 3127 — the analytical forms, carried as declared: the lowering settles
    # which of them the chart draws.
    curve_src = fields.get("curve")
    inner_src = fields.get("innerRadius")
    bin_end_src = fields.get("binEndField")

    return ChartSpec(
        kind=kind,
        x_field=x_field,
        y_fields=y_fields,
        title=fields.get("title"),
        stacked=stacked,
        value_format=tagged_field("valueFormat"),
        # Phase 878 — the axis names + the muted subtitle.
        x_title=fields.get("xTitle"),
        y_title=fields.get("yTitle"),
        subtitle=fields.get("subtitle"),
        legend_position=legend_position,
        data_labels=data_labels,
        x_scale=x_scale,
        annotations=annotations,
        scale=scale,
        withheld_field=withheld_field,
        interval=interval_of(fields.get("interval")),
        size_field=size_src if isinstance(size_src, str) else None,
        sort_by=sort_by,
        path_field=path_src if isinstance(path_src, str) else None,
        orientation=orientation_src if isinstance(orientation_src, str) else None,
        facet_field=facet_src if isinstance(facet_src, str) else None,
        series=series,
        normalized=fields.get("normalized") is True,
        y2_title=fields.get("y2Title"),
        y2_format=tagged_field("y2Format"),
        fact_field=fact_src if isinstance(fact_src, str) else None,
        y_scale=tagged_field("yScale"),
        y2_scale=tagged_field("y2Scale"),
        curve=curve_src if isinstance(curve_src, str) else None,
        markers=fields.get("markers") is True,
        inner_radius=float(inner_src)
        if isinstance(inner_src, (int, float)) and not isinstance(inner_src, bool)
        else None,
        centre_label=fields.get("centreLabel"),
        bin_end_field=bin_end_src if isinstance(bin_end_src, str) else None,
        viewport_state_key=str_field(Obj(None, fields), "viewportStateKey"),
        brush_state_key=str_field(Obj(None, fields), "brushStateKey"),
        outlier_field=str_field(Obj(None, fields), "outlierField"),
        group_field=str_field(Obj(None, fields), "groupField"),
        regions=[r for r in regions_src.items if isinstance(r, Obj)] if isinstance(regions_src, Arr) else (),
        series2=str_field(Obj(None, fields), "series2"),
        stages=tuple(s for s in stages_src.items if isinstance(s, str)) if isinstance(stages_src, Arr) else None,
        funnel_base=str_field(Obj(None, fields), "funnelBase"),
        steps=[s for s in steps_src.items if isinstance(s, Obj)] if isinstance(steps_src, Arr) else None,
        mover_threshold=float(mover_src)
        if isinstance(mover_src, (int, float)) and not isinstance(mover_src, bool)
        else None,
        row_field=str_field(Obj(None, fields), "rowField"),
        column_field=str_field(Obj(None, fields), "columnField"),
        inertia=tuple(
            float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else math.nan for v in inertia_src.items
        )
        if isinstance(inertia_src, Arr)
        else None,
        handles=[h for h in handles_src.items if isinstance(h, Obj)] if isinstance(handles_src, Arr) else (),
    )


# ── Boxes, spans, tiles, flows and regions (Phases 3130 and 3131, D95 and D96,
#    WIRE_FORMAT §3.6.51 and §3.6.52) ────────────────────────────────────────
#
# What a ``BoxPlot``, a ``RangeBar``, a ``Treemap``, a ``Sankey`` and a ``Choropleth`` name:
# each reads ``y_fields`` by position. :mod:`.mark_rows` reads what their rows hold.


def mark_names(spec: ChartSpec) -> tuple[str, ...]:
    """The columns that say which mark a row is, in the order a table reads them: a withheld
    row still says these."""
    if spec.kind == "Treemap" and spec.group_field is not None:
        return spec.group_field, spec.x_field
    if spec.kind == "CorrespondenceMap":
        return tuple(f for f in (spec.row_field, spec.column_field) if f)
    return (spec.x_field, *spec.y_fields[:1]) if spec.kind == "Sankey" else (spec.x_field,)


def mark_values(spec: ChartSpec) -> tuple[str, ...]:
    """The columns that hold what a mark is worth, in the same order."""
    if spec.kind == "Sankey":
        return tuple(spec.y_fields[1:])
    if spec.kind in ("Fan", "NestedFunnel", "Dumbbell", "Slope"):
        return (*spec.y_fields, *((spec.series2,) if spec.series2 else ()))
    if spec.kind == "CorrespondenceMap":
        return (spec.x_field, *spec.y_fields)
    outliers = (spec.outlier_field,) if spec.kind == "BoxPlot" and spec.outlier_field is not None else ()
    return (*spec.y_fields, *outliers)


def ends_on_time(spec: ChartSpec) -> bool:
    """Whether a range bar's two ends are dates or instants: its value axis is declared so, as
    an x axis is by ``x_scale``."""
    return spec.kind == "RangeBar" and spec.y_scale is not None and spec.y_scale.get("$type") in ("Temporal", "Instant")


_MARK_COLUMNS: Mapping[str, tuple[int, str]] = {
    "BoxPlot": (
        5,
        "a box is five numbers, so name the columns of its lowest value, first quartile, median, "
        "third quartile and highest, in that order",
    ),
    "RangeBar": (2, "a span has two ends, so name the columns of its start and its end, in that order"),
    "Treemap": (1, "a tile has one size, so name the one column that holds its value"),
    "Sankey": (
        2,
        "a flow has an end and a size, so name the columns of its target and its value, in that order",
    ),
    "Choropleth": (1, "a region has one fill, so name the one column that holds its value"),
    "Fan": (1, "a fan chart compares one primary share column in yFields against series2"),
    "NestedFunnel": (
        1,
        "a nested funnel reads one primary stage-value column in yFields "
        "(and an optional comparison column in series2)",
    ),
    "Dumbbell": (1, "a dumbbell chart pairs one primary value column in yFields with series2"),
    "Waterfall": (1, "a waterfall reads one signed step-value column in yFields"),
    "Slope": (1, "a slope chart pairs one first-period column in yFields with series2"),
    "CorrespondenceMap": (
        1,
        "a correspondence map places Dimension 1 in xField and Dimension 2 in the one column of yFields",
    ),
}
"""How many value columns each of the five reads, and what they are."""


def mark_field_problem(spec: ChartSpec) -> str | None:
    """What is wrong with the columns one of the five names, in words that follow "the
    chart", or ``None``."""
    reads = _MARK_COLUMNS.get(spec.kind)
    named = len(spec.y_fields)
    if reads is None or spec.series is not None or named == reads[0]:
        return None
    return f"names {named} value {'column' if named == 1 else 'columns'}; {reads[1]}"


# ── Row field extraction ─────────────────────────────────────────────────────


def _row_get(row: Mapping[str, object], field_name: str) -> object:
    return row.get(field_name)


def _present_value_of(row: Mapping[str, object], field_name: str) -> float | None:
    """Phase 2809 (D38) — a value cell, or ``None`` when it is MISSING.

    Present is a finite number or a boolean (1/0, as FUARAN087 and the Heatmap arm
    read it); everything else — an empty cell, a string, a date, a non-finite
    number — is missing, and a missing value is drawn as a GAP on every arm, never
    as a zero. Until this phase the series arms read it as ``0.0``, so a bar whose
    value was missing was drawn at height zero. Non-finite (Phase 640): NaN and
    Infinity would poison every domain computation; wire-carried data can never be
    non-finite, so that arm covers host-side rows only.
    """
    v = _row_get(row, field_name)
    if isinstance(v, bool):
        return 1.0 if v else 0.0
    if isinstance(v, (int, float)):
        f = float(v)
        return None if math.isnan(f) or math.isinf(f) else f
    return None


def _is_withheld_row(withheld_field: str | None, row: Mapping[str, object]) -> bool:
    """Phase 2809 (D38) — whether a row is WITHHELD: its cell in the declared
    ``withheld_field`` is the boolean ``True``. Any other cell, or no declaration,
    leaves the row to its values. A withheld row's values are never read."""
    return withheld_field is not None and _row_get(row, withheld_field) is True


# ── Series read from the rows (Phase 2568, WIRE_FORMAT §3.6.29) ──────────────
#
# An EMPTY ``y_fields`` means the chart's series are its rows' numeric columns:
# every column other than ``x_field`` that at least one row carries as a number
# and no row carries as anything else, one series per column, named by the
# column. An empty cell (``None``, or a key the row does not hold) says nothing
# either way, so a ragged feed's sparse column still plots; so does a value of no
# recognised type, as in the reference host's cell projection. A string, a
# boolean or a date disqualifies the column: a boolean is a flag and a date is an
# axis. ORDER IS ORDINAL BY COLUMN NAME (UTF-16 code units, the canonical
# writer's member order), the one order every host derives alike. A non-empty
# ``y_fields`` is returned as authored, so every authored chart lowers to the
# bytes it lowered to before.

#: The reference host's series cap (``ChartLimits.defaults.MaxSeries``): more
#: derived series than this is the refusal drawing, never a truncation.
MAX_SERIES = 32


def _utf16_key(s: str) -> bytes:
    return s.encode("utf-16-be", "surrogatepass")


def derived_series_fields(x_field: str, rows: Sequence[Mapping[str, object]]) -> list[str]:
    """The numeric columns of ``rows`` other than ``x_field``, Ordinal-ordered —
    the series an empty ``y_fields`` derives (Phase 2568)."""
    numeric: set[str] = set()
    disqualified: set[str] = set()
    for row in rows:
        for column, v in row.items():
            if column == x_field:
                continue
            if isinstance(v, (bool, str, datetime.date)):
                disqualified.add(column)
            elif isinstance(v, (int, float)):
                numeric.add(column)
    return sorted(numeric - disqualified, key=_utf16_key)


def _present_runs(n: int, present: Callable[[int], bool]) -> list[tuple[int, int]]:
    """Phase 2809 — the maximal runs of consecutive indices ``0 .. n-1`` for which
    ``present`` holds, as ``(first, last)`` pairs in order. A Line or an Area draws
    each run exactly as it drew a whole series before."""
    runs: list[tuple[int, int]] = []
    start = -1
    for i in range(n + 1):
        if i < n and present(i):
            if start < 0:
                start = i
        elif start >= 0:
            runs.append((start, i - 1))
            start = -1
    return runs


def _present_in(values: Sequence[object | None]) -> Callable[[int], bool]:
    """Phase 2809 — whether a series has a PRESENT value at an index."""
    return lambda i: values[i] is not None


#: Phase 2809 — the word a WITHHELD datum's readout ends in.
_WITHHELD_WORD = "withheld"

#: The word where a mark has no value (Phase 3131).
_MISSING_WORDS = "no value"
#: Phase 2809 — the side of a WITHHELD placeholder (the reference host's
#: ``ChartStyle.WithheldMarkSize``): a fixed size, so no height implies a value.
_WITHHELD_MARK_SIZE = 8.0


# ─── The mark channels (Phase 2654, D39, WIRE_FORMAT §3.6.37) ──────────────────

_SCATTER_POINT_RADIUS = 4.0  # a point with no size channel
_SCATTER_MIN_RADIUS = 2.0  # a sized point's floor (``ChartStyle.ScatterMinRadius``)
_SCATTER_MAX_RADIUS = 16.0  # the largest size drawn (``ChartStyle.ScatterMaxRadius``)
_INTERVAL_CAP_WIDTH = 8.0  # an error bar's caps (``ChartStyle.IntervalCapWidth``)
_INTERVAL_BAND_OPACITY = 0.2  # an interval band's wash (``ChartStyle.IntervalBandOpacity``)
_INTERVAL_DASH = " – "  # between an interval's two ends in a readout
_INTERVAL_WORD = "interval"  # the readout of an interval band


def _interval_applies(spec: ChartSpec) -> bool:
    """Whether the chart's ``interval`` is read: one series on a Bar, Line, Area or Scatter."""
    return (
        spec.interval is not None
        and spec.series is None
        and len(spec.y_fields) == 1
        and spec.kind in ("Bar", "Line", "Area", "Scatter")
    )


def _scatter_channel(spec: ChartSpec, field_name: str | None) -> str | None:
    """A Scatter-only channel's column, or ``None`` off Scatter."""
    return field_name if spec.kind == "Scatter" else None


def _is_time_scale(spec: ChartSpec) -> bool:
    """Phase 3127 — whether a chart's x axis is a continuous run of dates or of instants."""
    return spec.x_scale in ("Temporal", "Instant")


def _draws_time_axis(spec: ChartSpec) -> bool:
    """Whether the chart draws its x column on such an axis: a slice has none, and a bin has
    its own."""
    return spec.kind not in MARK_KINDS | PROMOTED_KINDS | {"Pie", "Donut", "Histogram"} and _is_time_scale(spec)


def _time_place(spec: ChartSpec, iso: str) -> int | None:
    """Where such an axis puts a date: a day on a ``Temporal`` axis, which discards the time
    of day, and a millisecond on an ``Instant`` one, which keeps it. An unparseable cell
    reads as the epoch on the first, whose grounding rule (FUARAN097) is loud upstream, and
    refuses the chart on the second."""
    return _try_parse_instant(iso) if spec.x_scale == "Instant" else _try_parse_day(iso)


# ── What a reader may drag (Phase 3129, D94, WIRE_FORMAT §3.6.50) ─────────────


def _handle_time_axis(spec: ChartSpec) -> bool:
    """Whether a marker can stand on the chart's x axis: a time axis that is drawn as one."""
    return (
        _draws_time_axis(spec)
        and spec.kind != "Heatmap"
        and not (spec.kind == "Bar" and spec.orientation == "Horizontal")
    )


def _handle_number_axis(spec: ChartSpec) -> bool:
    return spec.kind == "Histogram" or (spec.kind == "Scatter" and not _is_time_scale(spec))


def _handle_place(spec: ChartSpec, value: Value) -> float:
    """An end or a resting place in its axis's own units; NaN for one it cannot place."""
    if isinstance(value, str):
        at = _time_place(spec, value)
        return math.nan if at is None else float(at)
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else math.nan


def _handle_move(handle: Obj) -> Obj:
    moves = handle.fields.get("moves")
    return moves if isinstance(moves, Obj) else Obj(None, {})


def _handle_ends(spec: ChartSpec, handle: Obj) -> tuple[float, float]:
    """The two ends a handle moves between, in its axis's own units."""
    moves = _handle_move(handle).fields
    return _handle_place(spec, moves.get("min")), _handle_place(spec, moves.get("max"))


def _handle_rest(spec: ChartSpec, moves: Obj) -> float:
    return _handle_place(spec, moves.fields.get("at" if moves.tag == "EventMarker" else "value"))


def _on_logarithm(scale: Mapping[str, object] | None) -> bool:
    return scale is not None and scale.get("$type") == "Log10"


def _place_problem(spec: ChartSpec) -> str | None:
    """Why the chart has nothing a handle could move along."""
    words = {
        "BoxPlot": "box plot",
        "RangeBar": "range bar",
        "Sankey": "flow diagram",
        "Choropleth": "map",
        "Fan": "fan",
        "NestedFunnel": "funnel",
        "Dumbbell": "dumbbell",
        "Waterfall": "waterfall",
        "Slope": "slope chart",
        "CorrespondenceMap": "correspondence map",
    }
    if spec.kind in MARK_KINDS | PROMOTED_KINDS or spec.kind in ("Pie", "Donut", "Heatmap"):
        return f"has nothing to move on a {words.get(spec.kind, spec.kind.lower())}"
    if spec.facet_field is not None:
        return "cannot move on a faceted chart, which has an axis in every panel"
    return None


def _move_problem(spec: ChartSpec, index: int) -> str | None:
    """Why the chart has not got what the handle moves."""
    moves = _handle_move(spec.handles[index])
    least, _ = _handle_ends(spec, spec.handles[index])
    below = "moves down to zero or below, which a logarithmic axis has no place for"
    if moves.tag == "ReferenceLine":
        return below if _on_logarithm(spec.y_scale) and least <= 0.0 else None
    if moves.tag == "ReferenceLineX":
        return None if _handle_number_axis(spec) else "moves a line along a numeric x axis, which this chart has not"
    if moves.tag == "EventMarker":
        return (
            None
            if _handle_time_axis(spec)
            else "moves a marker along an x axis of dates or instants, which this chart has not"
        )
    if spec.kind == "Histogram":
        return "moves a histogram's bar, whose value belongs to its bin"
    column, x = moves.fields.get("series"), moves.fields.get("x")
    stated = next((s for s in spec.series or () if s.field == column), None)
    known = [s.field for s in spec.series] if spec.series is not None else list(spec.y_fields)
    derived = spec.series is None and not spec.y_fields
    if not derived and column not in known:
        return f"moves a point of '{column}', which is no series of the chart"
    if stated is not None:
        secondary = stated.axis == "Secondary"
        mark = stated.kind or (
            "Bar" if spec.kind in ("Bar", "Histogram") else "Area" if spec.kind == "Area" else "Line"
        )
        part = (mark != "Line" and (spec.stacked or stated.stack_group is not None)) or (
            spec.normalized and not secondary
        )
    else:
        secondary = False
        part = spec.stacked and spec.kind in ("Bar", "Area")
    if part:
        return f"moves a point of '{column}', which is drawn as a part of a stack"
    if _on_logarithm(spec.y2_scale if secondary else spec.y_scale) and least <= 0.0:
        return below
    for i, other in enumerate(spec.handles[:index]):
        held = _handle_move(other)
        if held.tag == "Point" and (held.fields.get("series"), held.fields.get("x")) == (column, x):
            return f"moves the point handles[{i}] moves"
    return None


def _ends_problem(spec: ChartSpec, handle: Obj) -> str | None:
    least, most = _handle_ends(spec, handle)
    moves = _handle_move(handle)
    if not least < most:
        return "moves between two ends that are not in order; min must be below max"
    if moves.tag != "Point" and not least <= _handle_rest(spec, moves) <= most:
        return "rests outside the two ends it moves between"
    return None


def _held_problem(spec: ChartSpec, index: int) -> str | None:
    """Why the handle's value has nowhere to be held."""
    handle = spec.handles[index]
    label, step = _literal_text_of(handle.fields.get("label")), handle.fields.get("step")
    key = handle.fields.get("stateKey")
    key = key if isinstance(key, str) else ""
    if label is not None and not label.strip():
        return "has an empty label, which is the name a reader is told"
    if not key.strip():
        return "declares an empty stateKey; name the State key its value is held under"
    if key.startswith("host."):
        return (
            f"declares stateKey '{key}'; a key under 'host.' is the host's own, so a reader's gesture would be refused"
        )
    if key in (spec.viewport_state_key, spec.brush_state_key):
        return f"holds its value under '{key}', where the chart holds a stretch of its x axis"
    if isinstance(step, (int, float)):
        if not 0.0 < step < math.inf:
            return "declares a step that is not above zero"
        if _handle_move(handle).tag == "EventMarker" and spec.x_scale == "Temporal" and step != math.floor(step):
            return "declares a step that is not a whole number of days"
    for i, other in enumerate(spec.handles[:index]):
        if other.fields.get("stateKey") == key:
            return f"holds its value under '{key}', as handles[{i}] does; give each its own key"
    return None


def handle_problem(spec: ChartSpec, index: int) -> str | None:
    """Why the chart's ``index``th handle cannot be dragged, in words that follow
    ``handles[n]``, or ``None`` where it can. The validator refuses what this names
    (FUARAN217) and the lowering draws no handle for it, so the two agree."""
    return (
        _place_problem(spec)
        or _move_problem(spec, index)
        or _ends_problem(spec, spec.handles[index])
        or _held_problem(spec, index)
    )


def scale_problem(scale: Obj, least: float | None, axis: str) -> str | None:
    """Why a place on a drawing handle's scale cannot be turned back into a value
    (FUARAN216), or ``None`` where it can."""
    kind = scale.fields.get("kind")
    kind = kind if isinstance(kind, Obj) else Obj(None, {})

    def has_place_for(v: object) -> bool:
        number = isinstance(v, (int, float)) and math.isfinite(v)
        return number and (kind.tag != "Log10" or float(v) > 0.0)  # type: ignore[arg-type]

    start, end = scale.fields.get("placeFrom"), scale.fields.get("placeTo")
    first, last = scale.fields.get("valueFrom"), scale.fields.get("valueTo")
    invertible = (
        (kind.tag != "SymLog" or 0.0 < _linear_threshold(kind.fields) < math.inf)
        and has_place_for(first)
        and has_place_for(last)
        and all(isinstance(at, (int, float)) and math.isfinite(at) for at in (start, end))
        and start != end
    )
    if invertible:
        place = _place_on({"$type": kind.tag, **kind.fields})
        invertible = place(float(first)) != place(float(last))  # type: ignore[arg-type]
    if not invertible:
        return "it needs two different values, each of which it can place, at two different places"
    if least is not None and not has_place_for(least):
        return f"it has no place for the lower of its {axis}Bounds"
    return None


def _line_handles(spec: ChartSpec) -> list[Obj]:
    """A chart's handles that move a line of their own."""
    return [h for i, h in enumerate(spec.handles) if _handle_move(h).tag != "Point" and handle_problem(spec, i) is None]


def _with_handle_lines(spec: ChartSpec) -> ChartSpec:
    """A chart's handles that move a line of their own, as the annotations that draw it, each
    at rest. The line then has every rule an annotation has."""
    lines: list[Obj] = []
    for handle in _line_handles(spec):
        moves = _handle_move(handle)
        label = handle.fields.get("label")
        if moves.tag == "EventMarker":
            lines.append(Obj("EventMarker", {"at": Obj("Date", {"iso": moves.fields["at"]}), "label": label}))
        else:
            lines.append(Obj(moves.tag, {"label": label, "value": moves.fields["value"]}))
    return dataclasses.replace(spec, annotations=[*(spec.annotations or ()), *lines]) if lines else spec


@dataclass(frozen=True, slots=True)
class _DrawnHandle:
    """A chart's handle found on the data it moves."""

    #: Its place in ``ChartSpec.handles``.
    index: int
    handle: Obj
    moves: Obj
    #: The series and the row of the value it moves; ``None`` for a line of its own.
    point: tuple[int, int] | None
    #: Its two ends and where it rests between them, in its axis's own units.
    ends: tuple[float, float]
    rest: float

    @property
    def on_x(self) -> bool:
        return self.moves.tag in ("ReferenceLineX", "EventMarker")


def _drawn_handles(
    spec: ChartSpec,
    plotted: Sequence[_PlottedSeries],
    source: Sequence[Mapping[str, object]],
    drawn_rows: Sequence[Mapping[str, object]],
    series: Sequence[list[float | None]],
) -> list[_DrawnHandle]:
    """Each handle on a value the chart draws. A row the data has not got, and one that is
    missing or withheld, has none, and widens nothing. Of several rows with the x a handle
    names it moves the FIRST in the ``source``, whatever order the chart draws them in: the
    row a click on the mark gives."""

    def value_at(moves: Obj) -> tuple[tuple[int, int], float] | None:
        x = str(moves.fields.get("x"))
        at = _time_place(spec, x) if _handle_time_axis(spec) else None
        for j, s in enumerate(plotted):
            if s.field != moves.fields.get("series"):
                continue
            for row in source:
                cell = _string_of(row, spec.x_field)
                if (cell == x) if at is None else (_time_place(spec, cell) == at):
                    i = next(i for i, r in enumerate(drawn_rows) if r is row)
                    v = series[j][i]
                    return None if v is None else ((j, i), v)
            return None
        return None

    drawn: list[_DrawnHandle] = []
    for index, handle in enumerate(spec.handles):
        if handle_problem(spec, index) is not None:
            continue
        moves = _handle_move(handle)
        point: tuple[int, int] | None = None
        if moves.tag == "Point":
            found = value_at(moves)
            if found is None:
                continue
            point, rest = found
        else:
            rest = _handle_rest(spec, moves)
        least, most = _handle_ends(spec, handle)
        drawn.append(_DrawnHandle(index, handle, moves, point, (least, most), min(most, max(least, rest))))
    return drawn


def _sort_applies(spec: ChartSpec) -> tuple[str, str] | None:
    """The chart's ``sort_by`` when it is read: a Bar, Line, Area or Pie whose x is
    not temporal (a temporal axis places each row at its date), a BoxPlot or a RangeBar."""
    if spec.kind in ("BoxPlot", "RangeBar"):
        return spec.sort_by
    if _is_time_scale(spec) or spec.kind not in ("Bar", "Line", "Area", "Pie", "Donut"):
        return None
    return spec.sort_by


def _horizontal_applies(spec: ChartSpec) -> bool:
    """Phase 2843 (D86) — whether a HORIZONTAL frame is drawn: a ``Bar`` declaring
    ``"Horizontal"`` over a category axis. A temporal Bar is drawn vertical, as is a
    stated list that is not all bars on one axis (Phase 3126)."""
    return (
        spec.kind == "Bar"
        and spec.orientation == "Horizontal"
        and not _is_time_scale(spec)
        and all(s.kind in (None, "Bar") and s.axis != "Secondary" for s in spec.series or ())
    )


def _facet_applies(spec: ChartSpec) -> str | None:
    """Phase 2843 (D86) — the facet column, where the kind draws a facet grid."""
    return spec.facet_field if spec.kind in ("Bar", "Line", "Area", "Scatter") else None


def _facet_keys_of(field_name: str, rows: Sequence[Mapping[str, object]]) -> list[str]:
    """Phase 2843 (D86) — the facet keys: each row's facet cell read as a category,
    distinct, in first-appearance order."""
    return list(dict.fromkeys(_string_of(r, field_name) for r in rows))


#: Phase 2843 (D86) — the most facet panels one chart draws: the reference host's
#: ``ChartLimits.defaults.MaxFacets``. A chart past it is refused, never truncated.
MAX_FACETS = 12


def _sorted_rows(spec: ChartSpec, rows: list[Mapping[str, object]]) -> list[Mapping[str, object]]:
    """Phase 2654 (D39) — the rows in the declared ``sort_by`` order: by the row's
    PRESENT numeric value in the sort column; rows whose key is missing, and every
    WITHHELD row, follow in source order. Stable, so equal keys keep their source
    order (``reverse=True`` keeps it too)."""
    sort = _sort_applies(spec)
    if sort is None:
        return rows
    sort_field, direction = sort
    present: list[tuple[float, Mapping[str, object]]] = []
    missing: list[Mapping[str, object]] = []
    for r in rows:
        k = None if _is_withheld_row(spec.withheld_field, r) else _present_value_of(r, sort_field)
        if k is None:
            missing.append(r)
        else:
            present.append((k, r))
    ordered = sorted(present, key=lambda p: p[0], reverse=direction == "desc")
    return [r for _, r in ordered] + missing


def _label_right_of(xs: Sequence[float], plot_x1: float) -> list[float]:
    """For vertical lines at ``xs``, the x each one's label must not reach: its successor in
    ``(x, index)`` order, or the plot's right edge for the last. One rule for the event markers
    and the x reference lines (Phase 2654)."""
    right = [plot_x1] * len(xs)
    order = sorted(range(len(xs)), key=lambda i: (xs[i], i))
    for r in range(len(order) - 1):
        right[order[r]] = xs[order[r + 1]]
    return right


def _interval_end(iv: tuple[float, float] | None, k: int) -> float:
    """One end of a present interval (``k`` 0 low, 1 high); a band reads only runs of
    present intervals, so ``None`` never reaches here."""
    return math.nan if iv is None else iv[k]


def _path_key(path_keys: Sequence[float | None], i: int) -> float:
    key = path_keys[i]
    return math.nan if key is None else key


def _path_vertex(
    path_order: Sequence[int], values: Sequence[float | None], x_values: Sequence[float]
) -> Callable[[int], bool]:
    """Whether the ``k``-th row along a path is a vertex: its x and its y present."""

    def vertex(k: int) -> bool:
        i = path_order[k]
        return not math.isnan(x_values[i]) and values[i] is not None

    return vertex


def _withheld_style() -> Obj:
    """Phase 2809 — the WITHHELD placeholder's paint: no fill, outlined in the
    axis's own ink at the axis's opacity, never a series colour."""
    ink = _style_stroke_ink(_AXIS_OPACITY, 1.0)
    return Obj(ink.tag, {**ink.fields, "fill": _static("none")})


def _withheld_tip(style: Obj, series_field: str, category_key: str) -> Obj:
    """Phase 2809 — "Series · Category · withheld", with no number."""
    return _with_tip(style, f"{series_field}{_TIP_SEPARATOR}{category_key}{_TIP_SEPARATOR}{_WITHHELD_WORD}")


def _withheld_clause(k: int) -> list[str]:
    """Phase 2809 (D38) — the summary clause that counts ``k`` withheld values: none
    when nothing is withheld, so a chart with no withheld value gains no clause.
    Phase 2810 — shared by the series arms and the Heatmap arm (one value a cell)."""
    if k == 0:
        return []
    return [f"1 value {_WITHHELD_WORD}"] if k == 1 else [f"{k} values {_WITHHELD_WORD}"]


def _fact_of(fact_field: str | None, row: Mapping[str, object]) -> str | None:
    """Phase 3126 (D90) — the fact a row's mark was drawn from: its cell in ``fact_field`` as
    text, and none where that is empty."""
    return (_string_of(row, fact_field) or None) if fact_field is not None else None


def _nan_if_none(v: float | None) -> float:
    return math.nan if v is None else v


def _string_of(row: Mapping[str, object], field_name: str) -> str:
    v = _row_get(row, field_name)
    if isinstance(v, str):
        return v
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return _format_num(float(v))
    if v is None:
        return ""
    return str(v)


def _capitalise(s: str) -> str:
    if len(s) == 0:
        return s
    return s[0].upper() + s[1:]


# ─── A chart's series, stated one by one (Phase 3126, D90, WIRE_FORMAT §3.6.47) ─
#
# A chart names its series in ``y_fields`` or states them in ``series``. The
# lowering reads one form: ``_settled_spec`` settles a stated list once, on the way
# in, and ``_plotted_series`` gives every chart's series as the same records, a
# ``y_fields`` column being a series with nothing else said about it. No stage after
# them asks which of the two the author wrote.

_FORECAST_DASH = (6.0, 6.0)  # a forecast line: lengths of ink and of gap (``ChartStyle.ForecastDash``)
#: The opacity of a forecast bar, and the share of an area's own fill opacity a
#: forecast area takes (``ChartStyle.ForecastOpacity``). No stroke is added.
_FORECAST_OPACITY = 0.5
#: The opacity of a comparison mark, on the same terms, its line included
#: (``ChartStyle.ComparisonOpacity``).
_COMPARISON_OPACITY = 0.5


@dataclass(frozen=True, slots=True)
class _PlottedSeries:
    """One series as every stage reads it."""

    field: str
    #: The author's label, where there is one.
    label: Value | None
    #: The series in words: its label where that is literal text, else its column,
    #: then its role and its axis where either needs saying. What the tip, the
    #: summary, the data table and the legend call it.
    words: str
    #: What ``words`` says after the name: `` (forecast, right axis)``, or nothing.
    qualifier: str
    kind: str
    secondary: bool
    role: str
    stacked: bool
    stack_group: str | None
    interval: tuple[str, str] | None
    fact_field: str | None

    @property
    def role_opacity(self) -> float | None:
        return {"Forecast": _FORECAST_OPACITY, "Comparison": _COMPARISON_OPACITY}.get(self.role)

    def fill_style(self, colour: str) -> Obj:
        """A bar's paint, and a legend square's."""
        opacity = self.role_opacity
        return _style_fill(colour) if opacity is None else _style_fill_opacity(colour, opacity)

    def wash_style(self, colour: str) -> Obj:
        """An area's paint: its role takes its share of the opacity every area has."""
        opacity = self.role_opacity
        return _style_fill_opacity(colour, _AREA_FILL_OPACITY * (1.0 if opacity is None else opacity))

    def line_style(self, colour: str) -> Obj:
        """A line's stroke, and an area's edge: a forecast is dashed at full strength,
        a comparison is faint and whole."""
        stroke = _style_stroke(colour, 2.0)
        if self.role == "Forecast":
            return Obj(stroke.tag, {**stroke.fields, "strokeDash": Arr(list(_FORECAST_DASH))})
        if self.role == "Comparison":
            return Obj(stroke.tag, {**stroke.fields, "opacity": _static(_COMPARISON_OPACITY)})
        return stroke


def _draws_series(spec: ChartSpec) -> bool:
    """Whether a kind draws bars, lines or areas, the marks a series may choose from."""
    return spec.kind in ("Bar", "Line", "Area")


def _stated_marks(spec: ChartSpec) -> list[tuple[str, str, bool]]:
    """A Bar's, a Line's or an Area's series as ``(column, mark, on the right axis)``."""
    if not _draws_series(spec):
        return []
    stated = spec.series if spec.series is not None else [ChartSeries(f) for f in spec.y_fields or ("",)]
    return [(s.field, s.kind or spec.kind, s.axis == "Secondary") for s in stated]


def zero_based(spec: ChartSpec, secondary: bool) -> tuple[str, str] | None:
    """What a value axis must start at zero for (Phase 3127, D91): the first series read
    against it that is a bar or an area, whose length or height IS its value, or the shares
    of a normalized chart. ``None`` where every mark on the axis is a line or a scatter
    point, so the axis may take any scale. The pair is the series' column, empty for one the
    chart does not name, and what it is."""
    if not _draws_series(spec):
        # A box and a span stand where their ends are and measure nothing from zero (Phase 3130).
        if spec.kind in ("Scatter", "BoxPlot", "RangeBar"):
            return None
        what = {
            "Pie": "a slice",
            "Donut": "a slice",
            "Heatmap": "a cell",
            "Treemap": "a tile",
            "Sankey": "a flow",
            "Choropleth": "a region",
        }
        return "", what.get(spec.kind, "a bar")
    if spec.normalized and not secondary:
        return "", "a share of a total"
    found = next(((f, mark) for f, mark, right in _stated_marks(spec) if right == secondary and mark != "Line"), None)
    return None if found is None else (found[0], "a bar" if found[1] == "Bar" else "an area")


def draws_lines(spec: ChartSpec) -> bool:
    """Whether a mark of the chart is a line or an area, which is what a curve, a marker and
    a name beside a line's end are drawn on."""
    return any(mark != "Bar" for _, mark, _ in _stated_marks(spec))


def only_lines(spec: ChartSpec) -> bool:
    """Whether EVERY mark of the chart is one, so that each series has a last point for its
    name to stand beside."""
    return draws_lines(spec) and all(mark != "Bar" for _, mark, _ in _stated_marks(spec))


def _applied_scale(spec: ChartSpec, scale: Mapping[str, object] | None, secondary: bool) -> Mapping[str, object] | None:
    if scale is None or scale.get("$type") == "IncludeZero" or zero_based(spec, secondary) is not None:
        return None
    if scale.get("$type") == "SymLog":
        threshold = scale.get("linearThreshold")
        if not isinstance(threshold, (int, float)) or not 0.0 < threshold < math.inf:
            return None
    # The one axis of values that may be of dates is a RangeBar's (Phase 3130, D95).
    if scale.get("$type") in ("Temporal", "Instant") and (spec.kind != "RangeBar" or secondary):
        return None
    return scale


def _settled_spec(spec: ChartSpec) -> ChartSpec:
    """:func:`_stated_series`, with Phase 3127's members (D91) kept only where they are
    drawn, and otherwise as if they had not been stated: a scale nothing on the axis can be
    read on (FUARAN212), a curve, markers or names at the ends where no mark is a line
    (FUARAN172), and a hole or a centre that is not one (FUARAN214). A RangeBar's axis fits
    its spans where it states no scale (Phase 3130, D95)."""
    spec = _stated_series(spec)
    lines = draws_lines(spec)
    donut, histogram = spec.kind == "Donut", spec.kind == "Histogram"
    ends = only_lines(spec) and spec.facet_field is None
    hole = spec.inner_radius
    return dataclasses.replace(
        spec,
        y_scale=_applied_scale(
            spec, {"$type": "FitData"} if spec.kind == "RangeBar" and spec.y_scale is None else spec.y_scale, False
        ),
        y2_scale=_applied_scale(spec, spec.y2_scale, True),
        curve=spec.curve if lines else None,
        markers=spec.markers and lines,
        legend_position=spec.legend_position if ends or spec.legend_position != "EndsWithSeries" else None,
        x_scale=None if histogram else spec.x_scale,
        inner_radius=hole if donut and hole is not None and 0.0 < hole < 1.0 else None,
        centre_label=spec.centre_label if donut else None,
        bin_end_field=spec.bin_end_field if histogram else None,
    )


def _stated_series(spec: ChartSpec) -> ChartSpec:
    """The chart with its stated series settled, and ``y_fields`` their columns: one
    series a column, and what the reference validator refuses by name neutralised
    rather than drawn in part. ``series`` is read on a Bar, Line or Area alone; the
    chart's own ``interval`` belongs to ``y_fields``; the right axis is drawn beside a
    left one and never in a facet grid."""
    if spec.kind == "Column":
        spec = dataclasses.replace(spec, kind="Bar")
    if spec.series is None:
        return spec
    if not _draws_series(spec):
        return dataclasses.replace(spec, series=None)
    firsts: dict[str, ChartSeries] = {}
    for s in spec.series:
        firsts.setdefault(s.field, s)
    series = tuple(firsts.values())
    if spec.facet_field is not None or all(s.axis == "Secondary" for s in series):
        series = tuple(dataclasses.replace(s, axis=None) for s in series)
    return dataclasses.replace(spec, y_fields=tuple(firsts), series=series, interval=None)


def _plotted_series(spec: ChartSpec) -> list[_PlottedSeries]:
    """The chart's series in the order it states them. On a Pie, a Scatter or a Heatmap
    the ``kind`` is not read."""
    own_interval = spec.interval if _interval_applies(spec) else None
    stated = spec.series if spec.series is not None else [ChartSeries(f, interval=own_interval) for f in spec.y_fields]
    out: list[_PlottedSeries] = []
    for s in stated:
        kind = s.kind or {"Bar": "Bar", "Histogram": "Bar", "Area": "Area"}.get(spec.kind, "Line")
        role = s.role or "Actual"
        secondary = s.axis == "Secondary"
        stacked = kind != "Line" and _draws_series(spec) and (spec.stacked or s.stack_group is not None)
        said = ([] if role == "Actual" else [role.lower()]) + (["right axis"] if secondary else [])
        qualifier = f" ({', '.join(said)})" if said else ""
        out.append(
            _PlottedSeries(
                field=s.field,
                label=s.label,
                words=((_literal_text_of(s.label) if s.label is not None else None) or s.field) + qualifier,
                qualifier=qualifier,
                kind=kind,
                secondary=secondary,
                role=role,
                stacked=stacked,
                stack_group=s.stack_group,
                # A stacked mark ends at a running sum, so an interval of the series' own
                # value would be drawn away from it.
                interval=None if spec.series is not None and stacked else s.interval,
                fact_field=s.fact_field or spec.fact_field,
            )
        )
    return out


def _normalized_applies(spec: ChartSpec, plotted: Sequence[_PlottedSeries]) -> bool:
    """Whether the left axis measures SHARES: ``normalized`` on a chart whose every
    left-axis series is stacked, with nothing stacked on the right. Anywhere else the
    chart is drawn as if the member were absent."""
    return (
        spec.normalized and _draws_series(spec) and len(plotted) > 0 and all(s.stacked != s.secondary for s in plotted)
    )


def _negative_shares(spec: ChartSpec, rows: Sequence[Mapping[str, object]]) -> int:
    """How many released, stacked values of a chart of shares are below zero: a share of
    a total is read off values that add up to it, so a chart holding one is refused,
    never drawn."""
    plotted = _plotted_series(spec)
    if not _normalized_applies(spec, plotted):
        return 0
    released = [r for r in rows if not _is_withheld_row(spec.withheld_field, r)]
    return sum((_present_value_of(r, s.field) or 0.0) < 0.0 for s in plotted if s.stacked for r in released)


# ── The accessible summary (Phase 921) ───────────────────────────────────────
#
# NORMATIVE CROSS-HOST SPEC, ported verbatim from the F# reference and pinned by
# the ``chart-lowering/*`` goldens; ``docs/CHARTS-DRAWING-PRIMITIVE-DESIGN.md``
# §4i carries the language-neutral statement.
#
# The drawing root is ``role="img"``, which presents the chart as ONE graphic and
# does not traverse into it — so the per-mark ``<title>``s are never announced.
# Operator decision 2026-08-18: the root keeps that role, and the lowering
# generates a deterministic summary as the drawing's ``description``, which the
# SVG builder wires to the root's ``aria-label``. The title is NOT part of it:
# it is a text source whose bound/i18n arms resolve only at render time, so the
# builder composes it in front instead.

#: The clause separator + terminator. Periods, not commas: a screen reader pauses
#: at a sentence boundary.
_SUMMARY_CLAUSE_SEPARATOR = ". "

#: At most this many series are NAMED before the summary folds the rest into a
#: count — a legibility bound, not a technical one.
_SUMMARY_MAX_SERIES_NAMED = 4

#: At most this many ANNOTATIONS are named in one annotation clause (Phase 1494)
#: before that clause folds the rest into a count — the same legibility bound
#: ``_SUMMARY_MAX_SERIES_NAMED`` states, over a different list. A SEPARATE
#: constant because the two lists are different things: a chart carrying twenty
#: markers and four series is an ordinary chart, and a future decision to fold
#: one list sooner must not silently move the other.
_SUMMARY_MAX_ANNOTATIONS_NAMED = 4

#: The per-NAME character cap (a series field, a category label) — untrusted
#: strings straight off the data feed.
_SUMMARY_MAX_NAME_CHARS = 32

#: The whole summary's character cap.
_SUMMARY_MAX_CHARS = 320


def _clamp_text(max_chars: int, s: str) -> str:
    """Truncate to at most ``max_chars``, marking the cut with the ellipsis.

    The cap counts UTF-16 code units, which is what the F#/TypeScript hosts
    count natively — so a non-BMP character costs two here as it does there, and
    the cut lands in the same place on every host. A cut never splits a surrogate
    pair.
    """
    units = s.encode("utf-16-le")
    if len(units) <= max_chars * 2:
        return s
    cut = max_chars - 1
    prev = int.from_bytes(units[(cut - 1) * 2 : cut * 2], "little")
    if cut > 0 and 0xD800 <= prev <= 0xDBFF:
        cut -= 1
    return units[: cut * 2].decode("utf-16-le") + _ELLIPSIS


def _summary_kind_words(kind: str, normalized: bool, plotted: Sequence[_PlottedSeries]) -> str:
    """The chart's kind in words. Stacking earns a word only on the marks whose geometry
    it changes — the same rule the lowering itself applies.

    Phase 3126 — a chart whose series are of more than one kind names each, in the order
    they are painted, and a stack of shares says so."""
    own = {
        "Histogram": "Histogram",
        "BoxPlot": "Box plot",
        "RangeBar": "Range bar chart",
        "Treemap": "Treemap",
        "Sankey": "Flow diagram",
        "Choropleth": "Region map",
    }
    if kind in own:
        return own[kind]
    marks: list[str] = []
    if kind in ("Bar", "Line", "Area"):
        for mark in ("Area", "Bar", "Line"):
            drawn = [s for s in plotted if s.kind == mark]
            if drawn:
                stack = ("100% stacked " if normalized else "stacked ") if any(s.stacked for s in drawn) else ""
                marks.append(stack + mark.lower())
    if not marks:
        return f"{kind} chart"
    if len(marks) == 1:
        return f"{_capitalise(marks[0])} chart"
    return f"Combined {', '.join(marks[:-1])} and {marks[-1]} chart"


def _scale_clauses(axis: str, scale: Mapping[str, object] | None) -> list[str]:
    """What a summary says of an axis scaled any other way than from zero (Phase 3127, D91). An
    axis of dates says so in every value read off it."""
    match None if scale is None else scale.get("$type"):
        case "FitData":
            return [f"{axis} does not start at zero"]
        case "Log10":
            return [f"{axis} is logarithmic"]
        case "SymLog" if scale is not None:
            within = _format_num(_linear_threshold(scale))
            return [f"{axis} is symmetric logarithmic, linear within {within} of zero"]
    return []


def _summary_of(clauses: Sequence[str]) -> str:
    """A summary: its clauses in order, bounded."""
    return _clamp_text(_SUMMARY_MAX_CHARS, _SUMMARY_CLAUSE_SEPARATOR.join(clauses) + ".")


# ── The lowering ─────────────────────────────────────────────────────────────


# ── The Heatmap arm (Phase 2655) ─────────────────────────────────────────────
#
# NORMATIVE CROSS-HOST SPEC (WIRE_FORMAT §3.6.35), reproduced byte-for-byte from
# the reference host's ``lowerHeatmap``: the ``chart-lowering/heatmap/``
# subfamily pins it.
#
# A heatmap is a CELL GRID, not a series chart: the columns are the distinct
# ``x_field`` keys and the rows the distinct keys of the ROW field
# (``y_fields[0]``), both in first-appearance order; a cell's value is the VALUE
# field (``y_fields[1]``) of the first row carrying that pair. A pair no row
# carries — or a row whose value cell is empty, text or non-finite — is ABSENT
# and draws the surface (``fill: none`` under a gridline-weight outline), never a
# zero. A WITHHELD cell (Phase 2810, WIRE_FORMAT §3.6.36 rule 8) — a pair whose
# first row is withheld — is drawn apart from an absent one: the withheld
# placeholder's paint over the cell, with the cell's mark and the readout
# ``row · x · withheld``; its value is never read. Any withheld cell adds the key
# under the ramp and the summary's withheld clause.
#
# The colour is a BIN: the declared scale maps a value to a fraction and the
# fraction to one ramp stop by ``floor(t · n)``, clamped to the last stop —
# plain IEEE arithmetic in a fixed order, so every host picks the same stop.

_SEQUENTIAL_RAMP: tuple[str, ...] = ("#e8f2f7", "#bcdae8", "#8ec2da", "#5caacb", "#2c92b9")
_DIVERGING_RAMP: tuple[str, ...] = ("#2c92b9", "#7ab2cc", "#b9d2df", "#f2f2f0", "#ddcbb2", "#c9a26c", "#b47803")
_RAMP_LABEL_INK = "#1a1a19"
_HEATMAP_CELL_GAP = 2.0
_GRID_STROKE_WIDTH = 1.0
# The reference host's Phase-790 point budget, applied to the cell grid.
MAX_HEATMAP_CELLS = 10_000


def _bound_or(declared: object, fallback: float) -> float:
    """A declared bound, or the data's own when it is absent or non-finite."""
    if isinstance(declared, (int, float)) and not isinstance(declared, bool):
        f = float(declared)
        if not (math.isnan(f) or math.isinf(f)):
            return f
    return fallback


def _clamp_bin(n: int, x: float) -> int:
    return 0 if n == 0 else max(0, min(n - 1, math.floor(x)))


@dataclass(frozen=True, slots=True)
class _ColourScale:
    """A declared scale, settled over the values it colours, a heatmap's or a map's: the ramp,
    the bin of a value, and the ends and midpoint the key states."""

    ramp: tuple[str, ...]
    bin_of: Callable[[float], int]
    low: float
    high: float
    midpoint: float | None


def _colour_scale(scale: Mapping[str, object] | None, values: list[float]) -> _ColourScale:
    data_min = min(values) if values else 0.0
    data_max = max(values) if values else 0.0
    if scale is not None and scale.get("$type") == "Diverging":
        ramp = _DIVERGING_RAMP
        n = len(ramp)
        m = _bound_or(scale.get("midpoint"), 0.0)
        lo = _bound_or(scale.get("min"), data_min)
        hi = _bound_or(scale.get("max"), data_max)
        e = max(m - lo, hi - m)

        def div_bin(v: float) -> int:
            t = max(-1.0, min(1.0, (v - m) / e)) if e > 0.0 else 0.0
            return _clamp_bin(n, (t + 1.0) / 2.0 * n)

        return _ColourScale(ramp, div_bin, m - e if e > 0.0 else m, m + e if e > 0.0 else m, m)
    ramp = _SEQUENTIAL_RAMP
    n = len(ramp)
    lo = _bound_or(scale.get("min"), data_min) if scale is not None else data_min
    hi = _bound_or(scale.get("max"), data_max) if scale is not None else data_max

    def seq_bin(v: float) -> int:
        t = max(0.0, min(1.0, (v - lo) / (hi - lo))) if hi > lo else 0.0
        return _clamp_bin(n, t * n)

    return _ColourScale(ramp, seq_bin, lo, hi, None)


# ─── The column a colour scale is keyed in ───────────────────────────────────


@dataclass(frozen=True, slots=True)
class _RampKey:
    """What a scale's column says beside its ramp's ends (Phase 2810; a list since Phase 3131,
    D96): the word for a look that is no bin, and its swatch, by its left edge and middle."""

    word: str
    swatch: Callable[[float, float], list[Value]]


def _ramp_words(scale: _ColourScale, value_text: Callable[[float], str]) -> list[str]:
    if not scale.ramp:
        return []
    middle = [] if scale.midpoint is None else [value_text(scale.midpoint)]
    return [value_text(scale.high), *middle, value_text(scale.low)]


def _ramp_reserve(words: Sequence[str]) -> float:
    """How far to the right of the plot's edge the column reaches."""
    widest = max((_text_width(_TICK_FONT_SIZE, word) for word in words), default=0.0)
    return _LEGEND_COLUMN_GAP + _LEGEND_LABEL_OFFSET_X + widest


#: How far below its top a key's line stands from the next one's.
_RAMP_KEY_LINE = _text_line_height(_TICK_FONT_SIZE, _TEXT_LINE_HEIGHT_FACTOR)

#: Where the first key stands below the ramp's foot.
_RAMP_KEY_DROP = _CATEGORY_LABEL_OFFSET_Y - _TICK_LABEL_BASELINE_DY


def _ramp_column(  # noqa: PLR0913
    scale: _ColourScale,
    value_text: Callable[[float], str],
    keys: Sequence[_RampKey],
    plot_x1: float,
    y0: float,
    y1: float,
) -> list[Value]:
    """The column beside a plot whose right edge is ``plot_x1``: one swatch a stop with the
    highest bin on top, the scale's ends and midpoint beside it, and the keys below."""
    swatch_x = _r2(plot_x1 + _LEGEND_COLUMN_GAP)
    label_x = _r2(plot_x1 + _LEGEND_COLUMN_GAP + _LEGEND_LABEL_OFFSET_X)

    def label_at(y: float, text: str) -> Obj:
        style = _text_style(_LABEL_OPACITY, "Start", _TICK_FONT_SIZE, "Normal")
        return _label(label_x, _r2(y + _TICK_LABEL_BASELINE_DY), _literal(text), style)

    shapes: list[Value] = []
    if scale.ramp:
        stops = len(scale.ramp)
        stop_h = (y1 - y0) / stops
        for k, fill in enumerate(scale.ramp):
            top = _r2(y0 + stop_h * (stops - 1 - k))
            shapes.append(_rectangle(swatch_x, top, _LEGEND_SWATCH_SIZE, _r2(stop_h), None, _style_fill(fill)))
        shapes.append(label_at(y0, value_text(scale.high)))
        if scale.midpoint is not None:
            shapes.append(label_at((y0 + y1) / 2.0, value_text(scale.midpoint)))
        shapes.append(label_at(y1, value_text(scale.low)))
    for k, key in enumerate(keys):
        y = y1 + _RAMP_KEY_DROP + _RAMP_KEY_LINE * k
        shapes += [*key.swatch(swatch_x, y), label_at(y, key.word)]
    return shapes


def _square_swatch(look: Obj, x: float, y: float) -> Value:
    """A key's swatch as a square in a look of its own."""
    return _rectangle(x, _r2(y - _LEGEND_SWATCH_SIZE / 2.0), _LEGEND_SWATCH_SIZE, _LEGEND_SWATCH_SIZE, None, look)


# ─── The layout diagnostics (Phase 3124) ─────────────────────────────────────
#
# WIRE_FORMAT §3.6.46: each metric's formula, unit and rounding, and each
# threshold, reproduced from the reference host. The diagnostics OBSERVE: no mark
# moves for them, and none is computed unless :func:`try_lower_with_diagnostics`
# asks. A lowering hands back its drawing and a closure over the stage records it
# already holds, so the two are one pass and :func:`lower` runs no part of this.

#: The share of the canvas below which a plot is reported as starved.
_MINIMUM_PLOT_AREA_FRACTION = 0.2

#: The degree of overplotting above which a scatter's marks are reported.
_MAXIMUM_OVERPLOT_RATIO = 0.25


@dataclass(frozen=True, slots=True)
class ChartLayoutFinding:
    """One breached threshold of a chart's layout: what a caller repairs from."""

    #: The stable code naming what was breached, e.g. ``x-labels-vertical``.
    code: str
    threshold: float
    value: float


@dataclass(frozen=True, slots=True)
class ChartLayoutDiagnostics:
    """What a chart's lowering measured of its own legibility."""

    #: Every breached threshold, in a fixed order; empty for a clean chart.
    findings: tuple[ChartLayoutFinding, ...]
    #: Legend entries below the canvas's bottom edge, where they are clipped.
    hidden_legend_entries: int
    #: Whether a declared top or bottom legend did not fit its band and is drawn
    #: as the right-hand column instead.
    legend_band_overflowed: bool
    #: Where the legend is drawn; ``None`` (the word) when there is none.
    legend_placement: str
    #: The share of a scatter's marks drawn in a square another mark already holds.
    overplot_ratio: float
    #: The plot rectangle's share of the canvas.
    plot_area_fraction: float
    #: Declared annotation labels that did not fit and are not drawn.
    suppressed_annotation_labels: int
    #: Declared data labels that did not fit and are not drawn.
    suppressed_data_labels: int
    #: Category labels drawn cut short.
    truncated_category_labels: int
    #: Legend labels drawn cut short.
    truncated_legend_labels: int
    #: Value and date tick labels drawn cut short.
    truncated_tick_labels: int
    #: The x labels' turn from horizontal, in degrees.
    x_label_degrees: float
    #: How the x labels are set: ``horizontal``, ``tilted``, ``vertical``, or
    #: ``none`` when none is drawn.
    x_label_rung: str
    #: The data's x positions to one drawn label, rounded up.
    x_label_stride: int

    def to_json(self) -> str:
        """The diagnostics as canonical JSON, identical on every host."""
        return encode_value(_wire_record(self))


@dataclass(frozen=True, slots=True)
class ChartRefusal:
    """Why a lowering refused: the stable code, the limit breached and the magnitude
    observed."""

    code: str
    limit: int
    observed: int

    def to_json(self) -> str:
        """The refusal as canonical JSON, identical on every host."""
        return encode_value(Obj(None, {"refusal": _wire_record(self)}))


@dataclass(frozen=True, slots=True)
class DiagnosedChart:
    """A chart lowered: the drawing :func:`lower` gives, and its diagnostics."""

    drawing: Obj
    diagnostics: ChartLayoutDiagnostics


@dataclass(frozen=True, slots=True)
class RefusedChart:
    """A chart the lowering refuses: the refusal drawing :func:`lower` gives, and
    the refusal. It has no layout to measure."""

    drawing: Obj
    refusal: ChartRefusal


def _wire_record(record: Any) -> Obj:
    """A record of this section as a wire object: its fields under their wire names."""
    members: dict[str, Value] = {}
    for f in dataclasses.fields(record):
        head, *rest = f.name.split("_")
        value = getattr(record, f.name)
        members[head + "".join(w.capitalize() for w in rest)] = (
            Arr([_wire_record(item) for item in value]) if isinstance(value, tuple) else value
        )
    return Obj(None, members)


@dataclass(frozen=True, slots=True)
class _LayoutMeasures:
    """What one lowering measured of its own picture, before any threshold."""

    #: The plot rectangle's area, in square canvas units.
    plot_units: float
    #: The turn of the x labels, or ``None`` when none is drawn.
    x_label_degrees: float | None = None
    x_label_stride: int = 0
    truncated_category_labels: int = 0
    truncated_tick_labels: int = 0
    truncated_legend_labels: int = 0
    suppressed_data_labels: int = 0
    suppressed_annotation_labels: int = 0
    legend_placement: str = "None"
    legend_band_overflow: tuple[float, float] | None = None
    hidden_legend_entries: int = 0
    scatter_marks: int = 0
    scatter_cells: int = 0
    #: Phase 3127 — the names a chart asked for at its lines' ends and has in the legend
    #: instead, because they did not all fit there.
    unplaced_series_labels: int = 0
    #: Phase 3131 — rows that name no region of a map.
    unmatched_rows: int = 0


@dataclass(frozen=True, slots=True)
class _Lowered:
    """A chart lowered: its drawing, and what the lowering measured, read only
    when asked."""

    drawing: Obj
    measure: Callable[[], _LayoutMeasures]


def _truncated_count(authored: Sequence[str], drawn: Sequence[str]) -> int:
    """How many labels are drawn as something other than their text."""
    return sum(a != d for a, d in zip(authored, drawn, strict=False))


def _plot_units(width: float, height: float) -> float:
    """The area of a plot rectangle; one squeezed past nothing has none."""
    return max(0.0, width) * max(0.0, height)


def _declared_data_labels(spec: ChartSpec, data: _SeriesData) -> int:
    """The data labels ``"Ends"`` declares for a series chart: a value per bar, a total per
    stack (none for a stack of shares, which ends at 100%), the last value of each line or
    area."""
    if spec.data_labels != "Ends" or not _draws_series(spec):
        return 0
    caps = sum(
        any(data.spans[j][i] is not None for j in members)
        for members in data.slots
        if not (data.normalized and data.plotted[members[0]].stacked)
        for i in range(data.n)
    )
    if data.n == 0:
        return caps
    return caps + sum(s.kind != "Bar" and data.spans[j][-1] is not None for j, s in enumerate(data.plotted))


def _declared_annotation_labels(data: _SeriesData, x_axis: _CategoryAxis) -> int:
    """The annotation labels a chart declares: one per labelled annotation that
    resolves to a place on it."""
    annotations: list[tuple[object, ...]] = [
        *data.reference_lines,
        *data.reference_lines_x,
        *data.value_bands,
        *x_axis.event_markers,
        *x_axis.x_bands,
    ]
    return sum(a[-1] is not None for a in annotations)


def _scatter_occupancy(shapes: Sequence[Value]) -> tuple[int, int]:
    """The scatter marks and the squares they occupy: the canvas is divided into
    squares one point across, and each mark is counted in the square its centre is
    in, so the cost is one step a mark."""
    side = 2.0 * _SCATTER_POINT_RADIUS
    centres = [
        (math.floor(_num(sh.fields["cx"]) / side), math.floor(_num(sh.fields["cy"]) / side))
        for sh in shapes
        if isinstance(sh, Obj) and sh.tag == "Circle"
    ]
    return len(centres), len(set(centres))


def _shared_measures(
    spec: ChartSpec,
    data: _SeriesData,
    x_axis: _CategoryAxis,
    frm: _Frame,
    legend_box: _LegendLayout,
    plot: _PlotArea,
    data_label_shapes: Sequence[Value],
    annotation_label_shapes: Sequence[Value],
) -> _LayoutMeasures:
    """The measures a vertical chart and a horizontal Bar share; each adds its axes."""
    hidden = 0
    if legend_box.legend_pos == "Right":
        hidden = sum(
            plot.plot_y0 + _LEGEND_ROW_PITCH_Y * j + _LEGEND_SWATCH_SIZE > frm.canvas.height
            for j in range(len(legend_box.legend_texts))
        )
    return _LayoutMeasures(
        truncated_legend_labels=_truncated_count([t for _, t in legend_box.legend_entries], legend_box.legend_texts),
        suppressed_data_labels=_declared_data_labels(spec, data) - len(data_label_shapes),
        suppressed_annotation_labels=_declared_annotation_labels(data, x_axis) - len(annotation_label_shapes),
        legend_placement=legend_box.legend_pos,
        legend_band_overflow=legend_box.band_overflow,
        hidden_legend_entries=hidden,
        plot_units=_plot_units(plot.plot_w, plot.plot_h),
    )


def _vertical_measures(
    spec: ChartSpec,
    data: _SeriesData,
    v_axis: _ValueAxis,
    x_axis: _CategoryAxis,
    frm: _Frame,
    legend_box: _LegendLayout,
    plot: _PlotArea,
    series_shapes: Sequence[Value],
    data_label_shapes: Sequence[Value],
    annotation_label_shapes: Sequence[Value],
) -> _LayoutMeasures:
    """What a chart in the vertical frame measured."""
    shared = _shared_measures(spec, data, x_axis, frm, legend_box, plot, data_label_shapes, annotation_label_shapes)
    # Polar: no axis is drawn, and its categories are its legend's entries.
    if data.is_pie:
        return shared
    value_ticks = _truncated_count(
        [v_axis.y_tick_text(t) for t in v_axis.ticks], [frm.y_tick_label_text(t) for t in v_axis.ticks]
    )
    right = v_axis.right
    if right is not None:
        value_ticks += _truncated_count(
            [right.y_tick_text(t) for t in right.ticks], [frm.y2_tick_label_text(t) for t in right.ticks]
        )
    if not x_axis.is_continuous_x:
        return dataclasses.replace(
            shared,
            x_label_degrees=None if data.n == 0 else plot.tilt_degrees,
            x_label_stride=min(1, data.n),
            truncated_category_labels=_truncated_count(data.categories, plot.x_label_texts),
            truncated_tick_labels=value_ticks,
        )
    # The ticks that carry a label: all of them, but where times are thinned.
    ticks = len(x_axis.x_ticks) if x_axis.x_clock is None else sum(t != "" for t in plot.x_label_texts)
    positions = len({x for x in x_axis.x_values if not math.isnan(x)})
    if ticks == 0:
        stride = 0
    else:
        stride = max(1, math.ceil(positions / ticks)) if x_axis.is_temporal else 1
    marks, cells = _scatter_occupancy(series_shapes) if spec.kind == "Scatter" else (0, 0)
    return dataclasses.replace(
        shared,
        x_label_degrees=None if ticks == 0 else plot.tilt_degrees,
        x_label_stride=stride,
        truncated_tick_labels=value_ticks + _truncated_count(plot.x_labels_authored, plot.x_label_texts),
        scatter_marks=marks,
        scatter_cells=cells,
    )


def _faceted_measures(legend: _LayoutMeasures, panels: Sequence[_LayoutMeasures]) -> _LayoutMeasures:
    """A facet grid's measures: the whole chart's legend, and its panels' worst
    label turn and stride with everything else added up."""
    return dataclasses.replace(
        legend,
        x_label_degrees=max((p.x_label_degrees for p in panels if p.x_label_degrees is not None), default=None),
        x_label_stride=max(p.x_label_stride for p in panels),
        truncated_category_labels=sum(p.truncated_category_labels for p in panels),
        truncated_tick_labels=sum(p.truncated_tick_labels for p in panels),
        suppressed_data_labels=sum(p.suppressed_data_labels for p in panels),
        suppressed_annotation_labels=sum(p.suppressed_annotation_labels for p in panels),
        plot_units=sum(p.plot_units for p in panels),
        scatter_marks=sum(p.scatter_marks for p in panels),
        scatter_cells=sum(p.scatter_cells for p in panels),
    )


def _r4(x: float) -> float:
    """Round to four decimals, half up: the rounding of the two ratios."""
    return math.floor(x * 10000.0 + 0.5) / 10000.0


def _diagnostics_of(m: _LayoutMeasures) -> ChartLayoutDiagnostics:
    """The diagnostics of a chart measured on the shipped canvas."""
    degrees = 0.0 if m.x_label_degrees is None else m.x_label_degrees
    plot_area_fraction = _r4(m.plot_units / (_W * _H))
    overplot_ratio = 0.0 if m.scatter_marks == 0 else _r4((m.scatter_marks - m.scatter_cells) / m.scatter_marks)

    findings: list[ChartLayoutFinding] = []

    def above(code: str, threshold: float, value: float) -> None:
        if value > threshold:
            findings.append(ChartLayoutFinding(code, threshold, value))

    above("x-labels-vertical", _LABEL_TILT_DEGREES, degrees)
    above("category-labels-truncated", 0, m.truncated_category_labels)
    above("tick-labels-truncated", 0, m.truncated_tick_labels)
    above("legend-labels-truncated", 0, m.truncated_legend_labels)
    above("data-labels-suppressed", 0, m.suppressed_data_labels)
    above("annotation-labels-suppressed", 0, m.suppressed_annotation_labels)
    if m.legend_band_overflow is not None:
        packed, available = m.legend_band_overflow
        findings.append(ChartLayoutFinding("legend-band-overflowed", _r2(available), _r2(packed)))
    above("legend-entries-hidden", 0, m.hidden_legend_entries)
    above("series-labels-unplaced", 0, m.unplaced_series_labels)
    if plot_area_fraction < _MINIMUM_PLOT_AREA_FRACTION:
        findings.append(ChartLayoutFinding("plot-area-starved", _MINIMUM_PLOT_AREA_FRACTION, plot_area_fraction))
    above("scatter-overplotted", _MAXIMUM_OVERPLOT_RATIO, overplot_ratio)
    above("rows-unmatched", 0, m.unmatched_rows)

    if m.x_label_degrees is None:
        rung = "none"
    elif degrees <= 0.0:
        rung = "horizontal"
    else:
        rung = "tilted" if degrees < _VERTICAL_TILT_DEGREES else "vertical"
    return ChartLayoutDiagnostics(
        findings=tuple(findings),
        hidden_legend_entries=m.hidden_legend_entries,
        legend_band_overflowed=m.legend_band_overflow is not None,
        legend_placement=m.legend_placement,
        overplot_ratio=overplot_ratio,
        plot_area_fraction=plot_area_fraction,
        suppressed_annotation_labels=m.suppressed_annotation_labels,
        suppressed_data_labels=m.suppressed_data_labels,
        truncated_category_labels=m.truncated_category_labels,
        truncated_legend_labels=m.truncated_legend_labels,
        truncated_tick_labels=m.truncated_tick_labels,
        x_label_degrees=degrees,
        x_label_rung=rung,
        x_label_stride=m.x_label_stride,
    )


_Refusal = tuple[ChartRefusal, str]
"""Why a chart is not drawn: the finding as data, and its words to follow "Chart not
rendered: "."""


def _on_canvas(
    title: Value | None,
    summary: str | None,
    shapes: list[Value],
    canvas: _Canvas | None = None,
    handles: list[Value] | None = None,
) -> Obj:
    """A chart's drawing: ``shapes`` on the canvas, in the order they are painted, under the
    chart's title and with ``summary`` as its description."""
    canvas = canvas or _DEFAULT_CANVAS
    kind_fields: dict[str, Value] = {
        "viewBox": Obj(None, {"minX": 0.0, "minY": 0.0, "width": canvas.width, "height": canvas.height}),
        "shapes": Arr(shapes),
        "style": Obj(None, {}),
    }
    if title is not None:
        kind_fields["title"] = title
    if summary is not None:
        kind_fields["description"] = _literal(summary)
    if handles:
        kind_fields["handles"] = Arr(handles)
    return Obj("Drawing", kind_fields)


def _refusal_shapes(title: Value | None, words: str) -> list[Value]:
    """A refused chart's marks (Phase 3127, D91): its title, and under it the words of the
    refusal in the text ink, wrapped to the canvas. A refusal drawn as an empty box says
    nothing to a reader who can see it."""
    x = _r2(_MARGIN_RIGHT)
    line_height = _text_line_height(_TICK_FONT_SIZE, _TEXT_LINE_HEIGHT_FACTOR)
    below = 0.0 if title is None else _TITLE_BASELINE_Y
    lines = _wrap_to_width(_TICK_FONT_SIZE, _W - 2.0 * _MARGIN_RIGHT, words)
    return [
        *([] if title is None else [_label(x, below, title, _text_style(None, "Start", _TITLE_FONT_SIZE, "Loud"))]),
        *(
            _label(
                x,
                _r2(below + line_height * float(i + 2)),
                _literal(text),
                _text_style(None, "Start", _TICK_FONT_SIZE, "Normal"),
            )
            for i, text in enumerate(lines)
        ),
    ]


def _refused(spec: ChartSpec, refused: _Refusal) -> RefusedChart:
    """The drawing a refused lowering produces: the canvas, the refusal in words, and the
    same words as the accessible description. Every host pins them, and ``refusal`` states
    the same numbers as data (Phase 3124)."""
    refusal, why = refused
    words = f"Chart not rendered: {why}"
    return RefusedChart(_on_canvas(spec.title, words, _refusal_shapes(spec.title, words)), refusal)


# ── What a series chart is refused for (Phase 3127, D91, WIRE_FORMAT §3.6.48) ─
#
# The reference host's admission, in its order. One reading, which the lowering draws in
# place of the chart and the data table is withheld by. A value left out without a word
# would be a gap that says nothing. A withheld value is neither read nor counted.


def _too_many_series(observed: int, limit: int) -> _Refusal:
    return ChartRefusal("too-many-series", limit, observed), f"{observed} series exceeds the limit of {limit}."


def _too_many_points(observed: int, limit: int) -> _Refusal:
    why = f"at least {observed} data points exceeds the limit of {limit} per series."
    return ChartRefusal("too-many-points", limit, observed), why


def _and_others(count: int) -> str:
    """`` (n such values)``, where there is more than the one named."""
    return "" if count == 1 else f" ({count} such values)"


BIN_PROBLEMS: Mapping[str, str] = {
    "unbounded": "has a bound that is not a number",
    "empty": "ends at or before its start",
    "out-of-order": "starts before the bin ahead of it",
    "overlapping": "overlaps the bin ahead of it",
    "unequal": "is not as wide as the first bin",
}
"""What can be wrong with a histogram's bin, and the words for it, to follow "bin 3". A bin
holds its start and not its end; the bins come in ascending order, do not overlap, and are
all one width, so a bar's height alone says how many a bin holds."""


def first_bin_problem(bins: Sequence[tuple[float | None, float | None]]) -> tuple[int, str] | None:
    """The first bin that is wrong, by its place in the rows, and the key of what is wrong
    with it in :data:`BIN_PROBLEMS`. Two bounds that differ by a millionth of a bin are the
    same bound: adding a width up leaves ``0.30000000000000004`` beside ``0.3``."""
    width = next((b - a for a, b in bins if a is not None and b is not None and b > a), None)
    slack = 0.000001 * (width or 0.0)

    def problem(at: int, a: float | None, b: float | None) -> str | None:
        if a is None or b is None:
            return "unbounded"
        if b <= a:
            return "empty"
        before = bins[at - 1] if at > 0 else (None, None)
        if before[0] is not None and a < before[0]:
            return "out-of-order"
        if before[1] is not None and a < before[1] - slack:
            return "overlapping"
        return None if width is None or abs(b - a - width) <= slack else "unequal"

    found = ((at, problem(at, a, b)) for at, (a, b) in enumerate(bins))
    return next(((at, key) for at, key in found if key is not None), None)


def _unordered_bins(spec: ChartSpec, rows: Sequence[Mapping[str, object]]) -> _Refusal | None:
    if spec.kind != "Histogram":
        return None
    if len(spec.y_fields) != 1:
        return _too_many_series(len(spec.y_fields), 1)
    end = spec.bin_end_field
    found = first_bin_problem(
        [(_present_value_of(r, spec.x_field), None if end is None else _present_value_of(r, end)) for r in rows]
    )
    if found is None:
        return None
    at, key = found
    why = (
        f"bin {at + 1} of {len(rows)} {BIN_PROBLEMS[key]}; "
        "a histogram's bins are in order, do not overlap and are all one width."
    )
    return ChartRefusal(f"bin-{key}", len(rows), at + 1), why


def _unplaced_instants(spec: ChartSpec, rows: Sequence[Mapping[str, object]]) -> _Refusal | None:
    if spec.x_scale != "Instant" or not _draws_time_axis(spec):
        return None
    unplaced = [text for r in rows if _time_place(spec, text := _string_of(r, spec.x_field)) is None]
    if not unplaced:
        return None
    first = f"'{_clamp_text(_SUMMARY_MAX_NAME_CHARS, unplaced[0])}'" if unplaced[0] else "an empty cell"
    why = (
        f"{first} is not a timestamp the time axis can place{_and_others(len(unplaced))}; "
        "write one as 2026-03-01T09:30Z."
    )
    return ChartRefusal("not-an-instant", 0, len(unplaced)), why


def _shares_below_zero(spec: ChartSpec, rows: Sequence[Mapping[str, object]]) -> _Refusal | None:
    count = _negative_shares(spec, rows)
    if count == 0:
        return None
    values = "1 negative value" if count == 1 else f"{count} negative values"
    return ChartRefusal("negative-shares", 0, count), f"{values}; a share of a total has no meaning below zero."


def _non_positive_logarithms(spec: ChartSpec, rows: Sequence[Mapping[str, object]]) -> _Refusal | None:
    released = [r for r in rows if not _is_withheld_row(spec.withheld_field, r)]
    unplaced: list[str] = []
    for s in _plotted_series(spec):
        scale, fmt = (spec.y2_scale, spec.y2_format) if s.secondary else (spec.y_scale, spec.value_format)
        if scale is None or scale.get("$type") != "Log10":
            continue
        for r in released:
            for column in (s.field, *(s.interval or ())):
                v = _present_value_of(r, column)
                if v is not None and v <= 0.0:
                    series = _clamp_text(_SUMMARY_MAX_NAME_CHARS, s.words)
                    category = _clamp_text(_SUMMARY_MAX_NAME_CHARS, _string_of(r, spec.x_field))
                    unplaced.append(f"'{series}' holds {_exact_value_text(fmt, v)} at '{category}'")
    if not unplaced:
        return None
    why = (
        f"{unplaced[0]}, and a logarithmic axis has no place for a value at or below zero{_and_others(len(unplaced))}."
    )
    return ChartRefusal("non-positive-on-log", 0, len(unplaced)), why


def _too_many_facets(spec: ChartSpec, rows: Sequence[Mapping[str, object]]) -> _Refusal | None:
    facet_field = _facet_applies(spec)
    count = 0 if facet_field is None else len(_facet_keys_of(facet_field, rows))
    if count <= MAX_FACETS:
        return None
    return ChartRefusal("too-many-facets", MAX_FACETS, count), f"{count} facets exceeds the limit of {MAX_FACETS}."


def _refusal_of(spec: ChartSpec, rows: Sequence[Mapping[str, object]]) -> _Refusal | None:
    """Why a settled series chart whose series are named is not drawn over ``rows``, or
    ``None`` where it is."""
    return (
        _too_many_facets(spec, rows)
        or _unordered_bins(spec, rows)
        or _unplaced_instants(spec, rows)
        or _shares_below_zero(spec, rows)
        or _non_positive_logarithms(spec, rows)
    )


def _named_spec(spec: ChartSpec, rows: Sequence[Mapping[str, object]]) -> ChartSpec:
    """A settled chart with the series read from its rows (Phase 2568) where it names none.
    A bin's end says where a value stands, as ``x_field`` does; it is not a series."""
    if spec.series is not None or spec.y_fields:
        return spec
    derived = derived_series_fields(spec.x_field, rows)
    return dataclasses.replace(spec, y_fields=tuple(f for f in derived if f != spec.bin_end_field))


def _lower_heatmap(spec: ChartSpec, rows: list[Mapping[str, object]]) -> _Lowered | RefusedChart:  # noqa: C901, PLR0912, PLR0914, PLR0915
    """Lower a ``Heatmap`` chart: the reference host's cost caps, then the cell grid."""
    if len(rows) > MAX_HEATMAP_CELLS:
        return _refused(spec, _too_many_points(MAX_HEATMAP_CELLS + 1, MAX_HEATMAP_CELLS))
    row_field = spec.y_fields[0] if spec.y_fields else ""
    value_field = spec.y_fields[1] if len(spec.y_fields) >= 2 else ""
    keyed = [(_string_of(r, spec.x_field), _string_of(r, row_field), r) for r in rows]
    x_keys = list(dict.fromkeys(k[0] for k in keyed))
    row_keys = list(dict.fromkeys(k[1] for k in keyed))
    if len(x_keys) * len(row_keys) > MAX_HEATMAP_CELLS:
        return _refused(spec, _too_many_points(len(x_keys) * len(row_keys), MAX_HEATMAP_CELLS))
    x_index = {k: i for i, k in enumerate(x_keys)}
    row_index = {k: j for j, k in enumerate(row_keys)}
    cells: dict[tuple[int, int], float] = {}
    withheld: set[tuple[int, int]] = set()
    # Phase 3126 — the fact id of the row a present cell was read from, if it has one.
    facts: dict[tuple[int, int], str] = {}
    seen: set[tuple[int, int]] = set()
    for x_key_of, row_key_of, r in keyed:
        at = (x_index[x_key_of], row_index[row_key_of])
        if at in seen:
            continue
        seen.add(at)
        if _is_withheld_row(spec.withheld_field, r):
            withheld.add(at)
            continue
        v = _present_value_of(r, value_field)
        if v is not None:
            cells[at] = v
            fact = _fact_of(spec.fact_field, r)
            if fact is not None:
                facts[at] = fact

    tick_size = _TICK_FONT_SIZE
    line_height = _text_line_height(tick_size, _TEXT_LINE_HEIGHT_FACTOR)

    def widest_of(font_size: float, texts: Sequence[str]) -> float:
        acc = 0.0
        for t in texts:
            acc = max(acc, _text_width(font_size, t))
        return acc

    def axis_title_of(declared: Value | None, fallback_field: str) -> Value | None:
        if declared is not None:
            return declared
        return None if fallback_field == "" else _literal(_capitalise(fallback_field))

    x_title = axis_title_of(spec.x_title, spec.x_field)
    y_title = axis_title_of(spec.y_title, row_field)
    n = len(x_keys)
    m = len(row_keys)
    values = [cells[(i, j)] for i in range(n) for j in range(m) if (i, j) in cells]

    scale = _colour_scale(spec.scale, values)
    ramp, bin_of = scale.ramp, scale.bin_of
    _, _, step, _ = _nice_domain(scale.low, scale.high)

    def value_text(v: float) -> str:
        return _format_value(spec.value_format, 1.0, False, step, v)

    subtitle_band = (
        _text_line_height(_SUBTITLE_FONT_SIZE, _TEXT_LINE_HEIGHT_FACTOR) if spec.subtitle is not None else 0.0
    )
    plot_y0 = _r2(_MARGIN_TOP + subtitle_band)
    plot_y1 = _r2(_H - _MARGIN_BOTTOM)

    left_ceiling = _MARGIN_LEFT_MAX_SHARE * _W
    y_title_band = line_height + _AXIS_LABEL_PADDING if y_title is not None else 0.0
    row_text_budget = max(0.0, left_ceiling - _TICK_LABEL_GAP - _AXIS_LABEL_PADDING - y_title_band)
    row_labels = [_truncate_to_width(tick_size, row_text_budget, k) for k in row_keys]
    required_left = _TICK_LABEL_GAP + widest_of(tick_size, row_labels) + _AXIS_LABEL_PADDING + y_title_band
    plot_x0 = _r2(max(_MARGIN_LEFT, min(left_ceiling, required_left)))

    show_legend = spec.legend_position != "None"
    # Phase 2810 — a chart with any withheld cell keys it under the ramp, so the
    # column is wide enough for that entry's word too. Chrome, so it carries no mark.
    keys = [_RampKey(_WITHHELD_WORD, lambda x, y: [_square_swatch(_withheld_style(), x, y)])] if withheld else []
    legend_reserve = (
        _ramp_reserve([*_ramp_words(scale, value_text), *(key.word for key in keys)]) if show_legend else 0.0
    )

    plot_x1 = _r2(_W - _MARGIN_RIGHT - legend_reserve)
    plot_w = plot_x1 - plot_x0
    plot_h = plot_y1 - plot_y0
    cell_w = plot_w / n if n > 0 else 0.0
    cell_h = plot_h / m if m > 0 else 0.0
    gap = _HEATMAP_CELL_GAP
    half = gap / 2.0

    def centre_x(i: int) -> float:
        return plot_x0 + cell_w * i + cell_w / 2.0

    def centre_y(j: int) -> float:
        return plot_y0 + cell_h * j + cell_h / 2.0

    def fill_of(v: float) -> str:
        return _INK if len(ramp) == 0 else ramp[bin_of(v)]

    absent_style = Obj(None, {**_style_stroke_ink(_GRID_OPACITY, _GRID_STROKE_WIDTH).fields, "fill": _static("none")})
    shapes: list[Value] = []
    for i in range(n):
        for j in range(m):
            x = _r2(plot_x0 + cell_w * i + half)
            y = _r2(plot_y0 + cell_h * j + half)
            w = _r2(max(0.0, cell_w - gap))
            h = _r2(max(0.0, cell_h - gap))
            x_key = x_keys[i]
            row_key = row_keys[j]
            if (i, j) in withheld:
                # Phase 2810 (D38) — a WITHHELD cell: the withheld placeholder fitted
                # to the cell, with the cell's own mark and a numberless readout.
                style = _withheld_tip(_with_mark(_withheld_style(), f"{value_field}|{x_key}|{row_key}"), row_key, x_key)
                shapes.append(_rectangle(x, y, w, h, None, style))
            elif (i, j) in cells:
                v = cells[(i, j)]
                style = _with_tip(
                    _with_fact(
                        _with_mark(_style_fill(fill_of(v)), f"{value_field}|{x_key}|{row_key}"), facts.get((i, j))
                    ),
                    row_key
                    + _TIP_SEPARATOR
                    + x_key
                    + _TIP_SEPARATOR
                    + _format_value(spec.value_format, 1.0, False, v, v),
                )
                shapes.append(_rectangle(x, y, w, h, None, style))
            else:
                shapes.append(_rectangle(x, y, w, h, None, absent_style))

    suppressed_data_labels = 0
    if spec.data_labels == "Ends":
        label_style = Obj(
            None,
            {
                "fill": _static(_RAMP_LABEL_INK),
                "textAnchor": "Middle",
                "fontSize": _DATA_LABEL_FONT_SIZE,
                "emphasis": "Normal",
                "fontFamily": _CHART_FONT,
            },
        )
        room = 2.0 * _DATA_LABEL_PADDING
        for i in range(n):
            for j in range(m):
                if (i, j) not in cells:
                    continue
                text = value_text(cells[(i, j)])
                if text_fits_box(
                    _DATA_LABEL_FONT_SIZE, _TEXT_LINE_HEIGHT_FACTOR, cell_w - gap - room, cell_h - gap - room, text
                ):
                    shapes.append(
                        _label(
                            _r2(centre_x(i)),
                            _r2(centre_y(j) + _TICK_LABEL_BASELINE_DY),
                            _literal(text),
                            label_style,
                        )
                    )
                else:
                    suppressed_data_labels += 1

    def chrome_label(anchor: str) -> Obj:
        return _text_style(_LABEL_OPACITY, anchor, tick_size, "Normal")

    for j, text in enumerate(row_labels):
        shapes.append(
            _label(
                _r2(plot_x0 - _TICK_LABEL_GAP),
                _r2(centre_y(j) + _TICK_LABEL_BASELINE_DY),
                _literal(text),
                chrome_label("End"),
            )
        )
    column_labels = [_truncate_to_width(tick_size, cell_w, k) for k in x_keys]
    for i, text in enumerate(column_labels):
        shapes.append(
            _label(
                _r2(centre_x(i)),
                _r2(plot_y1 + _CATEGORY_LABEL_OFFSET_Y),
                _literal(text),
                chrome_label("Middle"),
            )
        )

    if x_title is not None:
        shapes.append(
            _label(
                _r2((plot_x0 + plot_x1) / 2.0),
                _r2(_H - _AXIS_TITLE_BOTTOM_OFFSET),
                _bound_text(tick_size, plot_w, x_title),
                _text_style(None, "Middle", tick_size, "Normal"),
            )
        )
    if y_title is not None:
        shapes.append(
            _label(
                _r2(_Y_AXIS_TITLE_OFFSET_X),
                _r2((plot_y0 + plot_y1) / 2.0),
                _bound_text(tick_size, plot_h, y_title),
                _text_style(None, "Middle", tick_size, "Normal", rotation=_r2(-_Y_AXIS_TITLE_DEGREES)),
            )
        )

    if show_legend and len(ramp) > 0:
        shapes += _ramp_column(scale, value_text, keys, plot_x1, plot_y0, plot_y1)

    title_shapes, subtitle_shapes = _title_block(spec.title, spec.subtitle, plot_x0, plot_x1)
    shapes += title_shapes + subtitle_shapes

    def name(s: str) -> str:
        return _clamp_text(_SUMMARY_MAX_NAME_CHARS, s)

    absent = n * m - len(cells) - len(withheld)
    clauses = [
        f"{_summary_kind_words(spec.kind, False, [])} of {name(value_field)} "
        f"by {name(spec.x_field)} and {name(row_field)}",
        f"{n} columns by {m} rows",
        "no values" if not values else f"values from {value_text(min(values))} to {value_text(max(values))}",
    ]
    if absent > 0:
        clauses.append(f"{absent} cells empty")
    clauses.extend(_withheld_clause(len(withheld)))

    def measure() -> _LayoutMeasures:
        return _LayoutMeasures(
            x_label_degrees=0.0 if n > 0 else None,
            x_label_stride=min(1, n),
            truncated_category_labels=_truncated_count(x_keys, column_labels) + _truncated_count(row_keys, row_labels),
            suppressed_data_labels=suppressed_data_labels,
            legend_placement="Right" if show_legend and len(ramp) > 0 else "None",
            plot_units=_plot_units(plot_w, plot_h),
        )

    return _Lowered(_on_canvas(spec.title, _summary_of(clauses), shapes), measure)


def lower(spec: ChartSpec, rows: Sequence[Mapping[str, object]]) -> Obj:
    """Lower a resolved ``ChartSpec`` + data rows to a canonical ``Drawing`` kind.

    Returns the ``Drawing`` kind object (``$type = "Drawing"``); wrap it in a node
    with :func:`lower_node`. Lowered arms: ``Bar`` (grouped + stacked), ``Line``,
    ``Area`` (overlaid + stacked), ``Scatter`` (linear numeric x), ``Pie``
    (polar, single-series), ``Heatmap`` (Phase 2655 — a cell grid under a
    declared scale, :func:`_lower_heatmap`), and ``BoxPlot``, ``RangeBar``, ``Treemap``,
    ``Sankey`` and ``Choropleth`` (:mod:`.marks`). ``stacked`` on a kind where
    stacking is meaningless is ignored.
    """
    return _lowering(spec, rows).drawing


def try_lower_with_diagnostics(spec: ChartSpec, rows: Sequence[Mapping[str, object]]) -> DiagnosedChart | RefusedChart:
    """:func:`lower`, and what that lowering measured of its own legibility.

    Phase 3124 (WIRE_FORMAT §3.6.46) — the same drawing from the same one pass. A
    chart the cost caps refuse has no layout, so it answers with its refusal
    beside the refusal drawing.
    """
    lowered = _lowering(spec, rows)
    if isinstance(lowered, RefusedChart):
        return lowered
    return DiagnosedChart(lowered.drawing, _diagnostics_of(lowered.measure()))


def _lowering(spec: ChartSpec, rows: Sequence[Mapping[str, object]]) -> _Lowered | RefusedChart:
    rows = list(rows)
    if spec.kind == "Heatmap":
        return _lower_heatmap(spec, rows)
    spec = _settled_spec(spec)
    if spec.kind in MARK_KINDS:
        from .marks import lower_marks

        return lower_marks(spec, rows)
    # Phase 2568 — an empty ``y_fields`` reads the series off the rows, and then
    # lowers exactly as the chart naming those columns would; more derived series
    # than ``MAX_SERIES`` is the refusal drawing, never a truncation.
    derives = spec.series is None and not spec.y_fields
    spec = _named_spec(spec, rows)
    if derives and len(spec.y_fields) > MAX_SERIES:
        return _refused(spec, _too_many_series(len(spec.y_fields), MAX_SERIES))
    refusal = _refusal_of(spec, rows)
    if refusal is not None:
        return _refused(spec, refusal)
    facet_field = _facet_applies(spec)
    if facet_field is None:
        return _lower_series(spec, rows, None, _layout_clauses_of(spec))
    return _lower_faceted(spec, facet_field, rows)


# ── A line's way through its points (Phase 3127, D91, WIRE_FORMAT §3.6.48) ────

_Point = tuple[float, float]


@dataclass(frozen=True, slots=True)
class _Trace:
    """What a run of points is joined by: straight pieces, or one cubic to each point after
    the first, ``(control1, control2, to)``."""

    points: list[_Point]
    cubics: list[tuple[_Point, _Point, _Point]] | None = None


def _curve_slopes(knots: Sequence[_Point]) -> list[float]:
    """The slope at each knot of the monotone cubic through them (WIRE_FORMAT §3.6.47): the
    mean of the chords either side where they agree in sign and zero where they do not, cut
    to three times either chord. The curve stays inside the knots it joins."""
    chords = [(b[1] - a[1]) / (b[0] - a[0]) for a, b in zip(knots, knots[1:], strict=False)]
    inner = [
        (a + b) / 2.0 if (a > 0.0 and b > 0.0) or (a < 0.0 and b < 0.0) else 0.0
        for a, b in zip(chords, chords[1:], strict=False)
    ]
    slopes = [chords[0], *inner, chords[-1]]
    for k, chord in enumerate(chords):
        for end in (k, k + 1):
            if chord == 0.0:
                slopes[end] = 0.0
            elif slopes[end] / chord > 3.0:
                slopes[end] = 3.0 * chord
    return slopes


def _trace_through(method: str | None, points: list[_Point]) -> _Trace:
    """How ``method`` joins ``points``. A step holds each value until the next point; a
    monotone cubic passes none of them. Two points, or two on one x, are joined straight."""
    steps = list(zip(points, points[1:], strict=False))
    if method == "step":
        return _Trace([*points[:1], *(p for a, b in steps for p in ((b[0], a[1]), b))])
    if method != "monotoneCubic" or len(points) < 3 or any(b[0] <= a[0] for a, b in steps):
        return _Trace(points)
    slopes = _curve_slopes(points)
    cubics = []
    for k, (a, b) in enumerate(steps):
        third = (b[0] - a[0]) / 3.0
        cubics.append(
            (
                (_r2(a[0] + third), _r2(a[1] + slopes[k] * third)),
                (_r2(b[0] - third), _r2(b[1] - slopes[k + 1] * third)),
                b,
            )
        )
    return _Trace(points, cubics)


def _move_to(p: _Point) -> Obj:
    return Obj("MoveTo", {"to": _pt(*p)})


def _line_to(p: _Point) -> Obj:
    return Obj("LineTo", {"to": _pt(*p)})


def _cubic_to(c: tuple[_Point, _Point, _Point]) -> Obj:
    return Obj("CubicTo", {"control1": _pt(*c[0]), "control2": _pt(*c[1]), "to": _pt(*c[2])})


def _trace_line(trace: _Trace, style: Obj) -> Obj:
    if trace.cubics is None:
        return _polyline(trace.points, style)
    return _curve([_move_to(trace.points[0]), *map(_cubic_to, trace.cubics)], style)


def _trace_band(upper: _Trace, lower: _Trace, style: Obj) -> Obj:
    """The region between two edges, out along ``upper`` and back along ``lower``."""
    if upper.cubics is None or lower.cubics is None:
        return _polygon(upper.points + lower.points[::-1], style)
    back = [(c2, c1, start) for (c1, c2, _), start in zip(lower.cubics, lower.points, strict=False)][::-1]
    return _curve(
        [
            _move_to(upper.points[0]),
            *map(_cubic_to, upper.cubics),
            _line_to(lower.points[-1]),
            *map(_cubic_to, back),
            Obj("Close", {}),
        ],
        style,
    )


def _trace_band_on(baseline: float, edge: _Trace, style: Obj) -> Obj:
    """The region between an edge and a level baseline."""
    start, end = (edge.points[0][0], baseline), (edge.points[-1][0], baseline)
    if edge.cubics is None:
        return _polygon([start, *edge.points, end], style)
    return _curve(
        [_move_to(start), _line_to(edge.points[0]), *map(_cubic_to, edge.cubics), _line_to(end), Obj("Close", {})],
        style,
    )


def _trace_pieces(shape: Obj) -> list[tuple[_Point, _Point]]:
    """The straight pieces a drawn line is read as when a label looks for clear ground: a
    curve's own, four to each cubic. A closed region is not a line and has none."""
    if shape.tag == "Polyline":
        points = _points_of(shape)
        return list(zip(points, points[1:], strict=False))
    commands = shape.fields.get("commands")
    if shape.tag != "Curve" or not isinstance(commands, Arr):
        return []
    first, *rest = [c for c in commands.items if isinstance(c, Obj)]
    if any(c.tag != "CubicTo" for c in rest):
        return []

    def end_of(c: Obj, name: str) -> _Point:
        p = c.fields[name]
        assert isinstance(p, Obj)
        return _num(p.fields["x"]), _num(p.fields["y"])

    points = [end_of(first, "to")]
    for c in rest:
        ends = (points[-1], end_of(c, "control1"), end_of(c, "control2"), end_of(c, "to"))
        for t in (0.25, 0.5, 0.75):
            u = 1.0 - t
            x, y = (
                u * u * u * a + 3.0 * u * u * t * b + 3.0 * u * t * t * d + t * t * t * e
                for a, b, d, e in zip(*ends, strict=True)
            )
            points.append((x, y))
        points.append(ends[3])
    return list(zip(points, points[1:], strict=False))


@dataclass(frozen=True, slots=True)
class _SeriesData:
    """What the series-data stage hands to the stages after it."""

    rows: list[Mapping[str, object]]
    categories: list[str]
    n: int
    withheld: list[bool]
    series: list[list[float | None]]
    m: int
    plotted: list[_PlottedSeries]
    normalized: bool
    #: The bar slots of a category, in first-appearance order: the series of one stack
    #: share one, and any other bar series has its own.
    slots: list[list[int]]
    #: Phase 3127 — a histogram's bins, in row order, empty for every other kind; and what
    #: each row is called, a bin by both its bounds.
    bins: list[tuple[float, float]]
    names: list[str]
    #: Per series and row, where the value is drawn from and to: zero to the value, or its
    #: stack's running sums either side of it, a share of the stack's total under
    #: ``normalized``. ``None`` draws nothing.
    spans: list[list[tuple[float, float] | None]]
    #: Per series and row, the number the value is read out as: itself, or its share.
    shown: list[list[float | None]]
    #: Per series and row, the drawn value's fact id.
    facts: list[list[str | None]]
    is_pie: bool
    declared: list[Obj]
    reference_lines: list[tuple[float, Value]]
    #: Phase 3129 (D94) — how many of those the chart states itself. The rest are its handles'
    #: own, which may stand at the top of the axis, so their labels need somewhere to go there.
    stated_lines: int
    range_bands_declared: list[tuple[int, Obj, Value]]
    value_bands: list[tuple[int, float, float, Value]]
    intervals: list[list[tuple[float, float] | None]]
    size_field: str | None
    sizes: list[float | None]
    path_field: str | None
    path_keys: list[float | None]
    reference_lines_x: list[tuple[float, Value]]
    data_min: float
    data_max: float
    #: The extent of the series read against the right axis, or ``None`` with no such series.
    right_extent: tuple[float, float] | None
    #: Phase 3129 (D94) — what a reader may drag, each found on the data.
    handles: list[_DrawnHandle]

    @property
    def handle_reach(self) -> list[float]:
        """The x places the axis reaches for a handle's two ends."""
        return [end for h in self.handles if h.on_x for end in h.ends]


def _series_data(spec: ChartSpec, rows: list[Mapping[str, object]]) -> _SeriesData:
    """Stage 1 (the reference's ``seriesData``): the rows read into series, the stacking rule, the
    annotation members and the value extent.
    """
    # Phase 2654 (D39) — a declared order is applied BEFORE layout.
    source = rows
    rows = _sorted_rows(spec, source)
    categories = [_string_of(r, spec.x_field) for r in rows]
    n = len(rows)
    # Phase 2809 (D38) — a withheld row's values are never read, so they join the
    # missing ones as ``None`` here and every reader below treats them alike; only
    # the placeholder marks and the summary ask which of the two it was.
    withheld = [_is_withheld_row(spec.withheld_field, r) for r in rows]
    plotted = _plotted_series(spec)
    normalized = _normalized_applies(spec, plotted)
    series: list[list[float | None]] = [
        [None if withheld[i] else _present_value_of(r, s.field) for i, r in enumerate(rows)] for s in plotted
    ]
    m = len(series)
    # Stacking applies to bars and areas only (Phase 637), and a stack is one mark's, on
    # one axis, in one group (Phase 3126): series that name no group share the unnamed one.
    # Values stack as-is by plain cumulative sum per category — deterministic and total; a
    # negative value simply lowers the running sum.
    stacks: dict[tuple[str, bool, str | None], list[int]] = {}
    slots: list[list[int]] = []
    for j, s in enumerate(plotted):
        key = (s.kind, s.secondary, s.stack_group)
        if s.stacked and key in stacks:
            stacks[key].append(j)
            continue
        members = [j]
        if s.stacked:
            stacks[key] = members
        if s.kind == "Bar":
            slots.append(members)
    spans: list[list[tuple[float, float] | None]] = [
        [None if v is None else (0.0, v) for v in values] for values in series
    ]
    shown = [list(values) for values in series]
    # Per stack and category, the running sums across its series, from 0. A missing or
    # withheld value adds nothing (Phase 2809): the stack is a sum of what is drawn. Under
    # ``normalized`` every sum is taken over the stack's total, so the last is 1 exactly,
    # and a total of zero has no shares to draw.
    for members in stacks.values():
        for i in range(n):
            sums = [0.0]
            for j in members:
                sums.append(sums[-1] + (series[j][i] or 0.0))
            total = sums[-1]
            for k, j in enumerate(members):
                v = series[j][i]
                if v is None:
                    continue
                if not normalized:
                    spans[j][i] = (sums[k], sums[k + 1])
                elif total > 0.0:
                    spans[j][i] = (sums[k] / total, sums[k + 1] / total)
                    shown[j][i] = v / total
                else:
                    spans[j][i] = shown[j][i] = None

    # Hoisted here (Phase 1490): the annotation slots below are neutralised on
    # the polar arm, so the answer is needed before the value domain rather than
    # after it.
    is_pie = spec.kind in ("Pie", "Donut")
    bins: list[tuple[float, float]] = []
    names = categories
    bin_end = spec.bin_end_field
    if bin_end is not None:
        bins = [
            (_nan_if_none(_present_value_of(r, spec.x_field)), _nan_if_none(_present_value_of(r, bin_end)))
            for r in rows
        ]
        names = [f"{c}{_INTERVAL_DASH}{_string_of(r, bin_end)}" for c, r in zip(categories, rows, strict=True)]

    # ── Data-addressed annotations (Phase 1490 — §4l) ────────────────────────
    #
    # The reference lines, in DOCUMENT ORDER, which is what ``<n>`` in the mark id
    # ``annotation|reference|<n>`` indexes. The index is per CASE, so a later
    # member of a different case never renumbers one of these.
    #
    # PIE IS EXCLUDED, and neutralised rather than half-applied: the polar arm has
    # no value axis, so a value-axis address names nothing there.
    #
    # A NON-FINITE VALUE IS DROPPED HERE, and the lowering stays TOTAL. It cannot
    # arrive from the wire (the decoder refuses it) and it is refused pre-emit on
    # the authoring path, so this filter is the third gate and not the first: what
    # it buys is that a lowering handed one anyway draws the chart it can rather
    # than taking the nice-domain, every gridline and every mark to NaN. Phase 3126 —
    # an axis of shares runs from 0 to 1, so an address outside it names no place on the
    # chart and is dropped with the non-finite ones.
    def address_of(raw: Value) -> float | None:
        if not isinstance(raw, (int, float)) or isinstance(raw, bool) or not math.isfinite(float(raw)):
            return None
        # A logarithmic axis has no place for one at or below zero (Phase 3127).
        logarithm = spec.y_scale is not None and spec.y_scale.get("$type") == "Log10"
        if (normalized and not 0.0 <= raw <= 1.0) or (logarithm and raw <= 0.0):
            return None
        return float(raw)

    declared = list(spec.annotations or ())
    reference_lines: list[tuple[float, Value]] = []
    stated_lines = 0
    # ``_with_handle_lines`` put the handles' own after the chart's.
    stated = len(declared) - len(_line_handles(spec))
    if not is_pie:
        for at, ann in enumerate(declared):
            if ann.tag != "ReferenceLine":
                continue
            address = address_of(ann.fields.get("value"))
            if address is not None:
                reference_lines.append((address, ann.fields.get("label")))
                stated_lines += at < stated
    # ── Range bands (Phase 1492 — §4l) ───────────────────────────────────────
    #
    # The band subsequence in DOCUMENT ORDER, carrying its per-case index —
    # ``<n>`` in ``annotation|band|<n>`` — because the two arms are resolved in
    # two different places and a band's identity must not depend on which. A value
    # band's ends must join the value domain HERE, before the axis is nice-d; an x
    # band's addresses cannot be resolved until the axis form is known, further
    # down. Numbering once, over the whole case, is what keeps the two halves from
    # inventing two orderings of one list.
    range_bands_declared: list[tuple[int, Obj, Value]] = []
    if not is_pie:
        for i, band_ann in enumerate(x for x in declared if x.tag == "RangeBand"):
            rng_raw = band_ann.fields.get("range")
            if isinstance(rng_raw, Obj):
                range_bands_declared.append((i, rng_raw, band_ann.fields.get("label")))
    # The VALUE-axis bands, as ``(index, lo, hi, label)`` in the axis's own units.
    # ``lo``/``hi`` are the pair NORMALISED, not the pair as authored: an unordered
    # pair is refused at the wire boundary and pre-emit, so what reaches here
    # backwards came through a construction site neither gate sits on — and the
    # lowering's job at that point is to stay TOTAL and draw the region the author
    # named. A non-finite end drops the WHOLE band rather than half of it: half a
    # band is not a smaller claim, it is a different one.
    value_bands: list[tuple[int, float, float, Value]] = []
    for i, rng, lbl in range_bands_declared:
        if rng.tag != "ValueRange":
            continue
        a, b = address_of(rng.fields.get("from")), address_of(rng.fields.get("to"))
        if a is not None and b is not None:
            value_bands.append((i, min(a, b), max(a, b), lbl))

    # ── The mark channels (Phase 2654, D39) ──
    #
    # A withheld row reads NO channel value: its interval and its size are values
    # of the datum (the path order is a position, read below on its own terms).
    def read_channel(field_name: str) -> list[float | None]:
        return [None if withheld[i] else _present_value_of(r, field_name) for i, r in enumerate(rows)]

    def read_interval(columns: tuple[str, str] | None) -> list[tuple[float, float] | None]:
        if columns is None:
            return [None] * n
        return [
            (min(lo, hi), max(lo, hi)) if lo is not None and hi is not None else None
            for lo, hi in zip(read_channel(columns[0]), read_channel(columns[1]), strict=True)
        ]

    intervals = [read_interval(s.interval) for s in plotted]
    # Phase 3126 — a drawn value's fact id: its fact cell as the text a category is read
    # as. An empty cell names no fact, and a value with no mark of its own (missing,
    # withheld, a share of nothing) carries none.
    facts: list[list[str | None]] = [
        [
            None if s.fact_field is None or spans[j][i] is None else (_string_of(r, s.fact_field) or None)
            for i, r in enumerate(rows)
        ]
        for j, s in enumerate(plotted)
    ]
    size_field = _scatter_channel(spec, spec.size_field)
    sizes: list[float | None] = (
        [] if size_field is None else [v if v is not None and v >= 0.0 else None for v in read_channel(size_field)]
    )
    # The path order is read off every row, withheld or not: it is WHERE the row
    # sits on the path, and a withheld row's missing point then BREAKS the path.
    path_field = _scatter_channel(spec, spec.path_field)
    path_keys: list[float | None] = [] if path_field is None else [_present_value_of(r, path_field) for r in rows]
    # A vertical line at a NUMERIC x: read on a Scatter whose x is numeric.
    reference_lines_x: list[tuple[float, Value]] = []
    if (spec.kind == "Scatter" and not _is_time_scale(spec)) or spec.kind == "Histogram":
        for ann in declared:
            if ann.tag != "ReferenceLineX":
                continue
            raw_x = ann.fields.get("value")
            if not isinstance(raw_x, (int, float)) or isinstance(raw_x, bool) or not math.isfinite(float(raw_x)):
                continue
            reference_lines_x.append((float(raw_x), ann.fields.get("label")))

    def drawn_on(secondary: bool) -> list[float]:
        """What the series of one axis are drawn across: both ends of every value, and —
        Phase 2654 — of every interval, on the rule the annotations below state. On an
        axis that need not start at zero it is the values themselves (Phase 3127): the
        zero a line is measured from is not a value it is drawn at."""
        from_zero = (spec.y2_scale if secondary else spec.y_scale) is None
        drawn: list[float] = []
        for j, s in enumerate(plotted):
            if s.secondary == secondary:
                if not from_zero:
                    drawn += [v for v in series[j] if v is not None]
                drawn += [v for ends in (spans[j] if from_zero else []) if ends is not None for v in ends]
                drawn += [v for ends in intervals[j] if ends is not None for v in ends]
        return drawn

    def extent_or_empty(scale: Mapping[str, object] | None, values: Sequence[float]) -> tuple[float, float]:
        """The extent of what an axis holds, and one it can still scale where it holds
        nothing."""
        if values:
            return min(values), max(values)
        kind = None if scale is None else scale.get("$type")
        return (1.0, 10.0) if kind == "Log10" else (0.0, 1.0 if kind == "FitData" else 0.0)

    handles = _drawn_handles(spec, plotted, source, rows, series)

    def reached_on(secondary: bool) -> list[float]:
        """The values an axis reaches for its handles: both ends of each, so that no drag
        between them moves it (Phase 3129)."""
        return [
            end
            for h in handles
            if not h.on_x and secondary == (h.point is not None and plotted[h.point[0]].secondary)
            for end in h.ends
        ]

    # §4l rule 3 — AN ADDRESS PARTICIPATES IN THE DOMAIN IT ADDRESSES, on the same
    # terms the series data does, and BEFORE the axis is nice-d. A threshold above
    # every bar is still drawn, and the axis says so; clamping the line to the
    # data's own domain would draw a line at a value that is not the value
    # declared. A value band's BOTH ends join on exactly the same rule.
    data_min, data_max = extent_or_empty(
        spec.y_scale,
        drawn_on(False)
        + [v for v, _ in reference_lines]
        + [v for _, lo, hi, _ in value_bands for v in (lo, hi)]
        + reached_on(False),
    )
    # The right axis spans its own series alone: an annotation addresses the left.
    has_right = any(s.secondary for s in plotted)
    right_extent = extent_or_empty(spec.y2_scale, drawn_on(True) + reached_on(True)) if has_right else None
    return _SeriesData(
        rows=rows,
        categories=categories,
        n=n,
        withheld=withheld,
        series=series,
        m=m,
        plotted=plotted,
        normalized=normalized,
        slots=slots,
        bins=bins,
        names=names,
        spans=spans,
        shown=shown,
        facts=facts,
        is_pie=is_pie,
        declared=declared,
        reference_lines=reference_lines,
        stated_lines=stated_lines,
        range_bands_declared=range_bands_declared,
        value_bands=value_bands,
        intervals=intervals,
        size_field=size_field,
        sizes=sizes,
        path_field=path_field,
        path_keys=path_keys,
        reference_lines_x=reference_lines_x,
        data_min=data_min,
        data_max=data_max,
        right_extent=right_extent,
        handles=handles,
    )


@dataclass(frozen=True, slots=True)
class _ValueAxis:
    """What the value-axis stage hands to the stages after it."""

    nice_lo: float
    nice_hi: float
    ticks: list[float]
    y_unit_label: str
    y_tick_text: Callable[[float], str]
    datum_tip: Callable[[Obj, str, str, float], Obj]
    datum_tip_with: Callable[[Obj, str, str, float, str], Obj]
    interval_tip: Callable[[Obj, str, str, float, float], Obj]
    series_tip: Callable[[Obj, str], Obj]
    #: Phase 3127 — the scale the axis was given, ``None`` for one from zero, and where a
    #: value stands on it before the axis's length is known.
    scale: Mapping[str, object] | None
    place: Callable[[float], float]
    #: Whether zero is at one height on both axes, which a scale stated on either undoes.
    shared_zero: bool = True
    #: The same again for the right axis, where a series is read against one.
    right: _ValueAxis | None = None
    #: A value as every readout writes it: at its own precision, in its own unit.
    tip_value_text: Callable[[float], str] = _format_num
    #: Phase 3130 (D95) — how an axis of dates that runs ACROSS writes its ticks: each one's
    #: own words, and those of the day it is in where they go in a row beneath.
    dated: tuple[Callable[[float], str], Callable[[float], str] | None] | None = None


_Domain = tuple[float, float, float, list[float]]


# ── What a value axis is scaled by (Phase 3127, D91, WIRE_FORMAT §3.6.48) ─────


def _is_logarithmic(scale: Mapping[str, object] | None) -> bool:
    return scale is not None and scale.get("$type") in ("Log10", "SymLog")


def _linear_threshold(scale: Mapping[str, object]) -> float:
    threshold = scale.get("linearThreshold")
    return float(threshold) if isinstance(threshold, (int, float)) else 1.0


def _place_on(scale: Mapping[str, object] | None) -> Callable[[float], float]:
    """Where a value stands on the scale, in units a length is a share of. A symmetric
    logarithm is linear up to its threshold and a decade a unit beyond it, so the two
    pieces meet."""
    if scale is None or not _is_logarithmic(scale):
        return lambda v: v
    if scale.get("$type") == "Log10":
        return _log10
    threshold = _linear_threshold(scale)

    def sym_log(v: float) -> float:
        size = abs(v) / threshold
        if size <= 1.0:
            return v / threshold
        return -1.0 - _log10(size) if v < 0.0 else 1.0 + _log10(size)

    return sym_log


def _decade_stride(decades: int) -> int:
    """How many decades apart the ticks stand, so an axis over many is not all ticks."""
    return max(1, math.ceil(decades / (2.0 * _TARGET_TICK_COUNT)))


def _decade_ticks(lo: float, hi: float) -> list[float]:
    """Whole powers of ten enclosing the data, and under two decades the 2s and 5s between
    them as well."""
    first, last = _decade_of(lo), _decade_of(hi)
    if hi < 100.0 * lo:
        steps = [digit * _pow10(k) for k in range(first - 1, last + 2) for digit in (1.0, 2.0, 5.0)]
        start = max(i for i, t in enumerate(steps) if t <= lo)
        end = next(i for i, t in enumerate(steps) if t >= hi)
        if start == end:
            start, end = start - 1, end + 1
        return steps[start : end + 1]
    top = last if _pow10(last) >= hi else last + 1
    stride = _decade_stride(top - first)
    return [_pow10(first + i * stride) for i in range(math.ceil((top - first) / stride) + 1)]


def _sym_log_ticks(threshold: float, lo: float, hi: float) -> list[float]:
    """Zero, the threshold, and the threshold's own decades out to the data on each side the
    data reaches."""

    def reach(size: float) -> int | None:
        if size <= 0.0:
            return None
        k = 0
        while threshold * _pow10(k) < size * (1.0 - 1e-12) and k < 400:
            k += 1
        return k

    down, up = reach(-lo), reach(hi)
    if down is None and up is None:
        up = 0
    stride = _decade_stride((up or 0) + (down or 0))

    def side(decades: int | None) -> list[float]:
        if decades is None:
            return []
        return [threshold * _pow10(i * stride) for i in range(math.ceil(decades / stride) + 1)]

    return [*(-t for t in reversed(side(down))), 0.0, *side(up)]


def _scale_domain(scale: Mapping[str, object] | None, lo: float, hi: float) -> _Domain:
    """The domain and the ticks of an axis holding ``lo`` to ``hi``. One value is given room
    either side of itself, so it has a scale to stand on."""
    if scale is None:
        return _nice_domain(min(0.0, lo), max(0.0, hi))
    if not _is_logarithmic(scale):
        room = 0.0 if hi > lo else (0.5 if lo == 0.0 else abs(lo) * 0.1)
        return _nice_domain(lo - room, hi + room)
    ticks = _decade_ticks(lo, hi) if scale.get("$type") == "Log10" else _sym_log_ticks(_linear_threshold(scale), lo, hi)
    return ticks[0], ticks[-1], 1.0, ticks


def _scale_words(scale: Mapping[str, object] | None) -> str:
    """What an axis title says of its scale, in words: a logarithmic axis read as a linear
    one is misread."""
    kind = None if scale is None else scale.get("$type")
    return {"Log10": " (log scale)", "SymLog": " (symmetric log scale)"}.get(str(kind), "")


def _levelled_domains(left: _Domain, right: _Domain) -> tuple[_Domain, _Domain]:
    """Phase 3126 (D90) — two axes on one set of gridlines. Each keeps its own nice step,
    and both take the larger count of steps above zero and the larger count below it, so
    zero is at one height and every tick of either is level with a tick of the other. The
    ticks are whole steps, unrounded: a rate's step is often finer than the two decimals
    ``_nice_domain`` rounds its own to."""

    def steps(end: float, step: float) -> int:
        return math.floor(end / step + 0.5)

    below = max(steps(-lo, step) for lo, _, step, _ in (left, right))
    above = max(steps(hi, step) for _, hi, step, _ in (left, right))

    def levelled(domain: _Domain) -> _Domain:
        step = domain[2]
        return -below * step, above * step, step, [k * step for k in range(-below, above + 1)]

    return levelled(left), levelled(right)


def _value_axis(spec: ChartSpec, data: _SeriesData) -> _ValueAxis:
    """Stage 2 (``valueAxis``): the nice value domain, its ticks, the display unit and the text and tips
    that format a value; and the same again for the right axis, where a series is read against one.
    """

    # Bars + lines share a zero-anchored domain — deterministic + honest for
    # bars. Stacked domains come from the cumulative partial sums, so the axis
    # covers the stack totals, never a single series' range. An axis of shares is 0
    # to 1 whatever was drawn on it.
    shares = data.normalized
    domain = _scale_domain(None, 0.0, 1.0) if shares else _scale_domain(spec.y_scale, data.data_min, data.data_max)
    value_format: Mapping[str, object] | None = {"$type": "Percent"} if shares else spec.value_format
    if data.right_extent is None:
        return _axis_over(spec, value_format, shares, spec.y_scale, domain)
    # The two are levelled on one zero (D90) only while both start from it: a scale stated
    # on either (Phase 3127) gives each its own ticks, and the gridlines are the left's.
    shared_zero = spec.y_scale is None and spec.y2_scale is None
    left, right = domain, _scale_domain(spec.y2_scale, *data.right_extent)
    if shared_zero:
        left, right = _levelled_domains(left, right)
    if shares:
        # A share is never outside the whole, however far the right axis reaches.
        left = (*left[:3], [t for t in left[3] if 0.0 <= t <= 1.0])
    return dataclasses.replace(
        _axis_over(spec, value_format, shares, spec.y_scale, left),
        right=_axis_over(spec, spec.y2_format, False, spec.y2_scale, right),
        shared_zero=shared_zero,
    )


def _axis_over(
    spec: ChartSpec,
    value_format: Mapping[str, object] | None,
    shares: bool,
    scale: Mapping[str, object] | None,
    domain: _Domain,
) -> _ValueAxis:
    """One value axis over a settled domain, writing through ``value_format``. With
    ``shares`` it measures them, and a readout gives one to a tenth of a percent."""
    nice_lo, nice_hi, y_step, ticks = domain
    # ── Value-axis number formatting (Phase 876) ──
    # The declared meaning (``value_format``) chooses the arms; the style
    # chooses whether a large magnitude is stated once as a display unit; the
    # tick STEP chooses the precision. The unit is resolved from the PRINTED
    # magnitude, so a Percent axis is measured after its x100.
    y_divisor, y_tick_suffix, y_drop_symbol, y_unit_label = _resolve_display_unit(
        spec.axis_unit_mode,
        spec.display_unit_min_exponent,
        value_format,
        max(abs(nice_lo), abs(nice_hi)) * _format_value_scale(value_format),
    )

    # One divisor for a whole axis fits neither a logarithmic one, whose ticks span many
    # units, nor one fitted to a range too narrow for its letter: 1.20M would be read at
    # every tick of an axis from 1,200,100 to 1,200,400 (Phase 3127).
    resolved = y_unit_label != "" or y_tick_suffix != "" or y_drop_symbol
    logarithmic = _is_logarithmic(scale)
    fitted = scale is not None and not logarithmic
    if logarithmic or (fitted and _dps_of_step(y_step * _format_value_scale(value_format) / y_divisor) > 2):
        y_divisor, y_tick_suffix, y_drop_symbol, y_unit_label = 1.0, "", False, ""

    def y_tick_text(v: float) -> str:
        if logarithmic:
            return _decade_tick_text(value_format, spec.axis_unit_mode != "Off" and resolved, v)
        return _format_value(value_format, y_divisor, y_drop_symbol, y_step, v) + y_tick_suffix

    # ── Hover readout (Phase 883) ────────────────────────────────────────────
    #
    # THE TIP IS WHERE FULL PRECISION LIVES. A printed data label (Phase 881)
    # goes through ``y_tick_text`` — the axis's own formatter, step precision
    # and display unit — and reads ROUGHLY WHERE. The tip answers the other
    # question, WHAT EXACTLY IS THIS, so it takes the opposite three decisions:
    # UNSCALED by the display unit (a tooltip has no unit slot beside it), the
    # DATUM's own precision rather than the tick step's (an author's EXPLICIT
    # ``Number``/``Percent`` precision still wins — a declared precision is a
    # statement about the data, not the axis), and the currency symbol KEPT
    # (the ticks drop it because the axis-unit label states it once).
    #
    # Passing ``v`` as the step is what selects the datum's own precision:
    # ``_format_value`` derives its decimals from the step when no explicit
    # precision is declared, so step = value gives the fewest decimals that
    # reproduce the value exactly.
    #
    # Phase 3126 — a SHARE is a quotient, with no precision of its own to give, so
    # its readout states one: a tenth of a percent.
    tip_format: Mapping[str, object] | None = {"$type": "Percent", "decimals": 1} if shares else value_format

    def tip_value_text(v: float) -> str:
        return _exact_value_text(tip_format, v)

    def datum_tip(style: Obj, series_field: str, category_key: str, v: float) -> Obj:
        """The readout for a PER-DATUM mark (bar, stack segment, wedge, scatter
        point): "Series · Category · value". Both leading parts are untrusted
        strings straight off the data feed — the renderer's XML escape is what
        makes that safe. The series name is the one the LEGEND gives it
        (``_PlottedSeries.words``), not the capitalised axis title."""
        return _with_tip(style, f"{series_field}{_TIP_SEPARATOR}{category_key}{_TIP_SEPARATOR}{tip_value_text(v)}")

    def datum_tip_with(style: Obj, series_field: str, category_key: str, v: float, suffix: str) -> Obj:
        """Phase 2654 — a datum's readout with a trailing part (a sized point's size)."""
        return _with_tip(
            style,
            f"{series_field}{_TIP_SEPARATOR}{category_key}{_TIP_SEPARATOR}{tip_value_text(v)}{_TIP_SEPARATOR}{suffix}",
        )

    def interval_tip(style: Obj, series_field: str, category_key: str, lo: float, hi: float) -> Obj:
        """Phase 2654 — an interval's readout: "Series · Category · low – high"."""
        return _with_tip(
            style,
            f"{series_field}{_TIP_SEPARATOR}{category_key}{_TIP_SEPARATOR}"
            f"{tip_value_text(lo)}{_INTERVAL_DASH}{tip_value_text(hi)}",
        )

    def series_tip(style: Obj, series_field: str) -> Obj:
        """The readout for a SERIES-LEVEL mark (a line, an area band or its
        edge). THE TIP'S GRANULARITY FOLLOWS THE MARK'S IDENTITY GRANULARITY —
        one element IS the whole series, and SVG resolves a tooltip per
        ELEMENT, so a single ``<title>`` cannot honestly report one point's
        value: whichever was chosen would show for a hover anywhere along the
        line."""
        return _with_tip(style, series_field)

    return _ValueAxis(
        nice_lo=nice_lo,
        nice_hi=nice_hi,
        ticks=ticks,
        y_unit_label=y_unit_label,
        y_tick_text=y_tick_text,
        datum_tip=datum_tip,
        datum_tip_with=datum_tip_with,
        interval_tip=interval_tip,
        series_tip=series_tip,
        scale=scale,
        place=_place_on(scale),
        tip_value_text=tip_value_text,
    )


@dataclass(frozen=True, slots=True)
class _CategoryAxis:
    """What the category-axis stage hands to the stages after it."""

    is_numeric_x: bool
    is_temporal: bool
    event_markers: list[tuple[int, Value]]
    x_bands: list[tuple[int, int, int, Value]]
    is_continuous_x: bool
    x_values: list[float]
    x_nice_lo: float
    x_nice_hi: float
    x_ticks: list[float]
    x_tick_text: Callable[[float], str]
    #: Phase 3127 — the two halves of a tick's label where the axis is ticked by the clock:
    #: the time of day, and the day it falls on.
    x_clock: tuple[Callable[[float], str], Callable[[float], str]] | None
    #: Phase 3130 (D95) — the rows whose bars stand on a time axis, whose slots the axis is
    #: inset for; 0 where it draws no bar. A facet grid's panels share one.
    bar_rows: int = 0


def _category_axis(spec: ChartSpec, data: _SeriesData) -> _CategoryAxis:
    """Stage 3 (``categoryAxis``): scatter and temporal detection, the x annotation positions and the
    continuous x domain with its ticks.
    """
    rows = data.rows
    categories = data.categories
    is_pie = data.is_pie
    declared = data.declared
    range_bands_declared = data.range_bands_declared
    reference_lines_x = data.reference_lines_x
    # ── Linear x-scale (Phase 636 — the Scatter arm's numeric x axis) ──
    # Scatter reads the x-field NUMERICALLY and plots on a linear x-domain (the
    # first non-band x-scale arm). The domain is NOT zero-anchored — a scatter's
    # x range carries no baseline semantics (the y domain stays zero-anchored
    # with the other arms, deliberately: one shared y-domain rule).
    is_numeric_x = spec.kind in ("Scatter", "Histogram")
    # ── Temporal x-scale (Phase 882 — the SECOND non-band x-scale) ──
    #
    # DECLARED, never inferred. ``x_scale == "Temporal"`` is the author saying
    # "this column is dates"; the language then GROUNDS that claim against the
    # statically-known column type (FUARAN097) wherever it can. Inference was the
    # alternative and is wrong twice over: the schema is statically known only
    # for an embedded table with an EMPTY pipeline (FUARAN086's window), so an
    # inferred axis would make the same tree draw a band axis or a temporal one
    # depending on where its rows came from — a picture that depends on data
    # PROVENANCE — and sniffing the cell strings for an ISO-8601 shape is the
    # guess-dressed-as-a-rule §4e refused. Absent is ``"Category"``, which is
    # every pre-882 chart, byte-for-byte.
    #
    # Pie is excluded because it HAS no x axis: a temporal declaration there is
    # dead intent the polar arm cannot honour, and neutralising it here keeps the
    # pie geometry free of a scale it never reads.
    is_temporal = _draws_time_axis(spec)
    is_instant = is_temporal and spec.x_scale == "Instant"
    # Each row's x as a DAY NUMBER, read off the same string projection the band
    # arms label with — which is exactly the canonical ISO-8601 form a date /
    # timestamp cell carries through the row bridge. So the mark identity keeps
    # the day number while the geometry uses the same integer, and neither has to
    # be derived from the other.
    time_values = [_time_place(spec, c) or 0 for c in categories] if is_temporal else []
    # ── Event markers (Phase 1491 — §4l) ─────────────────────────────────────
    #
    # The vertical half of the annotation family, in DOCUMENT ORDER within its own
    # case — which is what ``<n>`` in the mark id ``annotation|event|<n>`` indexes,
    # and why a reference line landing between two of these never renumbers them.
    #
    # ONE FORM PER CHART, which is what lets the resolved address be a single int.
    # §4l rule 1 admits a ``Category`` key on a BAND axis and a ``Date`` under a
    # TEMPORAL one, and those two axes are mutually exclusive — so every marker
    # this lowering admits carries the chart's one form, and the int is a BAND
    # INDEX under ``band_x`` and a DAY NUMBER under ``is_temporal``.
    #
    # PIE IS NEUTRALISED and Scatter's numeric x admits neither form: a polar arm
    # has no x axis at all, and a continuous NUMERIC x has neither bands to name
    # nor a calendar to name a day in.
    #
    # THE DROPS HERE ARE THE THIRD GATE, not the first — a mismatched form, an
    # unparseable date and an ungrounded key are all refused upstream. A DUPLICATED
    # key resolves to the FIRST matching band, deterministically.
    band_x = not is_temporal and not is_numeric_x and not is_pie

    def _resolve_annotation_x(at: Value) -> int | None:
        if not isinstance(at, Obj):
            return None
        if at.tag == "Category" and band_x:
            key = at.fields.get("key")
            if not isinstance(key, str):
                return None
            return categories.index(key) if key in categories else None
        if at.tag == "Date" and is_temporal:
            iso = at.fields.get("iso")
            return _time_place(spec, iso) if isinstance(iso, str) else None
        return None

    event_markers: list[tuple[int, Value]] = []
    for ann in declared:
        if ann.tag != "EventMarker":
            continue
        at_i = _resolve_annotation_x(ann.fields.get("at"))
        if at_i is not None:
            event_markers.append((at_i, ann.fields.get("label")))
    # The X-AXIS bands (Phase 1492), as ``(index, from, to, label)`` with the two
    # addresses RESOLVED to the chart's one form, exactly as ``event_markers``
    # resolves its single address and for the same reason.
    #
    # BOTH ENDS MUST BE THE SAME FORM. A ``Category`` paired with a ``Date`` is a
    # mismatch the validator refuses; here it simply yields no band, because half a
    # pair addresses no interval. The pair is NORMALISED, on ``value_bands``'
    # argument.
    x_bands: list[tuple[int, int, int, Value]] = []
    for i, rng, lbl in range_bands_declared:
        if rng.tag != "XRange":
            continue
        a_i = _resolve_annotation_x(rng.fields.get("from"))
        b_i = _resolve_annotation_x(rng.fields.get("to"))
        if a_i is not None and b_i is not None:
            x_bands.append((i, min(a_i, b_i), max(a_i, b_i), lbl))
    # §4l rule 3 on the X axis — A TEMPORAL ADDRESS ENTERS THE EXTENT, before the
    # ticks are chosen, on the same terms the row dates do. A launch marked a month
    # after the last datum is still drawn, and the axis says so; a recession band
    # whose end lies past the last datum would otherwise be silently truncated at
    # the plot's right edge, which reads as the recession ENDING there.
    #
    # A CATEGORY ADDRESS WIDENS NOTHING, and the asymmetry is §4l's rather than an
    # inconsistency: a band axis's domain IS the set of keys in the rows, so a key
    # outside it is not a wider axis but an ungrounded reference.
    #
    # This does NOT reopen §4h's no-nicing rule: the marker's day joins the data
    # whose extent the domain is, and the domain is still not snapped outward to a
    # calendar boundary.
    domain_times = (
        time_values
        + [at for at, _ in event_markers]
        + [d for _, lo_i, hi_i, _ in x_bands for d in (lo_i, hi_i)]
        + [int(at) for at in data.handle_reach]
        if is_temporal
        else []
    )
    # The x axis is CONTINUOUS (Phase 903's split) on exactly two arms: the
    # Scatter arm's numeric x and a temporal x. Everything keyed off this — tick
    # marks AT the value, vertical gridlines, marks placed by value rather than
    # by band index — follows from that one property rather than from a list of
    # kinds.
    is_continuous_x = is_numeric_x or is_temporal
    if is_temporal:
        x_values = [float(d) for d in time_values]
    elif spec.kind == "Histogram":
        x_values = [(lo + hi) / 2.0 for lo, hi in data.bins]
    elif is_numeric_x:
        # A MISSING x (Phase 2809) has no position: NaN here, read by nothing but
        # the domain's filter below and the marks' skip.
        x_values = [_nan_if_none(_present_value_of(r, spec.x_field)) for r in rows]
    else:
        x_values = []
    # The chosen rung, on a time axis only. ONE value decides both the tick positions and
    # the label format, so the two cannot disagree about the axis's granularity. The domain
    # is the extent of everything the axis holds, an annotation's own date included (§4l
    # rule 3), and deliberately NOT nice-d outward.
    time_label: Callable[[float], str] | None = None
    x_clock: tuple[Callable[[float], str], Callable[[float], str]] | None = None
    max_ticks = int(_TARGET_TICK_COUNT) + 1
    x_step = 1.0
    if is_instant:
        lo, hi = _instant_domain(domain_times)
        instant_step = _choose_instant_step(max_ticks, lo, hi)
        x_nice_lo, x_nice_hi = float(lo), float(hi)
        x_ticks = [float(t) for t in _instant_ticks(instant_step, lo, hi)]

        def time_label(v: float) -> str:
            return _instant_label(instant_step, int(v))

        if isinstance(instant_step, int):
            clock_step = instant_step
            x_clock = (lambda v: _instant_time_text(clock_step, int(v)), lambda v: _instant_day_text(int(v)))
    elif is_temporal:
        lo, hi = _temporal_domain(domain_times)
        temporal_step = _choose_temporal_step(max_ticks, lo, hi)
        x_nice_lo, x_nice_hi = float(lo), float(hi)
        x_step = _nominal_days(temporal_step)
        x_ticks = [float(t) for t in _temporal_ticks(temporal_step, lo, hi)]

        def time_label(v: float) -> str:
            return _temporal_label(temporal_step, int(v))
    elif is_numeric_x:
        # Phase 2654 — an x reference line's value joins the x domain. A histogram's holds
        # both ends of every bin.
        held = [end for ends in data.bins for end in ends] if data.bins else x_values
        present_xs = [x for x in held if not math.isnan(x)] + [v for v, _ in reference_lines_x] + data.handle_reach
        x_nice_lo, x_nice_hi, x_step, x_ticks = (
            _nice_domain(min(present_xs), max(present_xs)) if present_xs else _nice_domain(0.0, 1.0)
        )
    else:
        x_nice_lo, x_nice_hi, x_ticks = 0.0, 1.0, []

    # The Scatter arm's x IS a value axis, so its ticks take the same canonical
    # formatter (Phase 876). ``value_format`` is deliberately NOT applied to it:
    # one declared meaning cannot be true of two different measures, and there
    # is no second axis-unit slot to state an x display unit in.
    #
    # A TEMPORAL tick takes the calendar label instead (Phase 882) — the same
    # one-formatter-per-axis discipline over a different vocabulary: the number
    # formatter has nothing true to say about a date.
    def x_tick_text(v: float) -> str:
        if time_label is not None:
            return time_label(v)
        return _format_value(None, 1.0, False, x_step, v)

    return _CategoryAxis(
        is_numeric_x=is_numeric_x,
        is_temporal=is_temporal,
        event_markers=event_markers,
        x_bands=x_bands,
        is_continuous_x=is_continuous_x,
        x_values=x_values,
        x_nice_lo=x_nice_lo,
        x_nice_hi=x_nice_hi,
        x_ticks=x_ticks,
        x_tick_text=x_tick_text,
        x_clock=x_clock,
        bar_rows=len(x_values) if is_temporal and any(s.kind == "Bar" for s in data.plotted) else 0,
    )


@dataclass(frozen=True, slots=True)
class _Canvas:
    """Phase 2843 (D86) — the canvas a chart is laid out on and its title's metrics: the reference host's
    ``ChartStyle`` fields a facet panel overrides. Every chart but a facet panel is laid out on
    ``_DEFAULT_CANVAS``.
    """

    width: float
    height: float
    margin_top: float
    title_baseline_y: float
    title_size: float
    title_centred: bool


_DEFAULT_CANVAS = _Canvas(
    width=_W,
    height=_H,
    margin_top=_MARGIN_TOP,
    title_baseline_y=_TITLE_BASELINE_Y,
    title_size=_TITLE_FONT_SIZE,
    title_centred=False,
)


@dataclass(frozen=True, slots=True)
class _Frame:
    """What the frame stage hands to the stages after it."""

    canvas: _Canvas
    tick_size: float
    title_size: float
    subtitle_size: float
    line_height: float
    widest_of: Callable[[Sequence[str]], float]
    x_title: Value
    y_title: Value
    subtitle_band: float
    margin_top: float
    #: Phase 3127 — what each title says of its axis after its own words, never cut.
    x_title_suffix: str
    y_title_suffix: str
    y2_title_suffix: str
    y_tick_label_text: Callable[[float], str]
    plot_x0: float
    #: The right axis's title, its margin-bounded tick text and its band's width: absent
    #: and nothing where no series is read against a right axis.
    y2_title: Value
    y2_tick_label_text: Callable[[float], str]
    y2_band: float
    pie_values: list[float | None]
    pie_refused: bool
    pie_fractions: list[float]


def _frame(
    spec: ChartSpec,
    data: _SeriesData,
    v_axis: _ValueAxis,
    x_axis: _CategoryAxis,
    canvas: _Canvas = _DEFAULT_CANVAS,
) -> _Frame:
    """Stage 4 (``frame``): text metrics, the axis titles, the top and left margins and the pie's shares
    (layout input, so decided before the margins).
    """
    series = data.series
    m = data.m
    is_pie = data.is_pie
    ticks = v_axis.ticks
    y_tick_text = v_axis.y_tick_text
    is_temporal = x_axis.is_temporal
    tick_size = _TICK_FONT_SIZE
    title_size = canvas.title_size
    subtitle_size = _SUBTITLE_FONT_SIZE
    # ── Text-metric layout (Phase 879) ───────────────────────────────────────
    #
    # ORDER IS LOAD-BEARING. The plot rectangle used to be four module
    # constants; it is now DERIVED from the text the chart prints — the widest
    # formatted y tick decides the left margin, and the category labels' tilt
    # decides the bottom one. So: the left margin, the band pitch that follows
    # from it, the tilt, and the bottom margin the tilt needs, in that order.

    line_height = _text_line_height(tick_size, _TEXT_LINE_HEIGHT_FACTOR)

    def widest_of(texts: Sequence[str]) -> float:
        acc = 0.0
        for t in texts:
            acc = max(acc, _text_width(tick_size, t))
        return acc

    # ── Axis names + subtitle (Phase 878) ────────────────────────────────────
    #
    # Resolved HERE, before any margin, because both margins have to reserve a
    # line for text whose presence is decided by these three fields — the left
    # margin for the rotated y-axis title, the top margin for the subtitle. The
    # same dependency Phase 879 established when the bottom margin started
    # reserving the x-axis title's line.

    def axis_title_of(declared: Value | None, fallback_field: str) -> Value | None:
        """An axis title: the author's own text source when declared, else a
        ``Literal`` of the capitalised field name — which is exactly what the x
        axis has always drawn, now stated once and applied to both axes.
        ``None`` only where there is no honest fallback: an empty field name, or
        a y axis carrying no series at all.

        The fallback answers ABSENCE only (the text contract, clause 5): a
        declared title of any arm wins, and is never substituted for because it
        could not be resolved here."""
        if declared is not None:
            return declared
        if fallback_field == "":
            return None
        return _literal(_capitalise(fallback_field))

    # Phase 882 wires §4e's date-axis rule: a SELF-EVIDENT DATE AXIS SUPPRESSES
    # ITS DEFAULT TITLE — an axis reading "Jan Feb Mar" does not need the word
    # "Date" beneath it. Two boundaries, both stated when the rule was written
    # down and both kept: it applies to the FALLBACK only (an explicit ``x_title``
    # is the author overriding the default and always draws), and it suppresses
    # the TITLE, never the axis. The declaration is what made it wirable —
    # nothing before 882 could tell a date column from a string one, which is why
    # 878 recorded the rule instead of shipping it.
    #
    # An INSTANT axis (Phase 3127) says the one thing its labels cannot, which is the
    # clock they are read on; under an authored title that follows the title.
    is_instant = is_temporal and spec.x_scale == "Instant"
    if is_temporal and spec.x_title is None:
        x_title = _literal("UTC") if is_instant else None
    else:
        x_title = axis_title_of(spec.x_title, spec.x_field)

    # The y fallback is the capitalised FIRST y-field. It is the honest answer
    # to "what is on this axis", where the retired "Value" literal named neither
    # the measure nor its unit — and it makes ONE rule cover both axes rather
    # than a rule for x and a constant for y. The multi-series chart is the case
    # it serves least well; there the legend already names every series, and an
    # author plotting genuinely different measures should declare ``y_title``,
    # which is precisely why the field exists. Phase 3126: the first series read against
    # that axis, by its label where it has one; and on an axis of shares, which measures
    # no series, what it does measure.
    def title_on(secondary: bool, declared: Value | None) -> Value | None:
        first = next((s for s in data.plotted if s.secondary == secondary), None)
        if first is None:
            return declared
        return axis_title_of(declared if declared is not None else first.label, first.field)

    y_title = axis_title_of(spec.y_title, "Share of total") if data.normalized else title_on(False, spec.y_title)
    right = v_axis.right
    y2_title = None if right is None else title_on(True, spec.y2_title)
    # ── Top margin ──
    # A subtitle takes one line under the visible title, and EVERYTHING below it
    # in the top band moves down by exactly that line: the legend row, the
    # display-unit slot, and the plot itself (so on the Pie arm the wedge centre
    # moves too). Reserved only when a subtitle is present, so a chart without
    # one keeps the pre-878 layout byte-for-byte.
    subtitle_band = _text_line_height(subtitle_size, _TEXT_LINE_HEIGHT_FACTOR) if spec.subtitle is not None else 0.0
    margin_top = _r2(canvas.margin_top + subtitle_band)

    # ── Left margin ──
    # The truncation budget is derived from the CEILING — a constant — so the
    # truncation that feeds the margin never depends on the margin it decides.
    left_ceiling = _MARGIN_LEFT_MAX_SHARE * canvas.width

    # Phase 878 — the rotated y-axis title occupies one LINE of the left margin,
    # outboard of the tick column. Only its line height (plus the padding beside
    # it) is reserved here: the title is rotated, so its LENGTH runs vertically
    # and is bounded against the plot height further down. That is what keeps
    # this acyclic — exactly the shape Phase 879 gave the x-axis title's line in
    # the bottom margin.
    def title_band_of(title: Value | None) -> float:
        return line_height + _AXIS_LABEL_PADDING if title is not None else 0.0

    def bounded_tick_text(title_band: float, tick_text: Callable[[float], str]) -> Callable[[float], str]:
        budget = max(0.0, left_ceiling - _TICK_LABEL_GAP - _AXIS_LABEL_PADDING - title_band)
        return lambda v: _truncate_to_width(tick_size, budget, tick_text(v))

    y_title_band = title_band_of(y_title)
    y_tick_label_text = bounded_tick_text(y_title_band, y_tick_text)

    required_left = (
        _TICK_LABEL_GAP + widest_of([y_tick_label_text(t) for t in ticks]) + _AXIS_LABEL_PADDING + y_title_band
    )
    margin_left = _r2(max(_MARGIN_LEFT, min(left_ceiling, required_left)))
    plot_x0 = margin_left
    # ── The right axis's band (Phase 3126, D90) ──
    # The left margin's own rule turned: the ticks clear the spine and the outer edge by
    # the same constants, the title takes one line outboard of them, and the same ceiling
    # truncates a column that would eat the plot.
    y2_title_band = title_band_of(y2_title)
    y2_tick_label_text = bounded_tick_text(y2_title_band, y_tick_text if right is None else right.y_tick_text)
    y2_band = 0.0
    if right is not None:
        widest_right = widest_of([y2_tick_label_text(t) for t in right.ticks])
        y2_band = _r2(min(left_ceiling, _TICK_LABEL_GAP + widest_right + _AXIS_LABEL_PADDING + y2_title_band))
    # ── Legend placement (Phase 880; BAND overflow fallback 2026-08-18) ──────
    #
    # ONE legend with four placements, resolved HERE — AFTER the left margin,
    # whose ``plot_x0`` is where a band packs FROM, and before the plot's right
    # edge, because a ``Right`` legend's column width is an INPUT to the plot
    # rectangle and a ``Bottom`` legend's band is an input to the bottom margin.
    # The same acyclicity discipline the text metrics established: everything
    # the layout reads is computed before the layout that reads it. Phase 880
    # resolved this block above ALL the margins; the overflow rule moved it
    # below the LEFT one, because that is where the band's available width
    # comes from. Nothing between the two reads the legend, so the block moved
    # whole.
    #
    # The pie arm's shares are resolved here for the same reason: its legend
    # labels carry them ("name (NN%)"), so they are layout input, not output.
    # Phase 2809 — a missing or withheld category (``None``) takes no share.
    pie_values: list[float | None] = series[0] if is_pie and m == 1 else []
    pie_total = sum(v for v in pie_values if v is not None)
    # The Phase-638 bounded-v1 guard, unchanged and merely lifted: exactly one
    # series, no negative value, a positive total. A refused pie draws no
    # geometry AND no legend — a legend for a picture that was refused would be
    # a claim about data the drawing declined to show.
    pie_refused = is_pie and (m != 1 or any(v is not None and v < 0.0 for v in pie_values) or pie_total <= 0.0)
    pie_fractions = [(0.0 if v is None else v) / pie_total for v in pie_values] if is_pie and not pie_refused else []
    return _Frame(
        canvas=canvas,
        tick_size=tick_size,
        title_size=title_size,
        subtitle_size=subtitle_size,
        line_height=line_height,
        widest_of=widest_of,
        x_title=x_title,
        y_title=y_title,
        subtitle_band=subtitle_band,
        margin_top=margin_top,
        x_title_suffix=" (UTC)" if is_instant and spec.x_title is not None else "",
        y_title_suffix=_scale_words(v_axis.scale),
        y2_title_suffix="" if right is None else _scale_words(right.scale),
        y_tick_label_text=y_tick_label_text,
        plot_x0=plot_x0,
        y2_title=y2_title,
        y2_tick_label_text=y2_tick_label_text,
        y2_band=y2_band,
        pie_values=pie_values,
        pie_refused=pie_refused,
        pie_fractions=pie_fractions,
    )


@dataclass(frozen=True, slots=True)
class _LegendLayout:
    """What the legend-layout stage hands to the stages after it."""

    legend_entries: list[tuple[str, str]]
    legend_swatches: list[Obj]
    #: Whether an entry's swatch is a line.
    line_swatches: list[bool]
    #: What each entry's label draws: ``legend_texts``, or a label whose text is not
    #: known here (a bound or a translated one), as authored.
    legend_labels: list[Value]
    #: Each entry's row and x in a band.
    band_places: list[tuple[int, float]]
    #: The height a ``Top`` band's rows past the first take.
    legend_top_rows_h: float
    #: The entries' packed width and the width there was, when a band overflowed.
    band_overflow: tuple[float, float] | None
    legend_pos: str
    legend_texts: list[str]
    legend_column_w: float
    legend_band_h: float


def _legend_layout(spec: ChartSpec, data: _SeriesData, frm: _Frame, ends_admitted: bool = False) -> _LegendLayout:
    """Stage 5 (``legendLayout``): the legend's entries, placement and measured band."""
    categories = data.categories
    withheld = data.withheld
    plotted = data.plotted
    is_pie = data.is_pie
    tick_size = frm.tick_size
    line_height = frm.line_height
    widest_of = frm.widest_of
    plot_x0 = frm.plot_x0
    pie_values = frm.pie_values
    pie_fractions = frm.pie_fractions
    # The legend's rows in draw order — ``(colour, label)``. TWO sources, ONE
    # shape, which is what Phase 880 unified: the cartesian arms legend their
    # SERIES and only when there is more than one (with a single series the
    # title already names it — the pre-880 rule, preserved exactly), while the
    # pie arm legends its CATEGORIES, which is why a single-series pie legends
    # and a single-series bar does not. Before this phase these were two
    # separate emitters with two separate constant sets, and only one of them
    # could honour a position.
    #
    # Phase 2809 (D38) — on the pie a MISSING category has no entry at all (a
    # ``0%`` entry would be the zero the gap rule removes), and a WITHHELD one has
    # the entry ``name (withheld)``, whose outlined swatch IS the datum's
    # placeholder. Each entry's swatch paint rides beside it in ``legend_swatches``.
    legend_entries: list[tuple[str, str]] = []
    legend_swatches: list[Obj] = []
    if is_pie:
        for i, f in enumerate(pie_fractions):
            if withheld[i]:
                legend_entries.append((_colour_for(i), f"{categories[i]} ({_WITHHELD_WORD})"))
                legend_swatches.append(
                    _withheld_tip(
                        _with_mark(_withheld_style(), f"{plotted[0].field}|{categories[i]}"),
                        plotted[0].words,
                        categories[i],
                    )
                )
            elif pie_values[i] is not None:
                # Routed through the canonical formatter (Phase 876) — one rounding
                # + rendering rule for every number this module prints. A share is
                # a whole percent, so the shipped ``NN%`` shape is unchanged.
                legend_entries.append(
                    (_colour_for(i), f"{categories[i]} ({_format_value(None, 1.0, False, 1.0, f * 100.0)}%)")
                )
                legend_swatches.append(_style_fill(_colour_for(i)))
    line_swatches = [False] * len(legend_entries)
    # Phase 3126 — a series is legended when there is another beside it, or when its name
    # must say a role or an axis. Where the chart draws more than one kind of mark, or a
    # role a line shows by its stroke, a line's swatch is a line.
    if not is_pie and (len(plotted) > 1 or any(s.qualifier != "" for s in plotted)):
        lines_told = len({s.kind for s in plotted}) > 1 or any(s.role != "Actual" for s in plotted)
        line_swatches = [lines_told and s.kind == "Line" for s in plotted]
        legend_entries = [(_colour_for(j), s.words) for j, s in enumerate(plotted)]
        legend_swatches = [
            s.line_style(_colour_for(j)) if line_swatches[j] else s.fill_style(_colour_for(j))
            for j, s in enumerate(plotted)
        ]
    # The placement the author ASKED FOR: their explicit spec value where there
    # is one, else the host default. With no entries at all the answer is
    # ``None`` whatever either of them said — so an explicit position on a
    # single-series chart still draws nothing and, more to the point, reserves
    # no space.
    if not legend_entries:
        requested_pos = "None"
    elif spec.legend_position is not None and (ends_admitted or spec.legend_position != "EndsWithSeries"):
        requested_pos = spec.legend_position
    else:
        requested_pos = _LEGEND_POSITION_DEFAULT

    def band_entry_width(t: str) -> float:
        """A BAND entry's PITCH: the swatch's label offset, the label's own
        natural width, and the gap before the next entry."""
        return _LEGEND_LABEL_OFFSET_X + _text_width(tick_size, t) + _LEGEND_ENTRY_GAP

    # The width a BAND has to pack into: from the plot's left edge, where the
    # band starts, to the plot's right edge — which on a band arm is the canvas
    # less the right margin, since a band reserves no column and
    # ``legend_column_w`` is 0 there by construction. So the term is not
    # circular, and it is the PLOT's width rather than
    # canvas-minus-declared-margins: the band packs from ``plot_x0``, the
    # AUTOSIZED left margin, not from ``_MARGIN_LEFT``.
    band_available_w = frm.canvas.width - max(_MARGIN_RIGHT, frm.y2_band) - plot_x0

    def bounded_name(budget: float, j: int, t: str) -> str:
        """A name cut to ``budget``. Phase 3126 — it is the NAME that is cut: what follows
        it says which axis or role the colour stands for, and nothing else in the legend
        does."""
        qualifier = "" if is_pie else plotted[j].qualifier
        if qualifier == "" or _text_width(tick_size, t) <= budget:
            return _truncate_to_width(tick_size, budget, t)
        name_budget = max(0.0, budget - _text_width(tick_size, qualifier))
        return _truncate_to_width(tick_size, name_budget, t.removesuffix(qualifier)) + qualifier

    # **The BAND overflow rule (operator decision, 2026-08-18).** An explicit
    # ``Top`` or ``Bottom`` legend whose entries do not pack into one band row
    # FALLS BACK TO THE RIGHT-HAND COLUMN. A band's width is the SUM of its
    # entries, so it runs off the canvas once the names are long enough or
    # numerous enough — and truncating any one name cannot fix a sum, which is
    # why Phase 879's per-entry natural pitch and Phase 880's repositioning both
    # left it standing.
    #
    # The column never loses information, never grows the band unboundedly, and
    # reuses layout that already shipped. Two alternatives were considered and
    # DECLINED: a second row grows the reserved band and moves the plot
    # rectangle with the entry COUNT (chrome sliding under a data refresh); a
    # refusal loses the legend entirely, when the author's intent — a visible
    # legend — is honourable at another edge. So ``Top``/``Bottom`` mean "band
    # if it fits, column if it cannot"; the wire is unchanged.
    #
    # The comparison INCLUDES the last entry's trailing ``_LEGEND_ENTRY_GAP``,
    # exactly as the emitter computes it — that gap is the clearance to the
    # right margin. Strict ``>``, so an exact fit stays a band. And the fallback
    # is UNIFORM: the whole legend moves, never a split across two edges.
    #
    # Phase 3126 — a legend whose names say a role or an axis wraps before it falls back:
    # such names are long, and the column they would need takes the room a right axis has
    # already taken from the plot. The entries fill each row in turn, up to
    # ``_LEGEND_BAND_MAX_ROWS``; a name longer than a row is cut to it.
    wraps = not is_pie and any(s.qualifier != "" for s in plotted)
    band_names = [
        bounded_name(band_available_w - _LEGEND_LABEL_OFFSET_X, j, t) if wraps else t
        for j, (_, t) in enumerate(legend_entries)
    ]
    band_places: list[tuple[int, float]] = []
    band_row, band_x = 0, 0.0
    for t in band_names:
        entry_w = band_entry_width(t)
        if wraps and band_x > 0.0 and band_x + entry_w > band_available_w:
            band_row, band_x = band_row + 1, 0.0
        band_places.append((band_row, plot_x0 + band_x))
        band_x += entry_w
    band_overflow: tuple[float, float] | None = None
    if requested_pos in ("Top", "Bottom") and not (wraps and band_row < _LEGEND_BAND_MAX_ROWS):
        packed = sum(band_entry_width(t) for _, t in legend_entries)
        if packed > band_available_w:
            band_overflow = (packed, band_available_w)
    # The placement actually used.
    legend_pos = "Right" if band_overflow is not None else requested_pos
    # COLUMN arms: the widest label decides the column, bounded by
    # ``_LEGEND_COLUMN_MAX_SHARE`` of the canvas and truncated beyond it — the
    # margin autosizes' posture, adopted for the same reason. A name with no
    # bound is a data problem the layout should report by truncating, not absorb
    # by shrinking the picture.
    legend_name_budget = max(
        0.0, _LEGEND_COLUMN_MAX_SHARE * frm.canvas.width - _LEGEND_LABEL_OFFSET_X - _LEGEND_COLUMN_GAP
    )
    # A BAND arm packs at NATURAL width and never truncates: its overflow is in
    # the SUM, not in one name, so truncating would cost information without
    # fixing anything — a band that cannot pack falls back to the column above.
    legend_texts = (
        [bounded_name(legend_name_budget, j, t) for j, (_, t) in enumerate(legend_entries)]
        if legend_pos in ("Right", "EndsWithSeries")
        else band_names
    )
    # The height of a band's rows past the first.
    band_rows_h = _LEGEND_ROW_PITCH_Y * float(band_row)
    # Names beside the lines' ends (Phase 3127) take a column of their own with no swatch.
    legend_column_w = 0.0
    if legend_pos in ("Right", "EndsWithSeries"):
        swatch_w = _LEGEND_LABEL_OFFSET_X if legend_pos == "Right" else 0.0
        legend_column_w = _r2(_LEGEND_COLUMN_GAP + swatch_w + widest_of(legend_texts))
    # The ``Bottom`` band's height — one line plus its padding, reserved BELOW
    # everything the bottom margin's autosize already accounts for (the x-axis
    # title's line included), so the two computations never contend for the same
    # pixels. The exact mirror of ``subtitle_band`` at the top: one term that
    # shifts the whole band, present only when the arm is.
    legend_band_h = _r2(line_height + _AXIS_LABEL_PADDING + band_rows_h) if legend_pos == "Bottom" else 0.0

    def label_of(j: int, text: str) -> Value:
        authored = None if is_pie or plotted[j].qualifier != "" else plotted[j].label
        return _literal(text) if authored is None or _literal_text_of(authored) is not None else authored

    return _LegendLayout(
        legend_entries=legend_entries,
        legend_swatches=legend_swatches,
        line_swatches=line_swatches,
        legend_labels=[label_of(j, t) for j, t in enumerate(legend_texts)],
        band_places=band_places,
        legend_top_rows_h=band_rows_h if legend_pos == "Top" else 0.0,
        band_overflow=band_overflow,
        legend_pos=legend_pos,
        legend_texts=legend_texts,
        legend_column_w=legend_column_w,
        legend_band_h=legend_band_h,
    )


@dataclass(frozen=True, slots=True)
class _PlotArea:
    """What the plot-area stage hands to the stages after it."""

    plot_x1: float
    plot_w: float
    band_w: float
    centre_x: Callable[[int], float]
    boundary_x: Callable[[int], float]
    tilt_degrees: float
    #: The labels before they were cut to fit: a day's times thinned to those that fit,
    #: with ``""`` for a tick that carries none; and the days beneath them (Phase 3127).
    x_labels_authored: list[str]
    x_days: list[tuple[float, str]]
    x_label_texts: list[str]
    plot_y0: float
    plot_y1: float
    plot_h: float
    y_scale: Callable[[float], float]
    #: The right axis's scale; the left's own with no right axis.
    y2_scale: Callable[[float], float]
    x_scale_raw: Callable[[float], float]
    x_scale: Callable[[float], float]


def _spaced_ticks(
    tick_size: float,
    width: float,
    place_at: Callable[[float], float],
    ticks: Sequence[float],
    text_of: Callable[[float], str],
    day_of: Callable[[float], str] | None,
) -> tuple[list[str], list[tuple[float, str]]]:
    """Ticks' words along an axis that runs across: every tick that can carry its own and
    stand clear of the next, by the smallest stride that lets them, the rest ``""``: an
    unlabelled tick keeps its place. With ``day_of`` a second row under them names the day
    where it changes, kept inside the canvas and clear of the next name too."""

    def day_place(text: str, at: float) -> float:
        half = _text_width(tick_size, text) / 2.0
        return _r2(min(width - half, max(half, place_at(at))))

    def apart(row: list[tuple[float, str]]) -> bool:
        return all(
            (_text_width(tick_size, text_a) + _text_width(tick_size, text_b)) / 2.0 + _AXIS_LABEL_PADDING <= bx - ax
            for (ax, text_a), (bx, text_b) in zip(row, row[1:], strict=False)
        )

    stride = 1
    while True:
        labelled = ticks[::stride]
        days = (
            []
            if day_of is None
            else [
                (day_place(day_of(at), at), day_of(at))
                for k, at in enumerate(labelled)
                if k == 0 or day_of(labelled[k - 1]) != day_of(at)
            ]
        )
        if stride >= len(ticks) or (apart([(place_at(at), text_of(at)) for at in labelled]) and apart(days)):
            return [text_of(at) if k % stride == 0 else "" for k, at in enumerate(ticks)], days
        stride += 1


def _plot_area(
    spec: ChartSpec,
    data: _SeriesData,
    v_axis: _ValueAxis,
    x_axis: _CategoryAxis,
    frm: _Frame,
    legend_box: _LegendLayout,
) -> _PlotArea:
    """Stage 6 (``plotArea``): the plot rectangle, the category label tilt and the scales."""
    categories = data.categories
    n = data.n
    is_temporal = x_axis.is_temporal
    x_nice_lo = x_axis.x_nice_lo
    x_nice_hi = x_axis.x_nice_hi
    x_ticks = x_axis.x_ticks
    x_tick_text = x_axis.x_tick_text
    tick_size = frm.tick_size
    line_height = frm.line_height
    widest_of = frm.widest_of
    margin_top = frm.margin_top
    plot_x0 = frm.plot_x0
    legend_column_w = legend_box.legend_column_w
    legend_band_h = legend_box.legend_band_h
    # Phase 880 — a ``Right`` legend takes its column off the PLOT, not off the
    # right margin: the margin stays the clearance between the legend's widest
    # label and the canvas edge, exactly as it was the clearance to the plot
    # before. Every other placement leaves ``legend_column_w = 0``, so the
    # pre-880 rectangle is recovered term-for-term.
    #
    # Phase 3126 — a right axis's band sits between the plot and that column, or, with
    # no column, takes the place of the margin it is wider than.
    # Names at the lines' ends stand outside the plot, or inside its right edge where a
    # second axis is drawn on it (Phase 3127).
    ends = legend_box.legend_pos == "EndsWithSeries"
    if legend_box.legend_pos == "Right" or (ends and v_axis.right is None):
        plot_x1 = frm.canvas.width - _MARGIN_RIGHT - frm.y2_band - legend_column_w
    else:
        plot_x1 = frm.canvas.width - max(_MARGIN_RIGHT, frm.y2_band)
    plot_w = plot_x1 - plot_x0
    marks_w = plot_w - legend_column_w - _AXIS_LABEL_PADDING if ends and v_axis.right is not None else plot_w
    band_w = marks_w / float(n) if n > 0 else marks_w

    # Phase 3130 (D95) — a bar on a time axis stands over its date, so the axis's first and
    # last dates stand half a slot in from the plot's ends, as the first and last categories
    # of a band axis do, and never more than a quarter of the way.
    inset = marks_w * min(0.25, 0.5 / x_axis.bar_rows) if x_axis.bar_rows > 0 else 0.0
    scale_w = marks_w - 2.0 * inset

    def centre_x(i: int) -> float:
        return _r2(plot_x0 + band_w * (float(i) + 0.5))

    def boundary_x(i: int) -> float:
        """The ``i``th BAND BOUNDARY.

        ``n`` bands have ``n+1`` of them, boundary ``0`` on the y-axis spine and
        boundary ``n`` on the plot's right edge. Phase 903's category tick marks
        land here, where a label lands at ``centre_x``.
        """
        return _r2(plot_x0 + band_w * float(i))

    # ── The x-axis-label ANGLE LADDER (Phase 903, correcting Phase 879) ──
    # The BAND arms label categories; Pie has no x axis at all and Scatter labels
    # numeric x ticks (short by construction, left horizontal). Both of those must
    # contribute NO drop, or their bottom margin — and with it the pie's centre —
    # would move for a decision they never take.
    draws_category_labels = not x_axis.is_numeric_x and not is_temporal and not data.is_pie
    # Phase 882 — a TEMPORAL axis labels its TICKS, and the ladder applies to
    # them: same three rungs, same footprint formula, measured against the TICK
    # PITCH instead of the band pitch. A date label is not short by construction
    # the way a numeric tick is ("15 Jan 26" against "150"), so leaving it
    # always-flat would recreate exactly the overlap the ladder exists to resolve
    # — and reusing the ladder rather than adding a second rule is what keeps one
    # angle policy for the whole x axis.
    temporal_tick_texts = [x_tick_text(t) for t in x_ticks] if is_temporal else []
    # Whether the x axis draws labels the ladder governs at all — the band arms'
    # categories or a temporal axis's ticks. Scatter and Pie: no.
    draws_x_axis_labels = draws_category_labels or is_temporal
    # The pitch the ladder measures a label against: a band's width, or — on a
    # temporal axis — the SMALLEST pixel gap between consecutive ticks, since
    # calendar gaps are not uniform (28 to 31 days a month) and the tightest pair
    # is the one that has to fit. Computable here because it needs ``plot_w``
    # only, which the left margin has already fixed: the acyclicity Phase 879
    # established survives intact, with nothing reading the bottom margin the
    # ladder is about to decide.
    if not is_temporal:
        x_label_pitch = band_w
    elif len(x_ticks) < 2:
        x_label_pitch = plot_w
    else:
        span = x_nice_hi - x_nice_lo
        min_gap = span
        for a, b in zip(x_ticks[:-1], x_ticks[1:], strict=True):
            min_gap = min(min_gap, b - a)
        x_label_pitch = scale_w * min_gap / span

    def x_scale_raw(v: float) -> float:
        """The x-scale before rounding. Split out by Phase 882 so the bar arms can
        derive an UNROUNDED slot origin from it: rounding a centre and then
        subtracting half a width would round twice, and the band arms' goldens pin
        the single-rounding form."""
        return plot_x0 + inset + (v - x_nice_lo) / (x_nice_hi - x_nice_lo) * scale_w

    x_times: list[str] | None = None
    x_days: list[tuple[float, str]] = []
    if x_axis.x_clock is not None:
        # Times within a day take two rows: the times, and under the first of each day the
        # day's name, so no two midnights look alike (Phase 3127).
        x_times, x_days = _spaced_ticks(tick_size, frm.canvas.width, x_scale_raw, x_ticks, *x_axis.x_clock)
    # The labels the ladder decides on, AS AUTHORED (see below).
    x_labels_authored = x_times if x_times is not None else temporal_tick_texts if is_temporal else categories

    # A rotated label's footprint ALONG the axis is w·cos θ + h·sin θ. At 0° that
    # is the bare width (cos 0 = 1, sin 0 = 0, both exact on every IEEE-754 host,
    # so the flat rung needs no special case); at 90° the width term vanishes, so
    # the vertical rung takes one line height per label at any count — which is
    # why it is terminal.
    def along_axis_footprint(deg: float, w: float) -> float:
        return w * math.cos(math.radians(deg)) + line_height * math.sin(math.radians(deg))

    # THREE RUNGS, ONE PREDICATE, applied to the WIDEST label and therefore
    # UNIFORMLY to the axis: flat while every label fits its band, 30° when it
    # does not, vertical when 30° no longer packs either. Deciding on the widest
    # label rather than per-label is what keeps an axis from mixing angles.
    #
    # Decided on the labels AS AUTHORED (``x_labels_authored``, not the
    # truncated ``x_label_texts``): the truncation budget below is a function of
    # the angle, so reading truncated text here would be circular as well as
    # wrong.
    widest_x_label = widest_of(x_labels_authored)

    def packs_at(deg: float) -> bool:
        return along_axis_footprint(deg, widest_x_label) <= x_label_pitch

    if not draws_x_axis_labels or n == 0 or _LABEL_TILT_DEGREES <= 0.0 or x_times is not None:
        # A zero angle is FLAT-ALWAYS, not "the ladder with a flat rung": a host
        # that zeroed it named the one rotation the ladder may use, so escalating
        # past it to vertical would override an explicit choice with a computed
        # one.
        tilt_degrees = 0.0
    elif packs_at(0.0):
        tilt_degrees = 0.0
    elif packs_at(_LABEL_TILT_DEGREES):
        tilt_degrees = _LABEL_TILT_DEGREES
    else:
        tilt_degrees = _VERTICAL_TILT_DEGREES
    # ── Bottom margin ──
    # Below the plot, top to bottom: the label offset, the tilted label's drop
    # (w·sin θ), the padding, the x-axis title's own LINE (its offset measures
    # to its BASELINE, so the glyphs above it need reserving separately), and
    # that offset. Same ceiling-then-truncate posture as the left margin.
    sin_tilt = math.sin(math.radians(tilt_degrees))
    bottom_ceiling = _MARGIN_BOTTOM_MAX_SHARE * frm.canvas.height
    drop_ceiling = max(
        0.0,
        bottom_ceiling - _CATEGORY_LABEL_OFFSET_Y - _AXIS_LABEL_PADDING - line_height - _AXIS_TITLE_BOTTOM_OFFSET,
    )
    category_text_budget = drop_ceiling / sin_tilt if sin_tilt > 0.0 else math.inf
    # The x labels as DRAWN — the ladder's own labels, bounded by the drop
    # ceiling. Empty on the arms that draw none, so their bottom margin is unmoved
    # (Scatter's short numeric ticks are emitted separately, flat).
    x_label_texts = (
        [_truncate_to_width(tick_size, category_text_budget, c) for c in x_labels_authored]
        if draws_x_axis_labels
        else []
    )
    required_bottom = (
        _CATEGORY_LABEL_OFFSET_Y
        + sin_tilt * widest_of(x_label_texts)
        + (line_height if x_times is not None else 0.0)
        + _AXIS_LABEL_PADDING
        + line_height
        + _AXIS_TITLE_BOTTOM_OFFSET
    )
    # Phase 880 — the ``Bottom`` legend's band is ADDED to the autosized margin
    # rather than competing inside its ceiling: the ceiling exists to stop
    # LABELS eating the plot, and the legend is not a label. So the picture
    # shrinks by the band, and the tilt escalation still sees the budget it had.
    margin_bottom = _r2(legend_band_h + max(_MARGIN_BOTTOM, min(bottom_ceiling, required_bottom)))
    plot_y0 = _r2(margin_top + legend_box.legend_top_rows_h)
    plot_y1 = frm.canvas.height - margin_bottom
    plot_h = plot_y1 - plot_y0

    def scale_over(axis: _ValueAxis) -> Callable[[float], float]:
        place = axis.place
        lo, hi = place(axis.nice_lo), place(axis.nice_hi)
        return lambda v: _r2(plot_y1 - (place(v) - lo) / (hi - lo) * plot_h)

    y_scale = scale_over(v_axis)

    def x_scale(v: float) -> float:
        return _r2(x_scale_raw(v))

    return _PlotArea(
        plot_x1=plot_x1,
        plot_w=plot_w,
        band_w=band_w,
        centre_x=centre_x,
        boundary_x=boundary_x,
        tilt_degrees=tilt_degrees,
        x_labels_authored=x_labels_authored,
        x_days=x_days,
        x_label_texts=x_label_texts,
        plot_y0=plot_y0,
        plot_y1=plot_y1,
        plot_h=plot_h,
        y_scale=y_scale,
        y2_scale=y_scale if v_axis.right is None else scale_over(v_axis.right),
        x_scale_raw=x_scale_raw,
        x_scale=x_scale,
    )


@dataclass(frozen=True, slots=True)
class _AxisChrome:
    """What the axis-chrome stage hands to the stages after it."""

    gridlines: list[Value]
    x_gridlines: list[Value]
    zero_line: list[Value]
    axes: list[Value]
    tick_marks: list[Value]
    y_tick_labels: list[Value]
    x_labels: list[Value]
    axis_titles: list[Value]

    def painted(self) -> list[Value]:
        """The chrome beneath the marks, in the order it is painted."""
        return (
            self.gridlines
            + self.x_gridlines
            + self.zero_line
            + self.axes
            + self.tick_marks
            + self.y_tick_labels
            + self.x_labels
            + self.axis_titles
        )


def _axis_chrome(
    spec: ChartSpec,
    data: _SeriesData,
    v_axis: _ValueAxis,
    x_axis: _CategoryAxis,
    frm: _Frame,
    legend_box: _LegendLayout,
    plot: _PlotArea,
) -> _AxisChrome:
    """Stage 7 (``axisChrome``): gridlines, axes, the zero line, tick marks, tick and category labels and
    the axis titles.
    """
    n = data.n
    nice_lo = v_axis.nice_lo
    nice_hi = v_axis.nice_hi
    ticks = v_axis.ticks
    y_unit_label = v_axis.y_unit_label
    is_temporal = x_axis.is_temporal
    is_continuous_x = x_axis.is_continuous_x
    x_ticks = x_axis.x_ticks
    x_tick_text = x_axis.x_tick_text
    tick_size = frm.tick_size
    x_title = frm.x_title
    y_title = frm.y_title
    y_tick_label_text = frm.y_tick_label_text
    plot_x0 = frm.plot_x0
    legend_band_h = legend_box.legend_band_h
    plot_x1 = plot.plot_x1
    plot_w = plot.plot_w
    centre_x = plot.centre_x
    boundary_x = plot.boundary_x
    tilt_degrees = plot.tilt_degrees
    x_label_texts = plot.x_label_texts
    plot_y0 = plot.plot_y0
    plot_y1 = plot.plot_y1
    plot_h = plot.plot_h
    y_scale = plot.y_scale
    x_scale = plot.x_scale
    # ── Cartesian chrome (painter's order pieces) ──
    grid_style = _style_stroke_ink(_GRID_OPACITY, 1.0)
    axis_stroke_style = _style_stroke_ink(_AXIS_OPACITY, 1.0)
    gridlines: list[Value] = [_line(_r2(plot_x0), y_scale(t), _r2(plot_x1), y_scale(t), grid_style) for t in ticks]
    # Vertical gridlines — wherever the x axis is CONTINUOUS (Phase 875 for
    # Scatter, extended to the temporal axis by Phase 882). A continuous scale has
    # readable x positions, so a reader traces a point back to an x value the same
    # way the horizontal grid lets them trace a y value. A BAND x-axis has no such
    # positions to trace (a category is a label, not a magnitude), so a vertical
    # rule there would be decoration. Stating it as "continuous" rather than
    # "Scatter" is what let the temporal axis inherit the behaviour instead of
    # re-deciding it — including on a temporal BAR chart, where the rules read as
    # date guides through the bars rather than as chrome.
    x_gridlines: list[Value] = (
        [_line(x_scale(t), _r2(plot_y0), x_scale(t), _r2(plot_y1), grid_style) for t in x_ticks]
        if is_continuous_x
        else []
    )
    # Zero baseline — only when the domain CROSSES zero, where the sign of a
    # value is a reading of the chart and the zero line is what the reader
    # measures against. Drawn at axis strength, over the ordinary gridline it
    # shares a y with; when the domain does not cross zero the axis spine
    # already IS the baseline and a second rule at the same strength would be
    # noise.
    zero_line: list[Value] = (
        [_line(_r2(plot_x0), y_scale(0.0), _r2(plot_x1), y_scale(0.0), axis_stroke_style)]
        if nice_lo < 0.0 < nice_hi and v_axis.shared_zero
        else []
    )
    axes: list[Value] = [
        _line(_r2(plot_x0), _r2(plot_y0), _r2(plot_x0), _r2(plot_y1), axis_stroke_style),
        _line(_r2(plot_x0), _r2(plot_y1), _r2(plot_x1), _r2(plot_y1), axis_stroke_style),
    ]
    # Phase 3126 (D90) — the right axis has a spine, ticks, labels and a title of its own,
    # and no gridline: a reader traces every mark on the left axis's, and the two sets of
    # ticks are level (``_levelled_domains``).
    right = v_axis.right
    right_ticks = [] if right is None else right.ticks
    y2_scale = plot.y2_scale
    if right is not None:
        axes.append(_line(_r2(plot_x1), _r2(plot_y0), _r2(plot_x1), _r2(plot_y1), axis_stroke_style))
    # Outside tick marks — outside the plot on both axes, so the plot area
    # stays ink-free and the marks tie each label to its position. y marks
    # come first, then x marks. Suppressed entirely when `_TICK_MARK_LENGTH`
    # is not positive.
    #
    # BAND vs CONTINUOUS (Phase 903). Where the axis is CONTINUOUS a tick marks a
    # VALUE and sits at it: the y axis, and Scatter's numeric x. Where it is a
    # BAND axis a tick DELIMITS a group, so the n+1 marks land on the band
    # BOUNDARIES and the label stays centred between two of them — the
    # category-axis convention, and the honest one: a category has an extent, not
    # a position, so a mark under its centre claims a coordinate the axis does
    # not have.
    if _TICK_MARK_LENGTH <= 0.0:
        tick_marks: list[Value] = []
    else:
        y_marks: list[Value] = [
            _line(_r2(plot_x0 - _TICK_MARK_LENGTH), y_scale(t), _r2(plot_x0), y_scale(t), axis_stroke_style)
            for t in ticks
        ]

        def _x_mark(x: float) -> Value:
            return _line(x, _r2(plot_y1), x, _r2(plot_y1 + _TICK_MARK_LENGTH), axis_stroke_style)

        if is_continuous_x:
            x_marks: list[Value] = [_x_mark(x_scale(t)) for t in x_ticks]
        elif n == 0:
            x_marks = []
        else:
            x_marks = [_x_mark(boundary_x(i)) for i in range(n + 1)]
        y2_marks: list[Value] = [
            _line(_r2(plot_x1), y2_scale(t), _r2(plot_x1 + _TICK_MARK_LENGTH), y2_scale(t), axis_stroke_style)
            for t in right_ticks
        ]
        tick_marks = y_marks + x_marks + y2_marks
    # y-axis tick labels — right-anchored (End) in the left margin. The text is
    # the margin-bounded one (Phase 879): whatever the margin was sized for is
    # exactly what gets drawn.
    y_tick_labels: list[Value] = [
        _label(
            _r2(plot_x0 - _TICK_LABEL_GAP),
            _r2(y_scale(t) + 4.0),
            _literal(y_tick_label_text(t)),
            _text_style(_LABEL_OPACITY, "End", tick_size, "Normal"),
        )
        for t in ticks
    ]
    y_tick_labels += [
        _label(
            _r2(plot_x1 + _TICK_LABEL_GAP),
            _r2(y2_scale(t) + 4.0),
            _literal(frm.y2_tick_label_text(t)),
            _text_style(_LABEL_OPACITY, "Start", tick_size, "Normal"),
        )
        for t in right_ticks
    ]
    # x-axis labels — band arms label each category under its band centre;
    # Scatter labels its numeric x-ticks along the linear axis (Phase 636).
    #
    # Every category label sits at its band CENTRE — including since Phase 903,
    # when the tick marks moved to the boundaries: the label names the band, the
    # marks delimit it.
    #
    # The ANCHOR follows the ladder's rung. At the FLAT rung a label is
    # Middle-anchored on the band centre (the pre-879 convention, restored). At
    # either ROTATED rung it is End-anchored at the same point and rotated
    # NEGATIVELY (counter-clockwise, against ``rotation``'s clockwise
    # convention): the anchor is the pivot, so the text ENDS under the band
    # centre and runs back down-and-left, reading up-to-the-right into it. The
    # opposite sign would swing the same text up into the plot area. At 90° this
    # degenerates to reading bottom-up. Scatter's numeric ticks stay horizontal
    # + Middle — short by construction, and centred on their value.
    #
    # Phase 882 — a TEMPORAL axis's labels sit at their TICKS (not at a band
    # centre, because there are no bands) and take the ladder's rung and anchor
    # exactly as the band arms do. So one expression covers "centred at the
    # position the label names" on both, and the only thing that differs is which
    # positions those are.
    x_label_style = (
        _text_style(_LABEL_OPACITY, "End", tick_size, "Normal", _r2(-tilt_degrees))
        if tilt_degrees > 0.0
        else _text_style(_LABEL_OPACITY, "Middle", tick_size, "Normal")
    )
    if x_axis.is_numeric_x and x_axis.x_clock is None:
        x_labels: list[Value] = [
            _label(
                x_scale(t),
                _r2(plot_y1 + _CATEGORY_LABEL_OFFSET_Y),
                _literal(x_tick_text(t)),
                _text_style(_LABEL_OPACITY, "Middle", tick_size, "Normal"),
            )
            for t in x_ticks
        ]
    elif is_temporal:
        x_labels = [
            _label(
                x_scale(t),
                _r2(plot_y1 + _CATEGORY_LABEL_OFFSET_Y),
                _literal(text),
                x_label_style,
            )
            for t, text in zip(x_ticks, x_label_texts, strict=True)
            if text != ""
        ]
        days_y = _r2(plot_y1 + _CATEGORY_LABEL_OFFSET_Y + frm.line_height)
        x_labels += [_label(x, days_y, _literal(day), x_label_style) for x, day in plot.x_days]
    else:
        x_labels = [
            _label(centre_x(i), _r2(plot_y1 + _CATEGORY_LABEL_OFFSET_Y), _literal(c), x_label_style)
            for i, c in enumerate(x_label_texts)
        ]
    # ── Axis titles + the display-unit slot (Phase 878) ──
    #
    # Three rules, and together they retire the hardcoded "Value":
    #
    #   1. NAMES. The x title stays centred under the tick band (where it has
    #      always been); the y title is ROTATED by `-_Y_AXIS_TITLE_DEGREES` in
    #      the left margin, centred on the plot, reading BOTTOM-UP — the
    #      conventional treatment, and the same sign convention the vertical
    #      category labels already use. Each falls back to its capitalised field
    #      name, so an axis is never nameless.
    #
    #   2. UNITS KEEP THEIR OWN SLOT. The top-left label states the Phase-876
    #      display unit and NOTHING else: with no scaling in play it is not
    #      drawn at all, where it previously fell back to the literal "Value" —
    #      a word naming neither the measure nor its unit, printed on every
    #      chart in the corpus. Composing the unit INTO the rotated title
    #      ("Revenue (Millions of £)") was the alternative and was rejected:
    #      that concatenation is only expressible when the title is a literal,
    #      so a bound or i18n title would silently fall back to a different
    #      layout — and a layout rule with a shape that depends on which text
    #      source an author reached for is not a rule. Two slots, always the
    #      same two, is what stays total.
    #
    #   3. DEDUPE. An explicit subtitle SUPPRESSES the unit slot. The subtitle
    #      is the author's own place to say "£m", and the machine restating it
    #      two lines away is exactly the clutter this rule exists to prevent —
    #      so the author's sentence wins. PRESENCE is the whole test: no string
    #      comparison, which is what keeps the rule total over every text-source
    #      arm and identical on every host.
    #
    # A SELF-EVIDENT DATE AXIS SUPPRESSES ITS DEFAULT TITLE — an axis reading
    # "Jan Feb Mar" does not need the word "Month" beneath it. The rule is
    # recorded here and is WIRED when the temporal axis lands: nothing in the
    # lowering can currently tell a date column from a string one, and inferring
    # it from the label text would be a guess dressed as a rule. It will apply
    # to the FALLBACK only — an explicit x title is the author overriding the
    # default, and always draws.
    axis_titles: list[Value] = []
    if x_title is not None:
        axis_titles.append(
            _label(
                _r2((plot_x0 + plot_x1) / 2.0),
                # Phase 880 — the x title rides ABOVE a ``Bottom`` legend band,
                # keeping its own inset from whatever is beneath it.
                # ``legend_band_h`` is 0 on every other arm, so the pre-880
                # baseline is unchanged.
                _r2(frm.canvas.height - legend_band_h - _AXIS_TITLE_BOTTOM_OFFSET),
                _bound_text(tick_size, plot_w, x_title, frm.x_title_suffix),
                _text_style(None, "Middle", tick_size, "Normal"),
            )
        )
    if y_title is not None:
        # Middle-anchored at the plot's vertical centre: the anchor is the
        # pivot, so the rotated text stays centred on the axis it names,
        # whatever its length. The x is measured from the CANVAS edge, not the
        # autosized margin, so the title does not slide as tick widths change.
        axis_titles.append(
            _label(
                _r2(_Y_AXIS_TITLE_OFFSET_X),
                _r2((plot_y0 + plot_y1) / 2.0),
                _bound_text(tick_size, plot_h, y_title, frm.y_title_suffix),
                _text_style(None, "Middle", tick_size, "Normal", _r2(-_Y_AXIS_TITLE_DEGREES)),
            )
        )
    if y_unit_label != "" and spec.subtitle is None:
        axis_titles.append(
            _label(
                _r2(8.0),
                _r2(plot_y0 - 12.0),
                _literal(y_unit_label),
                _text_style(None, "Start", tick_size, "Normal"),
            )
        )
    # Phase 3126 — the right axis's title and unit mirror the left's about the plot: the
    # title turned the other way, so its glyphs stand towards the canvas edge as the
    # left's do, and the unit ending where the left's begins. A subtitle does not suppress
    # THIS unit: it states the chart's one unit, and a chart with a right axis has two.
    outer_x = plot_x1 + frm.y2_band if legend_box.legend_pos == "Right" else frm.canvas.width
    if frm.y2_title is not None:
        axis_titles.append(
            _label(
                _r2(outer_x - _Y_AXIS_TITLE_OFFSET_X),
                _r2((plot_y0 + plot_y1) / 2.0),
                _bound_text(tick_size, plot_h, frm.y2_title, frm.y2_title_suffix),
                _text_style(None, "Middle", tick_size, "Normal", _r2(_Y_AXIS_TITLE_DEGREES)),
            )
        )
    if right is not None and right.y_unit_label != "":
        axis_titles.append(
            _label(
                _r2(outer_x - 8.0),
                _r2(plot_y0 - 12.0),
                _literal(right.y_unit_label),
                _text_style(None, "End", tick_size, "Normal"),
            )
        )
    return _AxisChrome(
        gridlines=gridlines,
        x_gridlines=x_gridlines,
        zero_line=zero_line,
        axes=axes,
        tick_marks=tick_marks,
        y_tick_labels=y_tick_labels,
        x_labels=x_labels,
        axis_titles=axis_titles,
    )


@dataclass(frozen=True, slots=True)
class _SeriesMarks:
    """What the series-marks stage hands to the stages after it."""

    x_centre: Callable[[int], float]
    #: Whether the chart's bars are one stack to a category, which takes the band's middle
    #: rather than a slot of a group.
    one_stack: bool
    #: The distance between two slots' centres: the band's own for ``one_stack``.
    slot_pitch: float
    slot_w: float
    slot_x: Callable[[int, int], float]
    series_shapes: list[Value]


def _bar_caps(data: _SeriesData, marks: _SeriesMarks) -> list[tuple[int, float, float]]:
    """Every bar's cap: its series, its slot's middle and the value it ends at. A stack has
    one, its TOTAL — the value the whole bar's height means — and a category with no drawn
    segment (Phase 2809) has none. A stack of shares always ends at 100%, so it has no cap
    to write (Phase 3126)."""
    caps: list[tuple[int, float, float]] = []
    for slot, members in enumerate(data.slots):
        if data.normalized and data.plotted[members[0]].stacked:
            continue
        for i in range(data.n):
            drawn = [span for j in members if (span := data.spans[j][i]) is not None]
            if drawn:
                caps.append((members[0], marks.slot_x(i, slot) + marks.slot_w / 2.0, drawn[-1][1]))
    return caps


def _series_marks(
    spec: ChartSpec, data: _SeriesData, v_axis: _ValueAxis, x_axis: _CategoryAxis, frm: _Frame, plot: _PlotArea
) -> _SeriesMarks:
    """Stage 8 (``seriesMarks``): the bar slot geometry and every kind's series shapes."""
    categories = data.categories
    names = data.names
    n = data.n
    withheld = data.withheld
    series = data.series
    m = data.m
    plotted = data.plotted
    slots = data.slots
    spans = data.spans
    intervals = data.intervals
    size_field = data.size_field
    sizes = data.sizes
    path_keys = data.path_keys
    datum_tip = v_axis.datum_tip
    datum_tip_with = v_axis.datum_tip_with
    series_tip = v_axis.series_tip
    is_temporal = x_axis.is_temporal
    x_values = x_axis.x_values
    plot_x0 = frm.plot_x0
    band_w = plot.band_w
    centre_x = plot.centre_x
    y_scale = plot.y_scale
    x_scale_raw = plot.x_scale_raw
    x_scale = plot.x_scale
    # ── Where a datum sits along x (Phase 882) ───────────────────────────────
    #
    # ONE pair of expressions the series geometry reads, and the band-vs-value
    # difference lives here and nowhere else. On a band axis a datum sits at its
    # band's INDEX; on a temporal axis it sits at its DATE — the same datum, a
    # different question asked of the axis.
    #
    # The temporal slot keeps ``band_w`` as its PITCH — ``plot_w / n``, the average
    # spacing — so a bar's thickness is decided by the same expression on both
    # axes and a monthly bar chart looks like a bar chart rather than like a
    # sequence of hairlines. With irregular dates two slots can overlap; that is
    # honest, because the bars are at their true positions and the overlap is the
    # data's, not the layout's. ``_BAR_MAX_THICKNESS`` already bounds the other
    # direction.

    def x_centre(i: int) -> float:
        """The x a datum's mark centres on."""
        return x_scale(x_values[i]) if is_temporal else centre_x(i)

    def slot_origin_x(i: int) -> float:
        """The UNROUNDED left edge of the slot a datum's bar geometry lays out in.
        Unrounded because the bar arms round once, at the end — the band form is
        ``plot_x0 + band_w·i`` character-for-character, so every band golden is
        unmoved."""
        if is_temporal:
            return x_scale_raw(x_values[i]) - band_w / 2.0
        return plot_x0 + band_w * float(i)

    # ── Bar geometry ──
    #
    # Stated once (Phase 881) because the cap labels have to land on the SAME caps the
    # rectangles draw: one expression per quantity, so a label and its bar cannot disagree
    # about where the bar is. A category's bars stand in SLOTS (Phase 3126,
    # ``_SeriesData.slots``), the group's width split between them; a chart whose only slot
    # is a stack has no group to split.
    bar_group_w = band_w * _BAR_GROUP_WIDTH_FRACTION
    one_stack = len(slots) == 1 and plotted[slots[0][0]].stacked
    slot_sub_w = bar_group_w / float(len(slots)) if slots else bar_group_w
    slot_w = _bar_thickness(slot_sub_w)
    # A histogram's bar (Phase 3127) is its bin, less the sliver that parts it from the next.
    bins = data.bins
    if bins:
        bin_w = x_scale_raw(bins[0][1]) - x_scale_raw(bins[0][0])
        slot_w = _r2(max(1.0, bin_w - _HISTOGRAM_BAR_GAP))

    def slot_x(i: int, slot: int) -> float:
        if bins:
            return _r2(x_scale_raw(bins[i][0]) + _HISTOGRAM_BAR_GAP / 2.0)
        if one_stack:
            return _r2(slot_origin_x(i) + (band_w - slot_w) / 2.0)
        # Centre the (possibly capped) bar in its own sub-slot, so a cap takes
        # air off BOTH sides and the group stays symmetric about the band centre.
        origin = slot_origin_x(i) + (band_w - bar_group_w) / 2.0 + float(slot) * slot_sub_w
        return _r2(origin + (slot_sub_w - slot_w) / 2.0)

    # ── The WITHHELD placeholder (Phase 2809, D38) ──
    #
    # An outlined square of ``_WITHHELD_MARK_SIZE``, centred on the zero line: a
    # fixed size, so no height implies a value. ``x`` and ``w`` are the slot it
    # spans — a grouped bar's own slot, a stacked bar's slot split between its
    # series, or one square per series side by side on the point arms. It carries
    # the datum's OWN mark identity, so a click on it resolves the withheld row.
    def baseline_on(axis: _ValueAxis, at: Callable[[float], float]) -> float:
        """What a mark of the axis stands on: zero, or the plot's lower edge where the axis
        does not reach it (Phase 3127)."""
        reaches_zero = axis.nice_lo <= 0.0 <= axis.nice_hi
        logarithm = axis.scale is not None and axis.scale.get("$type") == "Log10"
        return at(0.0) if reaches_zero and not logarithm else _r2(plot.plot_y1)

    zero_y = baseline_on(v_axis, y_scale)

    def withheld_mark(
        x: float, y: float, w: float, s: _PlottedSeries, category_key: str, name: str | None = None
    ) -> Obj:
        return _rectangle(
            _r2(x),
            _r2(y - _WITHHELD_MARK_SIZE / 2.0),
            _r2(w),
            _WITHHELD_MARK_SIZE,
            None,
            _withheld_tip(_with_mark(_withheld_style(), f"{s.field}|{category_key}"), s.words, name or category_key),
        )

    # The series with no bar slot, whose placeholders stand at the point.
    point_series = [s for s in plotted if s.kind != "Bar"]
    # Phase 3126 — beside bars, whose own placeholders are on the zero line, the point
    # placeholders stand one square above it, so neither hides the other.
    strip_y = zero_y - _WITHHELD_MARK_SIZE - _STACK_SEGMENT_GAP if slots else zero_y

    def withheld_strips(centre_of: Callable[[int], float | None], key_of: Callable[[int], str]) -> list[Value]:
        """The point arms' placeholders, after their series (painter's order): one
        square per such series, side by side and centred on the datum's x."""
        out: list[Value] = []
        for i in range(n):
            if not withheld[i]:
                continue
            cx = centre_of(i)
            if cx is None:
                continue
            left = cx - float(len(point_series)) * _WITHHELD_MARK_SIZE / 2.0
            out.extend(
                withheld_mark(left + float(j) * _WITHHELD_MARK_SIZE, strip_y, _WITHHELD_MARK_SIZE, s, key_of(i))
                for j, s in enumerate(point_series)
            )
        return out

    def scale_of(j: int) -> Callable[[float], float]:
        """Phase 3126 — the scale of the axis a series is read against."""
        return plot.y2_scale if plotted[j].secondary else y_scale

    def axis_of(j: int) -> _ValueAxis:
        return v_axis.right if plotted[j].secondary and v_axis.right is not None else v_axis

    # ── The interval (Phase 2654, D39) ──
    #
    # An ERROR BAR on the per-datum marks (Bar, Scatter): a stem and two caps in the axis
    # ink, after the mark it qualifies. A BAND on the series marks (Line, Area): one
    # translucent polygon per run of present intervals, BEHIND the one series of a chart
    # that declares it, and over the lines where a series states its own (Phase 3126).
    interval_ink = _style_stroke_ink(_AXIS_OPACITY, _REFERENCE_STROKE_WIDTH)

    def error_bar(j: int, cx: float, i: int) -> list[Value]:
        iv = intervals[j][i]
        if iv is None:
            return []
        lo, hi = iv
        x = _r2(cx)
        y_lo, y_hi = scale_of(j)(lo), scale_of(j)(hi)
        half = _INTERVAL_CAP_WIDTH / 2.0
        ink = axis_of(j).interval_tip(interval_ink, plotted[j].words, categories[i], lo, hi)
        return [
            _line(x, y_hi, x, y_lo, ink),
            _line(_r2(cx - half), y_lo, _r2(cx + half), y_lo, ink),
            _line(_r2(cx - half), y_hi, _r2(cx + half), y_hi, ink),
        ]

    def edge_of(j: int, ends: Sequence[tuple[float, float] | None], end: int, first: int, last: int) -> _Trace:
        """One end of a run of spans on their series' axis, in row order."""
        points = [(x_centre(i), scale_of(j)(_interval_end(ends[i], end))) for i in range(first, last + 1)]
        return _trace_through(spec.curve, points)

    def interval_bands() -> list[Value]:
        out: list[Value] = []
        for j, s in enumerate(plotted):
            if s.kind == "Bar":
                continue
            style = _with_tip(
                _style_fill_opacity(_colour_for(j), _INTERVAL_BAND_OPACITY),
                f"{s.words}{_TIP_SEPARATOR}{_INTERVAL_WORD}",
            )
            ends = intervals[j]
            for first, last in _present_runs(n, _present_in(ends)):
                out.append(_trace_band(edge_of(j, ends, 1, first, last), edge_of(j, ends, 0, first, last), style))
        return out

    # ── Bars (Phase 637, 875; by slot since Phase 3126) ──
    #
    # A bar runs from its span's start to its end: zero to the value, or a stack's running
    # sums either side of it. In a stack each segment is shortened by
    # ``_STACK_SEGMENT_GAP`` on the side facing the next one, so the boundaries read as
    # gaps rather than colour changes (Phase 875) — and only where another DRAWN segment
    # follows (Phase 2809: a missing one draws nothing), so the stack's outer tip keeps its
    # full height and the total stays honest. ``max 0`` covers a segment thinner than the
    # gap. A withheld category's slot is split evenly between its series (Phase 2809).
    def bars() -> list[Value]:
        out: list[Value] = []
        for slot, members in enumerate(slots):
            share_w = slot_w / float(len(members))
            for i in range(n):
                bx = slot_x(i, slot)
                for k, j in enumerate(members):
                    s = plotted[j]
                    if withheld[i]:
                        base = baseline_on(axis_of(j), scale_of(j))
                        out.append(withheld_mark(bx + float(k) * share_w, base, share_w, s, categories[i], names[i]))
                        continue
                    span = spans[j][i]
                    if span is None:
                        continue
                    y0, y1 = scale_of(j)(span[0]), scale_of(j)(span[1])
                    followed = any(spans[later][i] is not None for later in members[k + 1 :])
                    gap = _STACK_SEGMENT_GAP if followed else 0.0
                    # Phase 883 — a stack SEGMENT's tip carries its OWN series value, never
                    # the running total: Phase 881 prints the stack TOTAL at the cap and
                    # nothing else.
                    style = _with_mark(s.fill_style(_colour_for(j)), f"{s.field}|{categories[i]}")
                    out.append(
                        _rectangle(
                            bx,
                            _r2(min(y0, y1) + (gap if y1 < y0 else 0.0)),
                            slot_w,
                            _r2(max(0.0, abs(y1 - y0) - gap)),
                            None,
                            axis_of(j).datum_tip(
                                _with_fact(style, data.facts[j][i]), s.words, names[i], data.shown[j][i] or 0.0
                            ),
                        )
                    )
        return out

    def drawn_runs(j: int) -> list[tuple[int, int]]:
        """The runs of present values long enough to join; a lone one is a marker (Phase 3127)."""
        return [(first, last) for first, last in _present_runs(n, _present_in(spans[j])) if last > first]

    def series_line(j: int, edge: _Trace) -> Value:
        s = plotted[j]
        return _trace_line(edge, series_tip(_with_mark(s.line_style(_colour_for(j)), s.field), s.words))

    # ── Areas (Phase 637) ──
    #
    # One band per run of present values (Phase 2809), under a full-strength edge: closed
    # on the baseline, or in a stack on the boundary below it. Painted in series order,
    # later over earlier; the translucent fill keeps an overlap legible, and the edge keeps
    # each series distinct.
    def areas() -> list[Value]:
        out: list[Value] = []
        for j, s in enumerate(plotted):
            if s.kind != "Area":
                continue
            wash = series_tip(_with_mark(s.wash_style(_colour_for(j)), s.field), s.words)
            for first, last in drawn_runs(j):
                edge = edge_of(j, spans[j], 1, first, last)
                if s.stacked:
                    band = _trace_band(edge, edge_of(j, spans[j], 0, first, last), wash)
                else:
                    band = _trace_band_on(baseline_on(axis_of(j), scale_of(j)), edge, wash)
                out += [band, series_line(j, edge)]
        return out

    def lines() -> list[Value]:
        """One polyline per run of present values (Phase 2809): a gap BREAKS the line
        rather than dropping it to zero."""
        return [
            series_line(j, edge_of(j, spans[j], 1, first, last))
            for j, s in enumerate(plotted)
            if s.kind == "Line"
            for first, last in drawn_runs(j)
        ]

    def markers() -> list[Value]:
        """A point on each drawn value of a line or an area where the chart asks for them,
        and always on one with no neighbour, which no line reaches (Phase 3127)."""
        out: list[Value] = []
        for j, s in enumerate(plotted):
            if s.kind == "Bar":
                continue
            for first, last in _present_runs(n, _present_in(spans[j])):
                if first != last and not spec.markers:
                    continue
                for i in range(first, last + 1):
                    style = _with_mark(s.fill_style(_colour_for(j)), f"{s.field}|{categories[i]}")
                    tip = axis_of(j).datum_tip(style, s.words, categories[i], data.shown[j][i] or 0.0)
                    y = scale_of(j)(_interval_end(spans[j][i], 1))
                    out.append(_circle(x_centre(i), y, _SCATTER_POINT_RADIUS, tip))
        return out

    # ── Series geometry ──
    series_shapes: list[Value] = []
    if _draws_series(spec):
        # Phase 3126 (D90) — ONE painter's order whatever the chart draws: areas, then
        # bars, then lines, then the placeholders of the series that have no bar slot. A
        # bar never hides a line and an area never washes over a bar, however the list was
        # written; within a kind the list's own order holds. The intervals follow, except
        # that a band the CHART declares (``interval`` over ``y_fields``) stays behind its
        # one series.
        if spec.series is None:
            series_shapes += interval_bands()
        series_shapes += areas() + bars() + lines() + markers()
        series_shapes += withheld_strips(x_centre, lambda i: categories[i])
        if spec.series is not None:
            series_shapes += interval_bands()
        # Phase 2654 — the error bars, after every bar.
        for slot, members in enumerate(slots):
            for j in members:
                for i in range(n):
                    series_shapes += error_bar(j, slot_x(i, slot) + slot_w / 2.0, i)
    elif spec.kind == "Histogram":
        series_shapes += bars()
    elif spec.kind == "Scatter":
        # Fixed-radius point marks per datum (Phase 636). A missing x or y cell
        # draws NO point (Phase 2809, D38) — a point at 0.0 would be a datum the
        # table never stated; grounded validation makes a non-numeric column loud
        # upstream.
        def x_present(i: int) -> bool:
            return not math.isnan(x_values[i])

        # Phase 2654 (D39) — the SIZE channel: above the floor a point's area is
        # proportional to its size, the largest size drawn taking the maximum
        # radius; a missing or negative size draws no point.
        max_size = max([0.0, *(v for v in sizes if v is not None)])

        def radius_of(i: int) -> float | None:
            if not sizes:
                return _SCATTER_POINT_RADIUS
            sv = sizes[i]
            if sv is None:
                return None
            if max_size > 0.0:
                return _r2(max(_SCATTER_MIN_RADIUS, _SCATTER_MAX_RADIUS * math.sqrt(sv / max_size)))
            return _SCATTER_MIN_RADIUS

        # Phase 2654 (D39) — the PATH channel: each series' points joined in
        # ascending path order (stable); a row on the path whose point is missing
        # or withheld BREAKS it, and a run of one point draws nothing. Painted
        # under the points.
        path_order = sorted(
            (i for i in range(len(path_keys)) if path_keys[i] is not None), key=lambda i: _path_key(path_keys, i)
        )
        for j in range(m):
            colour = _colour_for(j)
            values = series[j]
            yf = plotted[j].field
            for run_first, run_last in _present_runs(len(path_order), _path_vertex(path_order, values, x_values)):
                if run_last <= run_first:
                    continue
                points = [
                    (x_scale(x_values[path_order[k]]), y_scale(_nan_if_none(values[path_order[k]])))
                    for k in range(run_first, run_last + 1)
                ]
                series_shapes.append(_polyline(points, series_tip(_with_mark(_style_stroke(colour, 2.0), yf), yf)))
        for j in range(m):
            colour = _colour_for(j)
            values = series[j]
            yf = plotted[j].field
            for i in range(n):
                pv = values[i]
                radius = radius_of(i)
                if pv is None or not x_present(i) or radius is None:
                    continue
                mark_style = _with_fact(
                    _with_mark(_style_fill(colour), f"{yf}|{_format_num(x_values[i])}"), data.facts[j][i]
                )
                size = sizes[i] if sizes else None
                point_style = (
                    datum_tip(mark_style, yf, categories[i], pv)
                    if size is None
                    else datum_tip_with(
                        mark_style, yf, categories[i], pv, f"{size_field} {_format_value(None, 1.0, False, size, size)}"
                    )
                )
                series_shapes.append(_circle(x_scale(x_values[i]), y_scale(pv), radius, point_style))
        # Phase 2654 — the error bars, after the points.
        for j in range(m):
            for i in range(n):
                if x_present(i):
                    series_shapes += error_bar(j, x_scale(x_values[i]), i)
        # A withheld row keys its placeholder as its point would have been keyed,
        # and a row with no x has no position to draw one at.
        series_shapes.extend(
            withheld_strips(
                lambda i: x_scale(x_values[i]) if x_present(i) else None,
                lambda i: _format_num(x_values[i]),
            )
        )
    return _SeriesMarks(
        x_centre=x_centre,
        one_stack=one_stack,
        slot_pitch=slot_w if bins else band_w if one_stack else slot_sub_w,
        slot_w=slot_w,
        slot_x=slot_x,
        series_shapes=series_shapes,
    )


#: The box a drawn label occupies: ``(x0, y0, x1, y1)``.


def _series_ends(
    data: _SeriesData,
    v_axis: _ValueAxis,
    frm: _Frame,
    legend_box: _LegendLayout,
    plot: _PlotArea,
    marks: _SeriesMarks,
) -> list[Value] | None:
    """Each series' name beside its last drawn point, in its colour (Phase 3127, D91): as
    near that height as a line of text apart from the others allows, and joined to the point
    by a leader where it was moved. ``None`` where the names do not all fit: they go to the
    legend instead, all of them, and none is cut or left out."""
    n = data.n
    pitch = frm.line_height
    ends: list[tuple[float, int, float]] = []
    for j, s in enumerate(data.plotted):
        scale = plot.y2_scale if s.secondary and v_axis.right is not None else plot.y_scale
        last = next((i for i in range(n - 1, -1, -1) if data.spans[j][i] is not None), None)
        if last is not None:
            ends.append((scale(_interval_end(data.spans[j][last], 1)), j, marks.x_centre(last)))
    ends.sort()
    cut = any(name != text for (_, name), text in zip(legend_box.legend_entries, legend_box.legend_texts, strict=True))
    if cut or len(ends) < data.m or len(ends) * pitch > plot.plot_h:
        return None

    label_x = _r2(max(x for _, _, x in ends) + _LEGEND_COLUMN_GAP)
    # Least squares under "one line apart": neighbours that would meet share their mean.
    pools: list[tuple[float, int]] = []
    for k, (y, _, _) in enumerate(ends):
        total, size = y - k * pitch, 1
        while pools and pools[-1][0] / pools[-1][1] > total / size:
            above = pools.pop()
            total, size = above[0] + total, above[1] + size
        pools.append((total, size))
    places = [total / size for total, size in pools for _ in range(size)]
    top = plot.plot_y0 + pitch / 2.0
    lowest = plot.plot_y1 - pitch / 2.0 - (len(ends) - 1) * pitch

    out: list[Value] = []
    for k, (at_y, j, at_x) in enumerate(ends):
        y = _r2(max(top, min(lowest, places[k])) + k * pitch)
        colour = _colour_for(j)
        if abs(y - at_y) > pitch / 2.0 or at_x + _LEGEND_COLUMN_GAP < label_x:
            stroke = _style_stroke(colour, 1.0)
            leader = Obj(stroke.tag, {**stroke.fields, "opacity": _static(_SERIES_END_LEADER_OPACITY)})
            x_from = _r2(at_x + _DATA_LABEL_PADDING + _SCATTER_POINT_RADIUS)
            out.append(_line(x_from, at_y, _r2(label_x - _SCATTER_POINT_RADIUS), y, leader))
        text = _text_style(None, "Start", _TICK_FONT_SIZE, "Normal")
        style = Obj(text.tag, {**text.fields, **_style_fill(colour).fields})
        out.append(_label(label_x, _r2(y + 4.0), legend_box.legend_labels[j], style))
    return out


_LabelBox = tuple[float, float, float, float]


@dataclass(frozen=True, slots=True)
class _AnnotationMarks:
    """What the annotation stage hands to the stages after it."""

    annotation_label_boxes: list[tuple[float, float, float, float]]
    reference_line_shapes: list[Value]
    range_band_shapes: list[Value]
    event_marker_shapes: list[Value]
    annotation_label_shapes: list[Value]


def _annotation_marks(data: _SeriesData, x_axis: _CategoryAxis, frm: _Frame, plot: _PlotArea) -> _AnnotationMarks:
    """Stage 9 (``annotationMarks``): reference lines, range bands, event markers and the annotation
    labels, whose boxes the data labels then yield to.
    """
    reference_lines = data.reference_lines
    value_bands = data.value_bands
    reference_lines_x = data.reference_lines_x
    is_temporal = x_axis.is_temporal
    event_markers = x_axis.event_markers
    x_bands = x_axis.x_bands
    plot_x0 = frm.plot_x0
    plot_x1 = plot.plot_x1
    centre_x = plot.centre_x
    boundary_x = plot.boundary_x
    plot_y0 = plot.plot_y0
    plot_y1 = plot.plot_y1
    y_scale = plot.y_scale
    x_scale = plot.x_scale
    # ``(x0, y0, x1, y1)`` of every admitted annotation label, filled by the
    # annotation pass below, which runs before the data labels are placed.
    annotation_label_boxes: list[tuple[float, float, float, float]] = []
    # ── Annotations (Phase 1490 — §4l) — the marks, then the labels ──────────
    #
    # TWO lists, not one, because §4l's draw order separates them: the lines sit
    # in front of the series (rung 3) and EVERY annotation label is last, above
    # all marks (rung 4). Within each rung the tie is document order inside the
    # case, which is the same order ``<n>`` counts in — so the mark id and the
    # paint order are read off one list and cannot disagree.
    #
    # The order is stated in the design doc, pinned by the goldens, and left to no
    # stylesheet on purpose: in inline SVG z-order IS emission order, so a host
    # that painted these in a different sequence would still produce a valid
    # document showing a different picture, and no schema or validator could see it.
    reference_style = _style_stroke_ink(_REFERENCE_OPACITY, _REFERENCE_STROKE_WIDTH)
    # ``Quiet`` — the vocabulary's own word for subordinate text, and the only
    # label in this lowering that takes it (the visible title is ``Loud``, every
    # other label ``Normal``). An annotation label NAMES a line the picture has
    # already drawn, so it should not compete with the values and the axis names
    # that carry the data; it is also what makes an annotation label identifiable
    # in a lowered drawing at all, since a ``Start``-anchored muted 12px label is
    # otherwise exactly what a Phase-881 endpoint data label is.
    annotation_label_style = _text_style(_LABEL_OPACITY, "Start", _ANNOTATION_LABEL_FONT_SIZE, "Quiet")

    def annotation_label_shapes_for(
        x: float, baseline: float, max_width: float, max_height: float, t: Value
    ) -> list[Value]:
        """An annotation label, under Phase 881's rule and the Phase 1143 text
        contract at once. ``text_fits_box`` is the single predicate and a no-fit is
        a SUPPRESSION — never a clip, never an overlap, never a nudge onto a mark —
        but it can only be asked of a ``Literal`` (a bare string here): the text
        behind a ``Bound`` or an ``I18n`` arm is not known at lowering time, and
        measuring text that is not the text drawn is silently wrong. So a
        non-literal label is admitted on PRESENCE and may overrun, which is the
        same honest boundary the text contract draws for truncation. A suppressed
        label never suppresses its annotation: the line still draws."""
        literal = _literal_text_of(t)
        fits = (
            True
            if literal is None
            else text_fits_box(_ANNOTATION_LABEL_FONT_SIZE, _TEXT_LINE_HEIGHT_FACTOR, max_width, max_height, literal)
        )
        if not fits:
            return []
        lx = _r2(x)
        lb = _r2(baseline)
        # Phase 3194 — the box it occupies, for the data labels to yield to: its
        # measured width, or for a non-literal arm (text unknown here) the whole
        # budget it was admitted against; one line above its baseline.
        w = max_width if literal is None else _text_width(_ANNOTATION_LABEL_FONT_SIZE, literal)
        annotation_label_boxes.append(
            (lx, lb - _text_line_height(_ANNOTATION_LABEL_FONT_SIZE, _TEXT_LINE_HEIGHT_FACTOR), lx + w, lb)
        )
        return [_label(lx, lb, t, annotation_label_style)]

    # Phase 642 identity: ``annotation|<case>|<n>``, with ``<n>`` the
    # document-order index within this case. NOT the value itself — a float has no
    # canonical string form the wire defines, and an ordinal is unique by
    # construction and moved by no data change.
    reference_line_shapes: list[Value] = [
        _line(
            _r2(plot_x0),
            y_scale(v),
            _r2(plot_x1),
            y_scale(v),
            _with_mark(reference_style, f"annotation|reference|{i}"),
        )
        for i, (v, _) in enumerate(reference_lines)
    ]
    reference_line_shapes += [
        # Phase 2654 — the x reference lines: the same line standing across the
        # plot's height at a numeric x, numbered in their own case.
        _line(
            x_scale(v),
            _r2(plot_y0),
            x_scale(v),
            _r2(plot_y1),
            _with_mark(reference_style, f"annotation|referencex|{i}"),
        )
        for i, (v, _) in enumerate(reference_lines_x)
    ]
    # The range bands as PLOT RECTANGLES — ``(index, x0, y0, x1, y1, label)``,
    # ordered by the per-case index both arms were numbered with, so the paint
    # order and the ``annotation|band|<n>`` ids agree by construction rather than
    # by the arms happening to be appended the right way round.
    #
    # EACH BAND SPANS THE OTHER AXIS IN FULL, because the band's claim is about ONE
    # axis: a tolerance band that stopped short of the plot's edge would be
    # asserting something about x it was never given.
    #
    # THE X ARM TAKES PHASE 903'S BOUNDARIES, not its centres — which is where the
    # band differs from the event marker drawn from the same address. A marker is a
    # POSITION and a band is an EXTENT, so "Q2 to Q3" runs from Q2's band START to
    # Q3's band END. On a continuous temporal axis a date IS a position, so the
    # band runs between the two mapped days and there are no boundaries to take.
    range_band_rects: list[tuple[int, float, float, float, float, Value]] = [
        (i, _r2(plot_x0), y_scale(hi), _r2(plot_x1), y_scale(lo), lbl) for i, lo, hi, lbl in value_bands
    ] + [
        (
            i,
            x_scale(float(a)) if is_temporal else boundary_x(a),
            _r2(plot_y0),
            x_scale(float(b)) if is_temporal else boundary_x(b + 1),
            _r2(plot_y1),
            lbl,
        )
        for i, a, b, lbl in x_bands
    ]
    range_band_rects.sort(key=lambda t: t[0])
    # The band's ink: ``currentColor`` as a FILL at ``_BAND_OPACITY``, with no
    # stroke. §4l's prohibition is what makes this one line: the wire carries no
    # colour, no opacity and no edge, so there is nothing here to read off the
    # annotation.
    band_style = _style_fill_opacity(_INK, _BAND_OPACITY)
    range_band_shapes: list[Value] = [
        _rectangle(
            x0,
            y0,
            _r2(x1 - x0),
            _r2(y1 - y0),
            # No corner radius. A band is a region of the SPACE, and a rounded
            # region would read as an object drawn on the chart rather than as
            # part of its ground.
            None,
            _with_mark(band_style, f"annotation|band|{i}"),
        )
        for i, x0, y0, x1, y1, _ in range_band_rects
    ]
    event_style = _style_stroke_ink(_EVENT_OPACITY, _EVENT_STROKE_WIDTH)

    def event_marker_x(i: int) -> float:
        """The x an event marker's line stands at (Phase 1491). PHASE 903'S SPLIT,
        applied to an address rather than to a datum: a BAND axis has no positions,
        only extents, so the marker sits at the band's CENTRE — the same place the
        band's own label sits. A CONTINUOUS axis has positions, so the marker sits
        at the mapped value."""
        at = event_markers[i][0]
        return x_scale(float(at)) if is_temporal else centre_x(at)

    event_marker_shapes: list[Value] = [
        _line(
            event_marker_x(i),
            _r2(plot_y0),
            event_marker_x(i),
            _r2(plot_y1),
            _with_mark(event_style, f"annotation|event|{i}"),
        )
        for i in range(len(event_markers))
    ]
    # The x each event marker's label must not reach — Phase 881's rule applied
    # ALONG X, which is where this member earns its own phase.
    #
    # Markers close together are the normal case (five shocks in a decade land
    # within a few pixels of each other), and the rule is: never overlapped, never
    # nudged across another marker, SUPPRESSED on no fit. So a label's width budget
    # runs to its NEIGHBOUR's line rather than to the plot edge, and the neighbour
    # is the successor in ``(x, document index)`` order — total and stable, so the
    # goldens pin one answer.
    #
    # Two markers on ONE position are legitimate (§4l says so explicitly, which is
    # why identity is an ordinal rather than the address). They fall out of the
    # same rule rather than needing one of their own: the earlier gets a budget of
    # zero and is suppressed, the later runs to the next distinct position.
    event_marker_xs = [event_marker_x(i) for i in range(len(event_markers))]
    event_label_right = _label_right_of(event_marker_xs, plot_x1)
    annotation_label_shapes: list[Value] = []
    for i, (v, lbl) in enumerate(reference_lines):
        if lbl is None:
            continue
        y = y_scale(v)
        baseline = y - _ANNOTATION_LABEL_NUDGE_Y
        room = max(0.0, baseline - plot_y0 - _ANNOTATION_LABEL_PADDING)
        # Phase 3129 (D94) — a reader may leave a handle's line at the top of the axis, and
        # its name goes with it: below the line where no line of text fits above. A line the
        # chart states keeps Phase 1490's rule.
        if i >= data.stated_lines and _text_line_height(_ANNOTATION_LABEL_FONT_SIZE, _TEXT_LINE_HEIGHT_FACTOR) > room:
            baseline = y + _ANNOTATION_LABEL_FONT_SIZE + _ANNOTATION_LABEL_NUDGE_Y
            room = max(0.0, plot_y1 - y - _ANNOTATION_LABEL_PADDING)
        x = plot_x0 + _ANNOTATION_LABEL_OFFSET_X
        annotation_label_shapes += annotation_label_shapes_for(
            x,
            baseline,
            # The width budget runs to the PLOT's right edge: beyond it lies the
            # legend column or the right margin, and a label that ran into either
            # is the collision the gate exists to refuse.
            max(0.0, plot_x1 - x - _ANNOTATION_LABEL_PADDING),
            room,
            lbl,
        )
    # Phase 1491 — the event markers' labels, after the reference lines' and in
    # document order within their own case. Both families are rung 4, so this is a
    # tie inside a rung; ordering by case keeps every pre-1491 golden
    # byte-identical, and §4l's tiebreak is honoured inside each run.
    for i, (_, lbl) in enumerate(event_markers):
        if lbl is None:
            continue
        # AT THE TOP OF THE PLOT, beside the line. Top rather than beside the mark
        # it names, because a vertical marker names no single datum — it names the
        # whole column of the picture — and the top is the one place on that column
        # no series occupies by construction.
        x = event_marker_x(i) + _ANNOTATION_LABEL_OFFSET_X
        baseline = plot_y0 + _ANNOTATION_LABEL_FONT_SIZE + _ANNOTATION_LABEL_NUDGE_Y
        annotation_label_shapes += annotation_label_shapes_for(
            x,
            baseline,
            max(0.0, event_label_right[i] - x - _ANNOTATION_LABEL_PADDING),
            # The vertical budget is the plot's own height: one line always fits
            # it, which is the honest statement — markers collide along X, and that
            # is the axis the gate is really measuring.
            max(0.0, plot_y1 - plot_y0 - _ANNOTATION_LABEL_PADDING),
            lbl,
        )
    # Phase 1492 — the range bands' labels, after the other two cases'. All three
    # are rung 4, so the case order here is a tie inside a rung and is chosen to
    # keep every pre-1492 golden byte-identical.
    for _, bx0, by0, bx1, by1, lbl in range_band_rects:
        if lbl is None:
            continue
        # INSIDE THE BAND'S TOP EDGE, which is one rule serving both arms rather
        # than two placements: the top-left corner of the band's own rectangle is
        # the one point every band has, whichever axis it spans, and it is where a
        # reader looks for the name of a region. Inside and not above, deliberately
        # — a label ABOVE a value band would sit over the series, and a label above
        # an x band would leave the plot entirely.
        x = bx0 + _ANNOTATION_LABEL_OFFSET_X
        baseline = by0 + _ANNOTATION_LABEL_FONT_SIZE + _ANNOTATION_LABEL_NUDGE_Y
        annotation_label_shapes += annotation_label_shapes_for(
            x,
            baseline,
            # BOTH BUDGETS ARE THE BAND'S OWN, not the plot's, and that is what
            # makes this member's gate bite where the other two's do not. A narrow
            # x band is the ordinary case — a fortnight on a decade axis — and its
            # name will not fit inside it. Suppressed, per Phase 881, and the band
            # still draws.
            max(0.0, bx1 - x - _ANNOTATION_LABEL_PADDING),
            max(0.0, by1 - by0 - _ANNOTATION_LABEL_PADDING),
            lbl,
        )
    # Phase 2654 — the x reference lines' labels, last of the rung: at the top of
    # the plot beside the line, the width budget running to the next line (the
    # event markers' rule).
    reference_x_xs = [x_scale(v) for v, _ in reference_lines_x]
    reference_x_right = _label_right_of(reference_x_xs, plot_x1)
    for i, (_, lbl) in enumerate(reference_lines_x):
        if lbl is None:
            continue
        x = reference_x_xs[i] + _ANNOTATION_LABEL_OFFSET_X
        baseline = plot_y0 + _ANNOTATION_LABEL_FONT_SIZE + _ANNOTATION_LABEL_NUDGE_Y
        annotation_label_shapes += annotation_label_shapes_for(
            x,
            baseline,
            max(0.0, reference_x_right[i] - x - _ANNOTATION_LABEL_PADDING),
            max(0.0, plot_y1 - plot_y0 - _ANNOTATION_LABEL_PADDING),
            lbl,
        )
    return _AnnotationMarks(
        annotation_label_boxes=annotation_label_boxes,
        reference_line_shapes=reference_line_shapes,
        range_band_shapes=range_band_shapes,
        event_marker_shapes=event_marker_shapes,
        annotation_label_shapes=annotation_label_shapes,
    )


@dataclass(frozen=True, slots=True)
class _DataLabels:
    """What the data-label stage hands to the stages after it."""

    data_label_shapes: list[Value]


def _data_labels(
    spec: ChartSpec,
    data: _SeriesData,
    v_axis: _ValueAxis,
    frm: _Frame,
    legend_box: _LegendLayout,
    plot: _PlotArea,
    marks: _SeriesMarks,
    annotations: _AnnotationMarks,
) -> _DataLabels:
    """Stage 10 (``dataLabels``): the values written at the bar caps and line ends, each measured against
    the room the frame left and the annotation labels' boxes.
    """
    n = data.n
    plotted = data.plotted
    y_unit_label = v_axis.y_unit_label
    right = v_axis.right
    subtitle_band = frm.subtitle_band
    plot_x0 = frm.plot_x0
    legend_pos = legend_box.legend_pos
    plot_x1 = plot.plot_x1
    plot_y0 = plot.plot_y0
    plot_y1 = plot.plot_y1
    x_centre = marks.x_centre

    def axis_of(j: int) -> tuple[Callable[[float], float], Callable[[float], str]]:
        """Phase 3126 — the scale and the tick text of the axis a series is read against:
        a label is written as its own axis writes a value."""
        if plotted[j].secondary and right is not None:
            return plot.y2_scale, right.y_tick_text
        return plot.y_scale, v_axis.y_tick_text

    annotation_label_boxes = annotations.annotation_label_boxes
    # ── Data labels (Phase 881) — the values, written selectively ────────────
    #
    # Two states and no third: ``Off`` (the default, and what an absent field
    # means) and ``Ends``. There is deliberately NO all-points mode — a number
    # on every interior point is the clutter this vocabulary exists to prevent,
    # so the API cannot express it. ``Ends`` names the placements that read on
    # their own:
    #
    #   * BARS label the CAP — above a positive cap, below a negative one, the
    #     two exact mirrors about the cap.
    #   * A GROUPED bar labels every bar. A STACKED bar labels the TOTAL at the
    #     stack cap and nothing else: an interior segment's value is unreadable
    #     against the segment above it, and the legend plus the hover readout
    #     already serve it.
    #   * LINES and AREA EDGES label the LAST point of each series, right of the
    #     endpoint and nudged up off the line.
    #   * SCATTER gets nothing in v1 (recorded decision): a scatter's x IS a
    #     value axis, so its last ROW carries no meaning its first does not, and
    #     labelling by row order would present an accident of the feed as a
    #     reading of the chart.
    #   * PIE is unchanged — its legend already carries ``name (NN%)``.
    #
    # Every value goes through ``y_tick_text``, so a label and a tick agree by
    # construction. NO LABEL EVER MOVES A MARGIN: the plot rectangle is decided
    # long before this point, so a label either fits the room the picture
    # already has or it is SUPPRESSED — never clipped, never overlapped, never
    # relocated inside the bar.
    data_labels_on = (spec.data_labels or _DATA_LABEL_MODE_DEFAULT) == "Ends"
    data_label_line = _text_line_height(_DATA_LABEL_FONT_SIZE, _TEXT_LINE_HEIGHT_FACTOR)
    data_label_shapes: list[Value] = []
    # ── The rooms a label is measured against (Phase 3194, D82) ──
    #
    #   1. THE TOP BAND. Above a positive cap and above an end label the room runs
    #      to the CEILING: the lowest bottom edge of what the frame draws above
    #      the plot (title, subtitle, a top legend row, the display-unit slot; a
    #      text's bottom edge is its baseline), capped at the plot's top edge,
    #      plus the padding. The room below a negative cap is unchanged.
    #   2. THE END LABEL'S SIDE, one decision per chart (``push_endpoint_labels``).
    #   3. ONE WIDTH DECISION for a grouped bar's caps (the dispatch below).
    #
    # And a data label never overlaps an annotation label: one whose box, grown
    # by the padding, meets an admitted annotation label's box is suppressed.
    top_band_edges: list[float] = []
    if spec.title is not None:
        top_band_edges.append(frm.canvas.title_baseline_y)
    if spec.subtitle is not None:
        top_band_edges.append(_SUBTITLE_BASELINE_Y)
    if legend_pos == "Top":
        first_row = max(_LEGEND_SWATCH_Y + _LEGEND_SWATCH_SIZE, _LEGEND_LABEL_BASELINE_Y)
        top_band_edges.append(legend_box.legend_top_rows_h + subtitle_band + first_row)
    if (y_unit_label != "" and spec.subtitle is None) or (right is not None and right.y_unit_label != ""):
        top_band_edges.append(plot_y0 - 12.0)
    top_band_bottom = 0.0
    for edge in top_band_edges:
        top_band_bottom = max(top_band_bottom, edge)
    ceiling = _r2(min(top_band_bottom, plot_y0) + _DATA_LABEL_PADDING)

    def padded_box(anchor: str, x: float, baseline: float, text: str) -> _LabelBox:
        """The box a label occupies, grown by the padding."""
        w = _text_width(_DATA_LABEL_FONT_SIZE, text)
        x0 = {"Middle": x - w / 2.0, "End": x - w}.get(anchor, x)
        pad = _DATA_LABEL_PADDING
        return x0 - pad, baseline - data_label_line - pad, x0 + w + pad, baseline + pad

    def meets_any(obstacles: Sequence[_LabelBox], box: _LabelBox) -> bool:
        x0, y0, x1, y1 = box
        return any(x0 < bx1 and bx0 < x1 and y0 < by1 and by0 < y1 for bx0, by0, bx1, by1 in obstacles)

    # Phase 3126 — on a chart that draws more than one kind of mark, or measures against
    # two axes, a label yields in the same way to every line, and an END label to every bar
    # and every cap label too.
    # Phase 3127 — and to a line that has its name at its end, whose labels are beside it.
    names_at_ends = legend_pos == "EndsWithSeries"
    mixed = names_at_ends or len({s.kind for s in plotted}) > 1 or any(s.secondary for s in plotted)
    drawn_shapes = [sh for sh in marks.series_shapes if isinstance(sh, Obj)] if mixed or data.slots else []
    segments = [(min(p, q), max(p, q)) for sh in drawn_shapes for p, q in _trace_pieces(sh)] if mixed else []

    def crossed(box: _LabelBox) -> bool:
        """Whether a line or an area edge runs through the box: its height at the two ends
        of the box's width, or of its own where it is the shorter, spans it."""
        x0, y0, x1, y1 = box
        for (ax, ay), (bx, by) in segments:
            lo, hi = max(ax, x0), min(bx, x1)
            if lo < hi:
                at_lo, at_hi = (ay + (by - ay) * (x - ax) / (bx - ax) for x in (lo, hi))
                if min(at_lo, at_hi) < y1 and max(at_lo, at_hi) > y0:
                    return True
        return False

    # The boxes an end label must clear besides the annotation labels'.
    obstacles: list[_LabelBox] = list(annotation_label_boxes)

    def push_data_label(
        clear_of: Sequence[_LabelBox],
        anchor: str,
        x: float,
        baseline: float,
        max_width: float,
        max_height: float,
        text: str,
    ) -> _LabelBox | None:
        """The single fit gate: ``text_fits_box`` against the room the placement
        actually has, no obstacle met and no line crossed. No fit, no label. Answers the
        box of a label drawn."""
        lx = _r2(x)
        lb = _r2(baseline)
        box = padded_box(anchor, lx, lb, text)
        if (
            not text_fits_box(_DATA_LABEL_FONT_SIZE, _TEXT_LINE_HEIGHT_FACTOR, max_width, max_height, text)
            or meets_any(clear_of, box)
            or crossed(box)
        ):
            return None
        # Label-role ink at the chrome opacity — NEVER the series colour: a
        # value is a reading of the mark, not a second copy of its identity.
        data_label_shapes.append(
            _label(
                lx,
                lb,
                _literal(text),
                _text_style(_LABEL_OPACITY, anchor, _DATA_LABEL_FONT_SIZE, "Normal"),
            )
        )
        return box

    def push_cap_label(j: int, cx: float, v: float) -> _LabelBox | None:
        """A value at a bar's cap, centred on ``cx``. The slot pitch is the distance to
        the NEXT label's centre, so the budget is what separates two labels rather than
        what fits one bar."""
        scale, tick_text = axis_of(j)
        cap_y = scale(v)
        max_width = max(0.0, marks.slot_pitch - 2.0 * _DATA_LABEL_PADDING)
        if v < 0.0:
            baseline = cap_y + _DATA_LABEL_OFFSET_Y + _DATA_LABEL_FONT_SIZE
            room = plot_y1 - cap_y - _DATA_LABEL_OFFSET_Y - _DATA_LABEL_PADDING
        else:
            baseline = cap_y - _DATA_LABEL_OFFSET_Y
            room = baseline - ceiling
        return push_data_label(annotation_label_boxes, "Middle", cx, baseline, max_width, room, tick_text(v))

    def push_endpoint_labels(ends: Sequence[tuple[float, str]]) -> None:
        """The series-endpoint labels, in series order, each a baseline and its text. Two gates, the second the
        vertical analogue of the cap labels' pitch: every endpoint label shares
        one x, so the thing they collide with is each other. A label is admitted
        only when its line clears every ALREADY-ADMITTED one — series order
        decides who yields, which makes the outcome deterministic."""
        if n == 0:
            return
        px = x_centre(n - 1)

        def admit_in_order(admit: Callable[[float, str], bool]) -> None:
            admitted: list[float] = []
            for baseline, text in ends:
                if not all(abs(b - baseline) >= data_label_line + _DATA_LABEL_PADDING for b in admitted):
                    continue
                if admit(baseline, text):
                    admitted.append(baseline)

        # Rule 2 — THE SIDE, one decision per chart, on the widest label the
        # vertical gates (separation, the height to the ceiling) admit: right of
        # the last point where it fits, as before, else every label LEFT of it,
        # end-anchored, the mirror of the right-hand placement. On a date axis the
        # last point IS the plot's right edge, so nothing fits to its right.
        widths: list[float] = []

        def measure(baseline: float, text: str) -> bool:
            if data_label_line <= baseline - ceiling:
                widths.append(_text_width(_DATA_LABEL_FONT_SIZE, text))
                return True
            return False

        admit_in_order(measure)
        widest = 0.0
        for w in widths:
            widest = max(widest, w)
        # The budget on the right runs to the PLOT's right edge, not the canvas's:
        # beyond it lies the legend column, and running into it is the collision
        # the gate refuses. On the left it runs to the plot's left edge.
        right_x = px + _DATA_LABEL_END_OFFSET_X
        right_room = 0.0 if names_at_ends else max(0.0, plot_x1 - right_x - _DATA_LABEL_PADDING)
        if widest <= right_room:
            anchor, label_x, max_width = "Start", right_x, right_room
        else:
            label_x = px - _DATA_LABEL_END_OFFSET_X
            anchor, max_width = "End", max(0.0, label_x - plot_x0 - _DATA_LABEL_PADDING)
        admit_in_order(
            lambda baseline, text: (
                push_data_label(obstacles, anchor, label_x, baseline, max_width, baseline - ceiling, text) is not None
            )
        )

    # Phase 3194 — the data labels are placed after the annotation labels are
    # known, so they can yield to them; they are still DRAWN in their own slot.
    if data_labels_on and _draws_series(spec):
        # Rule 3 — ONE WIDTH DECISION for the grouped caps, on the widest label of the
        # chart against the slot pitch: every cap label passes the width test, or none is
        # drawn. The height test stays per label. One stack to a category is not a group:
        # its labels are a band apart, and each is tested.
        caps = _bar_caps(data, marks)
        widest_cap = max((_text_width(_DATA_LABEL_FONT_SIZE, axis_of(j)[1](v)) for j, _, v in caps), default=0.0)
        if marks.one_stack or widest_cap <= max(0.0, marks.slot_pitch - 2.0 * _DATA_LABEL_PADDING):
            obstacles += [box for j, cx, v in caps if (box := push_cap_label(j, cx, v)) is not None]
        # The placeholders stand with the bars here; with no bar drawn an end label reads
        # against the annotation labels alone, as it always has.
        if data.slots:
            for sh in drawn_shapes:
                if sh.tag == "Rectangle":
                    x, y, w, h = (_num(sh.fields[key]) for key in ("x", "y", "width", "height"))
                    obstacles.append((x, y, x + w, y + h))

        # Each line's and each area's label at the last row, on its own drawn edge. A
        # stacked area's is the cumulative value there — the edge that was drawn, not the
        # series' own datum, which is nowhere on the picture — and a share's is the share
        # itself, at the middle of its band (Phase 3126). A series whose LAST value is
        # missing or withheld has no endpoint to label (Phase 2809).
        ends: list[tuple[float, str]] = []
        for j, s in enumerate(plotted):
            span = data.spans[j][-1] if n > 0 else None
            shown = data.shown[j][-1] if n > 0 else None
            if s.kind == "Bar" or span is None or shown is None:
                continue
            scale, tick_text = axis_of(j)
            if data.normalized and s.stacked:
                ends.append((scale((span[0] + span[1]) / 2.0) + 4.0, tick_text(shown)))
            else:
                ends.append((scale(span[1]) - _DATA_LABEL_END_NUDGE_Y, tick_text(span[1])))
        push_endpoint_labels(ends)
    return _DataLabels(data_label_shapes=data_label_shapes)


def _title_block(
    title: Value | None, subtitle: Value | None, plot_x0: float, plot_x1: float, canvas: _Canvas = _DEFAULT_CANVAS
) -> tuple[list[Value], list[Value]]:
    """The visible title and, under it, the subtitle (Phase 878), over a plot from ``plot_x0``
    to ``plot_x1``.

    The subtitle is MUTED (label-role opacity, not full-strength ink) and SMALLER than the
    title, sharing its x and its anchor, so the pair reads as one block. It draws
    independently of the title: the top margin has already reserved the line either way."""
    title_x, anchor = (_r2((plot_x0 + plot_x1) / 2.0), "Middle") if canvas.title_centred else (_r2(plot_x0), "Start")
    title_shapes: list[Value] = (
        []
        if title is None
        else [_label(title_x, canvas.title_baseline_y, title, _text_style(None, anchor, canvas.title_size, "Loud"))]
    )
    subtitle_shapes: list[Value] = (
        []
        if subtitle is None
        else [
            _label(
                _r2(plot_x0),
                _SUBTITLE_BASELINE_Y,
                _bound_text(_SUBTITLE_FONT_SIZE, plot_x1 - plot_x0, subtitle),
                _text_style(_LABEL_OPACITY, "Start", _SUBTITLE_FONT_SIZE, "Normal"),
            )
        ]
    )
    return title_shapes, subtitle_shapes


@dataclass(frozen=True, slots=True)
class _LegendAndTitles:
    """What the legend-and-titles stage hands to the assembly."""

    legend: list[Value]
    title_shapes: list[Value]
    subtitle_shapes: list[Value]


def _legend_and_titles(spec: ChartSpec, frm: _Frame, legend_box: _LegendLayout, plot: _PlotArea) -> _LegendAndTitles:
    """Stage 11 (``legendAndTitles``): the legend shapes and the title and subtitle."""
    tick_size = frm.tick_size
    subtitle_band = frm.subtitle_band
    plot_x0 = frm.plot_x0
    legend_entries = legend_box.legend_entries
    legend_swatches = legend_box.legend_swatches
    legend_pos = legend_box.legend_pos
    legend_labels = legend_box.legend_labels
    legend_band_h = legend_box.legend_band_h
    plot_x1 = plot.plot_x1
    plot_y0 = plot.plot_y0
    # ── Legend (Phase 880) — one entry list, four placements ──
    #
    # COLUMN (``Right``, the shipped default): one row per entry, each a swatch
    # and its label, the plot already shrunk by the column above. Rows are
    # TOP-ALIGNED with the plot rather than vertically centred, deliberately:
    # centring makes row j's y a function of the entry COUNT, so adding a series
    # moves every row that was already there — chrome sliding under a data
    # refresh is precisely what this module's mark-identity rule exists to
    # avoid, and there is no reason to reintroduce it for the legend. Reading
    # order is also series order, which is the order the rows are in.
    #
    # This is what structurally retires the overflow. A BAND's width is the SUM
    # of its entries, so it runs off the canvas once the names are long enough
    # or numerous enough, silently and with no ellipsis. A COLUMN's width is the
    # MAX of its entries — bounded by ``_LEGEND_COLUMN_MAX_SHARE`` and truncated
    # at it — and its height is one pitch per entry into 400 px of canvas.
    #
    # BAND (``Top`` / ``Bottom``): Phase 879's horizontal row, entries laid out
    # cumulatively from the plot's left edge at each entry's own natural width —
    # unchanged for ``Top``, which is the pre-880 shape every pre-880 golden
    # pins. A band that cannot PACK into the plot's width no longer runs off the
    # edge: ``band_overflows`` above sends the whole legend to the column
    # instead (operator decision, 2026-08-18), so by the time this arm is
    # reached the entries are known to fit.
    #
    # The label styling is one expression for all four: chrome ink at the label
    # opacity, ``Start``-anchored, tick-sized.
    legend_label_style = _text_style(_LABEL_OPACITY, "Start", tick_size, "Normal")

    def legend_swatch(x: float, y: float, j: int) -> Value:
        size = _LEGEND_SWATCH_SIZE
        if legend_box.line_swatches[j]:
            middle = _r2(y + size / 2.0)
            return _line(x, middle, _r2(x + size), middle, legend_swatches[j])
        return _rectangle(x, y, size, size, _LEGEND_SWATCH_CORNER_RADIUS, legend_swatches[j])

    def legend_row(swatch_x: float, row_top: float, j: int) -> list[Value]:
        return [
            legend_swatch(_r2(swatch_x), _r2(row_top), j),
            _label(
                _r2(swatch_x + _LEGEND_LABEL_OFFSET_X),
                _r2(row_top + _LEGEND_LABEL_BASELINE_DY),
                legend_labels[j],
                legend_label_style,
            ),
        ]

    legend: list[Value] = []
    if legend_pos == "Right":
        column_swatch_x = plot_x1 + frm.y2_band + _LEGEND_COLUMN_GAP
        for j in range(len(legend_entries)):
            legend.extend(legend_row(column_swatch_x, plot_y0 + _LEGEND_ROW_PITCH_Y * float(j), j))
    elif legend_pos in ("Top", "Bottom"):
        # Phase 878 — the TOP band sits BELOW the subtitle, so it moves down by
        # the line the subtitle took; ``subtitle_band`` is 0 without one,
        # leaving the pre-878 constants exactly where they were. The BOTTOM band
        # mirrors from the canvas bottom off the band the margin already
        # reserved, so it needs no constants of its own.
        if legend_pos == "Bottom":
            band_row_top = frm.canvas.height - legend_band_h
            swatch_y = band_row_top
            baseline_y = band_row_top + _LEGEND_LABEL_BASELINE_DY
        else:
            swatch_y = _LEGEND_SWATCH_Y + subtitle_band
            baseline_y = _LEGEND_LABEL_BASELINE_Y + subtitle_band
        for j, (row, x) in enumerate(legend_box.band_places):
            # The label offsets from the ROUNDED swatch x, exactly as the
            # reference does — rounding the sum instead can differ in the last
            # 2 dp.
            sx = _r2(x)
            down = _LEGEND_ROW_PITCH_Y * float(row)
            legend.append(legend_swatch(sx, _r2(swatch_y + down), j))
            legend.append(
                _label(_r2(sx + _LEGEND_LABEL_OFFSET_X), _r2(baseline_y + down), legend_labels[j], legend_label_style)
            )
    title_shapes, subtitle_shapes = _title_block(spec.title, spec.subtitle, plot_x0, plot_x1, frm.canvas)
    return _LegendAndTitles(legend=legend, title_shapes=title_shapes, subtitle_shapes=subtitle_shapes)


def _accessible_summary_of(
    spec: ChartSpec,
    data: _SeriesData,
    v_axis: _ValueAxis,
    x_axis: _CategoryAxis,
    frm: _Frame,
    layout_clauses: Sequence[str] = (),
) -> str | None:
    """Stage 13 (``accessibleSummaryOf``): the accessible description, or ``None`` for a refused pie."""
    categories = data.categories
    n = data.n
    withheld = data.withheld
    m = data.m
    plotted = data.plotted
    reference_lines = data.reference_lines
    value_bands = data.value_bands
    size_field = data.size_field
    path_field = data.path_field
    reference_lines_x = data.reference_lines_x
    y_unit_label = v_axis.y_unit_label
    y_tick_text = v_axis.y_tick_text
    is_temporal = x_axis.is_temporal
    event_markers = x_axis.event_markers
    x_bands = x_axis.x_bands
    is_continuous_x = x_axis.is_continuous_x
    x_nice_lo = x_axis.x_nice_lo
    x_nice_hi = x_axis.x_nice_hi
    x_tick_text = x_axis.x_tick_text
    pie_refused = frm.pie_refused
    # ── The accessible summary (Phase 921) ───────────────────────────────────
    #
    # The grammar is stated at the section head above and normatively in §4i;
    # this is its four data clauses in order, followed since Phase 1494 by one
    # clause per annotation member. A REFUSED PIE announces nothing, for the
    # reason Phase 880 gave when it stopped emitting the refused pie's legend: a
    # claim about data the drawing declined to show.
    accessible_summary: str | None = None
    if not pie_refused:
        named_series = ", ".join(
            _clamp_text(_SUMMARY_MAX_NAME_CHARS, s.words) for s in plotted[:_SUMMARY_MAX_SERIES_NAMED]
        )
        if m == 0:
            series_clause = "no series"
        elif m > _SUMMARY_MAX_SERIES_NAMED:
            series_clause = f"{m} series: {named_series}, and {m - _SUMMARY_MAX_SERIES_NAMED} more"
        else:
            series_clause = f"{m} series: {named_series}"

        # The extent clause follows the X AXIS's own kind, not the chart's: a
        # band axis states its first and last category, a continuous axis its
        # domain endpoints through that axis's own tick formatter.
        if spec.kind == "Histogram":
            extent_clause = "no bins"
            if n > 0:
                head = "1 bin: " if n == 1 else f"{n} bins: "
                extent_clause = f"{head}{_format_num(data.bins[0][0])} to {_format_num(data.bins[-1][1])}"
        elif is_continuous_x:
            if n == 0:
                extent_clause = "no points"
            else:
                head = "1 point: " if n == 1 else f"{n} points: "
                extent_clause = f"{head}{x_tick_text(x_nice_lo)} to {x_tick_text(x_nice_hi)}"
        elif n == 0:
            extent_clause = "no categories"
        elif n == 1:
            extent_clause = f"1 category: {_clamp_text(_SUMMARY_MAX_NAME_CHARS, categories[0])}"
        else:
            first = _clamp_text(_SUMMARY_MAX_NAME_CHARS, categories[0])
            last = _clamp_text(_SUMMARY_MAX_NAME_CHARS, categories[n - 1])
            extent_clause = f"{n} categories: {first} to {last}"

        clauses = [_summary_kind_words(spec.kind, data.normalized, plotted), series_clause, extent_clause]
        # Phase 3127 — a value axis that is not a plain one from zero, in words.
        clauses += _scale_clauses("Value axis", v_axis.scale)
        clauses += _scale_clauses("Right axis", None if v_axis.right is None else v_axis.right.scale)

        # The unit suffix is hoisted out of the peak clause (Phase 1494) because
        # the annotation clauses below print numbers on the same axis and must
        # say the same thing about their magnitude.
        def unit_suffix_of(unit: str) -> str:
            return "" if unit == "" else f" {unit}"

        unit_suffix = unit_suffix_of(y_unit_label)

        # The peak is the largest SINGLE DATUM — never a stacked total, because
        # the clause names one series at one category and a total belongs to
        # neither. Ties resolve to the earliest category then the earliest series
        # (a strict ``>`` scanned category-major), which is the axis's own
        # reading order. The number takes the value axis's rendering (the
        # Phase-876 formatter at the axis's step precision, plus the axis's
        # display unit in its own words); the category is the datum's OWN label,
        # verbatim, even on a temporal axis.
        # Phase 2809 — over PRESENT values only: a missing or withheld value is no
        # datum, and a chart with none has no peak clause.
        #
        # Phase 3126 — one peak an AXIS: two axes measure two things, and the larger of a
        # revenue and a rate says nothing. The right axis's peak is written as that axis
        # writes a value, and a share is a share.
        def peak(secondary: bool, axis: _ValueAxis) -> list[str]:
            best: tuple[int, int, float] | None = None
            for i in range(n):
                for j in range(m):
                    pv = data.shown[j][i] if plotted[j].secondary == secondary else None
                    if pv is not None and (best is None or pv > best[2]):
                        best = (i, j, pv)
            if best is None:
                return []
            bi, bj, bv = best
            peak_series = _clamp_text(_SUMMARY_MAX_NAME_CHARS, plotted[bj].words)
            peak_category = _clamp_text(_SUMMARY_MAX_NAME_CHARS, data.names[bi])
            value = f"{axis.y_tick_text(bv)}{unit_suffix_of(axis.y_unit_label)}"
            return [f"Peak {peak_series} at {peak_category}, {value}"]

        clauses += peak(False, v_axis)
        if v_axis.right is not None:
            clauses += peak(True, v_axis.right)

        # Phase 2809 (D38) — the withheld clause: every series value of a withheld
        # row, counted. A chart with nothing withheld gains no clause.
        clauses.extend(_withheld_clause(sum(1 for w in withheld if w) * m))

        # ── The annotation clauses (Phase 1494 — §4i, extended) ──────────────
        #
        # One clause per MEMBER, appended after the four data clauses, in the
        # ``ChartAnnotation`` declaration order: reference lines, event markers,
        # range bands. After, because clauses 1–4 describe the DATA and an
        # annotation is the author's mark ON that data — and because appending
        # is what keeps every chart WITHOUT annotations byte-identical to its
        # pre-1494 golden.
        #
        # WHAT IS ANNOUNCED IS WHAT WAS DRAWN. These read the RESOLVED lists, so
        # a member the lowering dropped (non-finite, ungrounded key, mismatched
        # axis form, or any member at all on the polar arm) is announced by
        # nobody — §4i's refused-pie rule at the level of one annotation. And a
        # marker whose label the fit gate SUPPRESSED is still announced:
        # suppression is a decision about ink, not about meaning, and the
        # summary is where suppressed meaning goes.
        def annotation_label_words(label: Value) -> str:
            """An annotation's label as summary words: ``` (<label>)```, or "".

            ONLY THE ``Literal`` ARM CONTRIBUTES, which is the same honest
            boundary the fit gate draws: the text behind a ``Bound`` or ``I18n``
            arm is not known here, and announcing something that is not the text
            drawn is silently wrong in exactly the way measuring it would be.
            The ADDRESS is always stated, so the annotation is never unannounced.
            An empty literal contributes nothing rather than empty brackets.

            The brackets are the delimiter, not decoration: a label is untrusted
            text and may itself contain the ``", "`` the item list is joined
            with.
            """
            if label is None:
                return ""
            text = _literal_text_of(label)
            if text is None or text == "":
                return ""
            return f" ({_clamp_text(_SUMMARY_MAX_NAME_CHARS, text)})"

        def annotation_clause(noun: str, plural: str, items: list[str]) -> list[str]:
            """``1 <noun>: <item>`` or ``<k> <plural>: <item>, …[, and <k−4> more]``
            — Phase 921's fold exactly, the singular falling out of the
            arithmetic rather than being a case."""
            if not items:
                return []
            k = len(items)
            head = f"1 {noun}: " if k == 1 else f"{k} {plural}: "
            named = ", ".join(items[:_SUMMARY_MAX_ANNOTATIONS_NAMED])
            if k > _SUMMARY_MAX_ANNOTATIONS_NAMED:
                return [f"{head}{named}, and {k - _SUMMARY_MAX_ANNOTATIONS_NAMED} more"]
            return [f"{head}{named}"]

        def x_address_words(i: int) -> str:
            """A resolved x address in the ADDRESS'S OWN VOCABULARY — a category
            key on a band axis, the axis's own Phase-882 tick label on a temporal
            one. Never the authored ISO string: clause 3 has already stated how
            this axis writes a date, and a summary that wrote it two ways would
            disagree with the picture about one of them."""
            if is_temporal:
                return x_tick_text(float(i))
            if 0 <= i < len(categories):
                return _clamp_text(_SUMMARY_MAX_NAME_CHARS, categories[i])
            return ""

        clauses += annotation_clause(
            "reference line",
            "reference lines",
            [f"{y_tick_text(v)}{unit_suffix}{annotation_label_words(lbl)}" for v, lbl in reference_lines],
        )
        clauses += annotation_clause(
            "event",
            "events",
            [f"{x_address_words(at)}{annotation_label_words(lbl)}" for at, lbl in event_markers],
        )
        # The two band arms rejoined on the per-case ordinal they were numbered
        # with, so the clause cannot disagree with the mark ids about which band
        # is which. A VALUE PAIR STATES ITS UNIT ONCE, after the second number:
        # the pair is one measurement in one unit.
        band_items = [
            (i, f"{y_tick_text(lo)} to {y_tick_text(hi)}{unit_suffix}", lbl) for i, lo, hi, lbl in value_bands
        ] + [(i, f"{x_address_words(a)} to {x_address_words(b)}", lbl) for i, a, b, lbl in x_bands]
        clauses += annotation_clause(
            "band",
            "bands",
            [f"{address}{annotation_label_words(lbl)}" for _, address, lbl in sorted(band_items, key=lambda t: t[0])],
        )
        # Phase 2654 — the x reference lines, in the x axis's own words.
        clauses += annotation_clause(
            "x reference line",
            "x reference lines",
            [f"{x_tick_text(v)}{annotation_label_words(lbl)}" for v, lbl in reference_lines_x],
        )
        # Phase 2654 (D39) — each channel read names its column.
        for s in plotted:
            if s.interval is not None:
                low, high = (_clamp_text(_SUMMARY_MAX_NAME_CHARS, end) for end in s.interval)
                of = f" on {_clamp_text(_SUMMARY_MAX_NAME_CHARS, s.words)}" if spec.series is not None else ""
                clauses.append(f"Interval {low} to {high}{of}")
        if size_field is not None:
            clauses.append(f"Sized by {_clamp_text(_SUMMARY_MAX_NAME_CHARS, size_field)}")
        if path_field is not None:
            clauses.append(f"Path in {_clamp_text(_SUMMARY_MAX_NAME_CHARS, path_field)} order")
        sort = _sort_applies(spec)
        if sort is not None:
            direction_words = "ascending" if sort[1] == "asc" else "descending"
            clauses.append(f"Sorted by {_clamp_text(_SUMMARY_MAX_NAME_CHARS, sort[0])}, {direction_words}")

        # Phase 2843 (D86) — the layout members' clauses.
        clauses.extend(layout_clauses)

        accessible_summary = _summary_of(clauses)
    return accessible_summary


# ─── The staged lowering (Phase 2800) ────────────────────────────────────────
#
# ``_lower_series`` composes the stages above in the reference host's order: series
# data, value axis, category axis, frame, legend layout, plot area, axis chrome,
# series marks, annotations, data labels, legend and titles, then the painter's-order
# assembly and the accessible summary. Each stage is a pure function of the spec and
# the records of the stages before it; its body is the original statements, moved,
# and its record is exactly what a later stage reads. Every stage runs for every
# kind, in the order the single function ran them, so the drawing is byte-identical
# to the unstaged lowering.
#: Phase 3129 (D94) — how near a pointer must be to a chart's handle: a target of 24 units
#: across, which a live page never lets fall below 24 CSS pixels.
_HANDLE_HIT_RADIUS = 12.0


def _handle_scale_kind(spec: ChartSpec, h: _DrawnHandle, secondary: bool) -> Obj:
    """What a handle's axis runs along, and so how its value is held."""
    if h.moves.tag == "ReferenceLineX":
        return Obj("Linear", {})
    if h.moves.tag == "EventMarker":
        if spec.x_scale != "Instant":
            return Obj("Day", {})
        zone = str(h.moves.fields.get("at"))[16:]
        return Obj("Instant", {"zoned": True} if zone.endswith("Z") or "+" in zone or "-" in zone else {})
    scale = spec.y2_scale if secondary else spec.y_scale
    if scale is None or not _is_logarithmic(scale):
        return Obj("Linear", {})
    return Obj("Log10", {}) if _on_logarithm(scale) else Obj("SymLog", {"linearThreshold": _linear_threshold(scale)})


def _drawing_handles(
    spec: ChartSpec,
    data: _SeriesData,
    horizontal: bool,
    v_axis: _ValueAxis,
    value_places: tuple[float, float],
    x_scale: Mapping[str, Value],
    across: Callable[[_DrawnHandle], float],
) -> list[Value]:
    """A chart's handles as a drawing's own: each stands where the value it moves is drawn, and
    carries the scale of the axis it moves along, so a client turns a place into a value by the
    arithmetic that placed the marks. ``across`` is where it stands on the axis it does not move
    along."""
    drawn: list[Value] = []
    for h in data.handles:
        secondary = h.point is not None and data.plotted[h.point[0]].secondary
        kind = _handle_scale_kind(spec, h, secondary)
        if h.on_x:
            axis, scale = "x", x_scale
        else:
            values = v_axis.right if secondary and v_axis.right is not None else v_axis
            axis = "x" if horizontal else "y"
            scale = {
                "placeFrom": _r2(value_places[0]),
                "placeTo": _r2(value_places[1]),
                "valueFrom": values.nice_lo,
                "valueTo": values.nice_hi,
            }
        least, most = h.ends
        fields: dict[str, Value] = {
            "hitRadius": _HANDLE_HIT_RADIUS,
            "id": f"handle-{h.index}",
            "label": h.handle.fields.get("label"),
            axis: h.rest,
            f"{axis}Bounds": Obj(None, {"max": most, "min": least}),
            f"{axis}Scale": Obj(None, {"kind": kind, **scale}),
            f"{axis}StateKey": h.handle.fields.get("stateKey"),
            "y" if axis == "x" else "x": _r2(across(h)),
        }
        step = h.handle.fields.get("step")
        if isinstance(step, (int, float)):
            fields["step"] = step * 1000.0 if kind.tag == "Instant" else step
        drawn.append(Obj(None, fields))
    return drawn


def _point_across(data: _SeriesData, marks: _SeriesMarks, otherwise: float, h: _DrawnHandle) -> float:
    """Where a moved point stands on the category axis: the middle of its own bar, or its place
    on the line."""
    if h.point is None:
        return otherwise
    j, row = h.point
    for slot, members in enumerate(data.slots):
        if j in members:
            return marks.slot_x(row, slot) + marks.slot_w / 2.0
    return marks.x_centre(row)


def _lower_series(
    spec_in: ChartSpec,
    rows: list[Mapping[str, object]],
    shared: _SharedScales | None,
    layout_clauses: Sequence[str],
    canvas: _Canvas = _DEFAULT_CANVAS,
) -> _Lowered:
    """Lower a series chart (every kind but Heatmap) through the stages, in order.

    Phase 2843 (D86) — under a facet grid's SHARED scales a panel takes the whole chart's value domain
    and, on a continuous x, its x domain and ticks; on its own canvas. A horizontal Bar is drawn by
    :func:`_lower_horizontal_bar` from the same first four stages.
    """
    spec = _with_handle_lines(_layout_spec(spec_in))
    data = _series_data(spec, rows)
    if shared is not None:
        data = dataclasses.replace(data, data_min=shared.data_min, data_max=shared.data_max)
    v_axis = _value_axis(spec, data)
    x_axis = _category_axis(spec, data)
    if shared is not None and x_axis.is_continuous_x:
        x_axis = dataclasses.replace(
            x_axis,
            x_nice_lo=shared.x_axis.x_nice_lo,
            x_nice_hi=shared.x_axis.x_nice_hi,
            x_ticks=shared.x_axis.x_ticks,
            x_tick_text=shared.x_axis.x_tick_text,
            x_clock=shared.x_axis.x_clock,
            bar_rows=shared.x_axis.bar_rows,
        )
    frm = _frame(spec, data, v_axis, x_axis, canvas)
    if _horizontal_applies(spec):
        return _lower_horizontal_bar(spec, data, v_axis, x_axis, frm, layout_clauses)

    def laid_out(ends_admitted: bool) -> tuple[_LegendLayout, _PlotArea, _SeriesMarks]:
        box = _legend_layout(spec, data, frm, ends_admitted)
        area = _plot_area(spec, data, v_axis, x_axis, frm, box)
        return box, area, _series_marks(spec, data, v_axis, x_axis, frm, area)

    # Names at the lines' ends are tried first where they are asked for (Phase 3127), and
    # where they do not all fit the chart is laid out again with a legend.
    legend_box, plot, marks = laid_out(True)
    name_shapes: list[Value] | None = []
    if legend_box.legend_pos == "EndsWithSeries":
        name_shapes = _series_ends(data, v_axis, frm, legend_box, plot, marks)
        if name_shapes is None:
            legend_box, plot, marks = laid_out(False)
    chrome = _axis_chrome(spec, data, v_axis, x_axis, frm, legend_box, plot)
    annotations = _annotation_marks(data, x_axis, frm, plot)
    labels = _data_labels(spec, data, v_axis, frm, legend_box, plot, marks, annotations)
    titles = _legend_and_titles(spec, frm, legend_box, plot)
    pie_refused = frm.pie_refused
    shapes: list[Value]
    series_shapes = marks.series_shapes
    reference_line_shapes = annotations.reference_line_shapes
    range_band_shapes = annotations.range_band_shapes
    event_marker_shapes = annotations.event_marker_shapes
    annotation_label_shapes = annotations.annotation_label_shapes
    data_label_shapes = labels.data_label_shapes
    legend = titles.legend
    title_shapes = titles.title_shapes
    subtitle_shapes = titles.subtitle_shapes
    # Pie is polar — no axes/gridlines/tick chrome; every other arm assembles
    # the shared cartesian chrome in painter's order: gridlines (h then v),
    # the zero baseline, axes, tick marks, y-tick + x labels, axis titles,
    # series, legend, chart title. Since Phase 880 BOTH arms take the same
    # ``legend`` in the same slot — geometry, then legend, then titles.
    if pie_refused:
        # A refused one is its refusal's words and nothing else (Phase 3127).
        shapes = _refusal_shapes(spec.title, _pie_refusal_words(spec, data, frm))
    elif data.is_pie:
        shapes = _pie_shapes(spec, data, v_axis, frm, plot) + legend + title_shapes + subtitle_shapes
    else:
        shapes = (
            # Phase 1492 (§4l rung 1) — the RANGE BANDS, first of everything:
            # behind the series, and behind the grid and axes with it. In inline
            # SVG z-order IS emission order, so a host that emitted a band after
            # its series would draw a tinted rectangle OVER the data: a valid
            # document, a different picture, and nothing in a schema or a
            # validator could see it. Before the GRID too, not merely before the
            # series — a gridline is chrome for reading positions off the plot,
            # and chrome a band covered would go missing exactly where the band
            # drew attention.
            range_band_shapes
            + chrome.painted()
            + series_shapes
            + (name_shapes or [])
            # Phase 881 — the values sit ON the series, so they are painted
            # straight after it and before the legend.
            + data_label_shapes
            # Phase 1490 (§4l rung 3) — reference lines in FRONT of the series. A
            # threshold drawn under the bars it measures is a threshold the reader
            # cannot check the bars against.
            + reference_line_shapes
            # Phase 1491 (§4l rung 3, beside the reference lines) — the event
            # markers, also in FRONT of the series.
            + event_marker_shapes
            + legend
            + title_shapes
            + subtitle_shapes
            # Phase 1490 (§4l rung 4) — every annotation label LAST, above all
            # marks. Last literally, and not merely after the series: the label is
            # the only part of an annotation that carries authored words, and a
            # rung that put it under the legend column would suppress it on
            # exactly the charts that are busiest.
            + annotation_label_shapes
        )
    accessible_summary = _accessible_summary_of(spec, data, v_axis, x_axis, frm, layout_clauses)

    def across(h: _DrawnHandle) -> float:
        if h.moves.tag == "ReferenceLine":
            return plot.plot_x1
        if h.point is not None and x_axis.is_numeric_x and not x_axis.is_temporal:
            return plot.x_scale_raw(x_axis.x_values[h.point[1]])
        return _point_across(data, marks, plot.plot_y1, h)

    handles: list[Value] = []
    if data.handles:
        x_scale: dict[str, Value] = {
            "placeFrom": plot.x_scale(x_axis.x_nice_lo),
            "placeTo": plot.x_scale(x_axis.x_nice_hi),
            "valueFrom": x_axis.x_nice_lo,
            "valueTo": x_axis.x_nice_hi,
        }
        handles = _drawing_handles(spec, data, False, v_axis, (plot.plot_y1, plot.plot_y0), x_scale, across)
    return _Lowered(
        _on_canvas(spec.title, accessible_summary, shapes, canvas, handles),
        lambda: dataclasses.replace(
            _vertical_measures(
                spec,
                data,
                v_axis,
                x_axis,
                frm,
                legend_box,
                plot,
                series_shapes,
                data_label_shapes,
                annotation_label_shapes,
            ),
            unplaced_series_labels=len(legend_box.legend_entries) if name_shapes is None else 0,
        ),
    )


# ─── The layout members (Phase 2843, D86) ────────────────────────────────────
#
# WIRE_FORMAT §3.6.43, the reference host's own construction. A HORIZONTAL Bar is
# the vertical Bar's marks drawn in a transposed plot and mirrored across the
# diagonal (``_transpose`` swaps coordinates and computes none), with its text laid
# out afresh. A FACETED chart is one panel per distinct facet value, in a grid,
# every panel this lowering under the whole chart's scales.


@dataclass(frozen=True, slots=True)
class _SharedScales:
    """The facet grid's shared scales: the whole chart's value domain and x axis."""

    data_min: float
    data_max: float
    x_axis: _CategoryAxis


def _layout_clauses_of(spec: ChartSpec, facets: int | None = None) -> list[str]:
    """The summary clauses the layout members add."""
    clauses: list[str] = []
    if _horizontal_applies(spec):
        clauses.append("Bars drawn horizontally")
    facet_field = _facet_applies(spec)
    if facet_field is not None and facets is not None:
        clauses.append(f"In {facets} panels by {_clamp_text(_SUMMARY_MAX_NAME_CHARS, facet_field)}")
    return clauses


def _layout_spec(spec: ChartSpec) -> ChartSpec:
    """What a horizontal Bar does not draw (FUARAN207) is dropped before any stage."""
    if not _horizontal_applies(spec) or spec.annotations is None:
        return spec
    kept = [a for a in spec.annotations if a.tag not in ("EventMarker", "RangeBand")]
    return dataclasses.replace(spec, annotations=kept)


def _map_points(value: Value, f: Callable[[Obj], Obj]) -> Value:
    """Every point of a curve command (or a point list) mapped by ``f``."""
    if isinstance(value, Arr):
        return Arr([_map_points(v, f) for v in value.items])
    if isinstance(value, Obj) and value.tag is None and "x" in value.fields and "y" in value.fields:
        return f(value)
    if isinstance(value, Obj):
        return Obj(
            value.tag,
            {
                k: (_map_points(v, f) if k in ("to", "control", "control1", "control2") else v)
                for k, v in value.fields.items()
            },
        )
    return value


def _swap_point(p: Obj) -> Obj:
    return Obj(None, {**p.fields, "x": p.fields["y"], "y": p.fields["x"]})


def _swapped(fields: dict[str, Value], *pairs: tuple[str, str]) -> dict[str, Value]:
    out = dict(fields)
    for a, b in pairs:
        out[a], out[b] = fields[b], fields[a]
    return out


def _points_of(shape: Obj) -> list[tuple[float, float]]:
    """The vertices of a polyline or a polygon."""
    points = shape.fields["points"]
    assert isinstance(points, Arr)
    return [(_num(p.fields["x"]), _num(p.fields["y"])) for p in points.items if isinstance(p, Obj)]


def _transpose(shape: Value) -> Value:
    """A shape mirrored across the diagonal: x and y swap, and a rectangle's width and height, an
    ellipse's radii, with them."""
    if not isinstance(shape, Obj):
        return shape
    f = shape.fields
    match shape.tag:
        case "Group":
            children = f["children"]
            assert isinstance(children, Arr)
            return Obj("Group", {**f, "children": Arr([_transpose(c) for c in children.items])})
        case "Rectangle":
            return Obj("Rectangle", _swapped(f, ("x", "y"), ("width", "height")))
        case "Line":
            return Obj("Line", _swapped(f, ("x1", "y1"), ("x2", "y2")))
        case "Polyline" | "Polygon":
            return Obj(shape.tag, {**f, "points": _map_points(f["points"], _swap_point)})
        case "Curve":
            return Obj("Curve", {**f, "commands": _map_points(f["commands"], _swap_point)})
        case "Circle":
            return Obj("Circle", _swapped(f, ("cx", "cy")))
        case "Ellipse":
            return Obj("Ellipse", _swapped(f, ("cx", "cy"), ("rx", "ry")))
        case "Label":
            return Obj("Label", _swapped(f, ("x", "y")))
        case _:
            return shape


def _num(v: Value) -> float:
    assert isinstance(v, (int, float))
    return float(v)


def _place_in_panel(facet: str, dx: float, dy: float, shape: Value) -> Value:
    """A panel's shape moved to its cell, its mark id given the panel's facet key after its first part
    (``series|facet|category``)."""
    if not isinstance(shape, Obj):
        return shape
    f = dict(shape.fields)
    style = f.get("style")
    if isinstance(style, Obj):
        mark_id = style.fields.get("markId")
        if isinstance(mark_id, str) and "|" in mark_id:
            head, rest = mark_id.split("|", 1)
            f["style"] = Obj(style.tag, {**style.fields, "markId": f"{head}|{facet}|{rest}"})

    def move(p: Obj) -> Obj:
        return Obj(None, {**p.fields, "x": _r2(_num(p.fields["x"]) + dx), "y": _r2(_num(p.fields["y"]) + dy)})

    match shape.tag:
        case "Group":
            children = f["children"]
            assert isinstance(children, Arr)
            f["children"] = Arr([_place_in_panel(facet, dx, dy, c) for c in children.items])
        case "Rectangle" | "Label":
            f["x"] = _r2(_num(f["x"]) + dx)
            f["y"] = _r2(_num(f["y"]) + dy)
        case "Line":
            f["x1"] = _r2(_num(f["x1"]) + dx)
            f["y1"] = _r2(_num(f["y1"]) + dy)
            f["x2"] = _r2(_num(f["x2"]) + dx)
            f["y2"] = _r2(_num(f["y2"]) + dy)
        case "Polyline" | "Polygon":
            f["points"] = _map_points(f["points"], move)
        case "Curve":
            f["commands"] = _map_points(f["commands"], move)
        case "Circle" | "Ellipse":
            f["cx"] = _r2(_num(f["cx"]) + dx)
            f["cy"] = _r2(_num(f["cy"]) + dy)
        case _:
            pass
    return Obj(shape.tag, f)


def _horizontal_frame(  # noqa: PLR0914
    spec: ChartSpec, data: _SeriesData, v_axis: _ValueAxis, frm_in: _Frame
) -> tuple[_Frame, _LegendLayout, _PlotArea, _AxisChrome]:
    """The frame of a horizontal chart, from the stages it shares with the vertical one: its
    text sizes and titles, its legend, where values and categories stand, and its chrome,
    the categories down the left and the value axis along the bottom."""
    n = data.n
    nice_lo = v_axis.nice_lo
    nice_hi = v_axis.nice_hi
    ticks = v_axis.ticks
    dated = v_axis.dated
    canvas = frm_in.canvas
    tick_size = frm_in.tick_size
    line_height = frm_in.line_height
    x_title = frm_in.x_title
    y_title = frm_in.y_title

    # The LEFT margin holds the category labels and the category axis's title, on
    # the rule the vertical frame applies to its value tick labels.
    left_ceiling = _MARGIN_LEFT_MAX_SHARE * canvas.width
    category_title_band = line_height + _AXIS_LABEL_PADDING if x_title is not None else 0.0
    label_budget = max(0.0, left_ceiling - _TICK_LABEL_GAP - _AXIS_LABEL_PADDING - category_title_band)
    category_texts = [_truncate_to_width(tick_size, label_budget, c) for c in data.categories]
    required_left = _TICK_LABEL_GAP + frm_in.widest_of(category_texts) + _AXIS_LABEL_PADDING + category_title_band
    plot_x0 = _r2(max(_MARGIN_LEFT, min(left_ceiling, required_left)))
    frm = dataclasses.replace(frm_in, plot_x0=plot_x0)
    legend_box = _legend_layout(spec, data, frm)
    legend_column_w = legend_box.legend_column_w
    legend_band_h = legend_box.legend_band_h
    plot_x1 = canvas.width - _MARGIN_RIGHT - legend_column_w
    plot_w = plot_x1 - plot_x0

    # The BOTTOM margin holds the value tick labels and the value axis's title.
    day_row = line_height if dated is not None and dated[1] is not None else 0.0
    required_bottom = _CATEGORY_LABEL_OFFSET_Y + day_row + _AXIS_LABEL_PADDING + line_height + _AXIS_TITLE_BOTTOM_OFFSET
    margin_bottom = _r2(
        legend_band_h + max(_MARGIN_BOTTOM, min(_MARGIN_BOTTOM_MAX_SHARE * canvas.height, required_bottom))
    )
    plot_y0 = _r2(frm.margin_top + legend_box.legend_top_rows_h)
    plot_y1 = canvas.height - margin_bottom
    plot_h = plot_y1 - plot_y0
    band_h = plot_h / n if n > 0 else plot_h

    def centre_y(i: int) -> float:
        return _r2(plot_y0 + band_h * (i + 0.5))

    def boundary_y(i: int) -> float:
        return _r2(plot_y0 + band_h * i)

    place = v_axis.place
    place_lo, place_hi = place(nice_lo), place(nice_hi)

    def value_x_raw(v: float) -> float:
        return plot_x0 + (place(v) - place_lo) / (place_hi - place_lo) * plot_w

    def value_x(v: float) -> float:
        return _r2(value_x_raw(v))

    # The real plot: the category axis down the left and the value scale across.
    plot = _PlotArea(
        plot_x1=plot_x1,
        plot_w=plot_w,
        band_w=band_h,
        centre_x=centre_y,
        boundary_x=boundary_y,
        tilt_degrees=0.0,
        x_labels_authored=data.categories,
        x_days=[],
        x_label_texts=category_texts,
        plot_y0=plot_y0,
        plot_y1=plot_y1,
        plot_h=plot_h,
        y_scale=value_x,
        y2_scale=value_x,
        x_scale_raw=value_x_raw,
        x_scale=value_x,
    )

    axis_style = _style_stroke_ink(_AXIS_OPACITY, 1.0)
    grid_style = _style_stroke_ink(_GRID_OPACITY, 1.0)

    def label_style(anchor: str) -> Obj:
        return _text_style(_LABEL_OPACITY, anchor, tick_size, "Normal")

    def title_style(anchor: str, rotation: float | None = None) -> Obj:
        return _text_style(None, anchor, tick_size, "Normal", rotation)

    gridlines: list[Value] = [_line(value_x(t), _r2(plot_y0), value_x(t), _r2(plot_y1), grid_style) for t in ticks]
    zero_line: list[Value] = (
        [_line(value_x(0.0), _r2(plot_y0), value_x(0.0), _r2(plot_y1), axis_style)]
        if nice_lo < 0.0 < nice_hi and v_axis.shared_zero
        else []
    )
    axes: list[Value] = [
        _line(_r2(plot_x0), _r2(plot_y0), _r2(plot_x0), _r2(plot_y1), axis_style),
        _line(_r2(plot_x0), _r2(plot_y1), _r2(plot_x1), _r2(plot_y1), axis_style),
    ]
    tick_marks: list[Value] = []
    if _TICK_MARK_LENGTH > 0.0:
        tick_marks.extend(
            _line(value_x(t), _r2(plot_y1), value_x(t), _r2(plot_y1 + _TICK_MARK_LENGTH), axis_style) for t in ticks
        )
        if n > 0:
            tick_marks.extend(
                _line(_r2(plot_x0 - _TICK_MARK_LENGTH), boundary_y(i), _r2(plot_x0), boundary_y(i), axis_style)
                for i in range(n + 1)
            )

    def tick_label(dy: float, x: float, text: str) -> Obj:
        return _label(x, _r2(plot_y1 + _CATEGORY_LABEL_OFFSET_Y + dy), _literal(text), label_style("Middle"))

    if dated is None:
        value_tick_labels: list[Value] = [tick_label(0.0, value_x(t), v_axis.y_tick_text(t)) for t in ticks]
    else:
        texts, days = _spaced_ticks(tick_size, canvas.width, value_x_raw, ticks, *dated)
        value_tick_labels = [
            *(tick_label(0.0, value_x(t), text) for t, text in zip(ticks, texts, strict=True) if text != ""),
            *(tick_label(line_height, x, day) for x, day in days),
        ]
    category_labels: list[Value] = [
        _label(_r2(plot_x0 - _TICK_LABEL_GAP), _r2(centre_y(i) + 4.0), _literal(c), label_style("End"))
        for i, c in enumerate(category_texts)
    ]
    axis_titles: list[Value] = []
    if y_title is not None:
        axis_titles.append(
            _label(
                _r2((plot_x0 + plot_x1) / 2.0),
                _r2(canvas.height - legend_band_h - _AXIS_TITLE_BOTTOM_OFFSET),
                _bound_text(tick_size, plot_w, y_title, frm.y_title_suffix),
                title_style("Middle"),
            )
        )
    if x_title is not None:
        axis_titles.append(
            _label(
                _r2(_Y_AXIS_TITLE_OFFSET_X),
                _r2((plot_y0 + plot_y1) / 2.0),
                _bound_text(tick_size, plot_h, x_title),
                title_style("Middle", _r2(-_Y_AXIS_TITLE_DEGREES)),
            )
        )
    if v_axis.y_unit_label != "" and spec.subtitle is None:
        axis_titles.append(_label(_r2(8.0), _r2(plot_y0 - 12.0), _literal(v_axis.y_unit_label), title_style("Start")))
    chrome = _AxisChrome(
        gridlines=gridlines,
        x_gridlines=[],
        zero_line=zero_line,
        axes=axes,
        tick_marks=tick_marks,
        y_tick_labels=value_tick_labels,
        x_labels=category_labels,
        axis_titles=axis_titles,
    )
    return frm, legend_box, plot, chrome


def _lower_horizontal_bar(  # noqa: PLR0914
    spec: ChartSpec,
    data: _SeriesData,
    v_axis: _ValueAxis,
    x_axis: _CategoryAxis,
    frm_in: _Frame,
    layout_clauses: Sequence[str],
) -> _Lowered:
    """A horizontal Bar from the stages it shares with the vertical one."""
    n = data.n
    y_tick_text = v_axis.y_tick_text
    frm, legend_box, plot, chrome = _horizontal_frame(spec, data, v_axis, frm_in)
    canvas, plot_x0 = frm.canvas, frm.plot_x0
    plot_x1, plot_y1, value_x = plot.plot_x1, plot.plot_y1, plot.x_scale
    legend_column_w = legend_box.legend_column_w

    # The marks, in the transposed plot: the stage lays its slots out from
    # ``plot_x0``, which here is the plot's top edge.
    marks = _series_marks(spec, data, v_axis, x_axis, dataclasses.replace(frm, plot_x0=plot.plot_y0), plot)

    # A reference line addresses the value axis, which runs across: it is drawn
    # and labelled as an x reference line is, keeping its own mark identity.
    annotated_data = dataclasses.replace(
        data, reference_lines=[], reference_lines_x=data.reference_lines, value_bands=[]
    )
    annotated_axis = dataclasses.replace(x_axis, event_markers=[], x_bands=[])
    annotations = _annotation_marks(annotated_data, annotated_axis, frm, plot)

    def as_value_reference(sh: Value) -> Value:
        if isinstance(sh, Obj) and sh.tag == "Line":
            style = sh.fields["style"]
            assert isinstance(style, Obj)
            mark_id = style.fields.get("markId")
            if isinstance(mark_id, str):
                renamed = mark_id.replace("annotation|referencex|", "annotation|reference|")
                return Obj("Line", {**sh.fields, "style": Obj(style.tag, {**style.fields, "markId": renamed})})
        return sh

    reference_line_shapes = [as_value_reference(sh) for sh in annotations.reference_line_shapes]

    # The values sit beyond each bar's end, inside the bar's own thickness. Beyond
    # a positive end the room runs to whatever the frame draws right of the plot
    # (D82 rule 1 turned); beyond a negative end to the plot's left edge.
    data_label_shapes: list[Value] = []
    if spec.data_labels == "Ends":
        size = _DATA_LABEL_FONT_SIZE
        line_h = _text_line_height(size, _TEXT_LINE_HEIGHT_FACTOR)
        pad = _DATA_LABEL_PADDING

        def push(v: float, cy: float, thickness: float) -> None:
            text = y_tick_text(v)
            w = _text_width(size, text)
            ex = value_x(v)
            negative = v < 0.0
            x = _r2(ex - _DATA_LABEL_OFFSET_Y) if negative else _r2(ex + _DATA_LABEL_OFFSET_Y)
            room = (
                ex - _DATA_LABEL_OFFSET_Y - plot_x0 - pad
                if negative
                else canvas.width - legend_column_w - ex - _DATA_LABEL_OFFSET_Y - pad
            )
            baseline = _r2(cy + 4.0)
            x0 = x - w if negative else x
            meets = any(
                x0 - pad < bx1 and bx0 < x0 + w + pad and baseline - line_h - pad < by1 and by0 < baseline + pad
                for bx0, by0, bx1, by1 in annotations.annotation_label_boxes
            )
            if text_fits_box(size, _TEXT_LINE_HEIGHT_FACTOR, max(0.0, room), thickness - 2.0 * pad, text) and not meets:
                data_label_shapes.append(
                    _label(
                        x,
                        baseline,
                        _literal(text),
                        _text_style(_LABEL_OPACITY, "End" if negative else "Start", size, "Normal"),
                    )
                )

        for _, cy, v in _bar_caps(data, marks):
            push(v, cy, marks.slot_pitch)

    titles = _legend_and_titles(spec, frm, legend_box, plot)
    accessible_summary = _accessible_summary_of(spec, data, v_axis, x_axis, frm, layout_clauses)
    shapes: list[Value] = (
        chrome.painted()
        + [_transpose(sh) for sh in marks.series_shapes]
        + data_label_shapes
        + reference_line_shapes
        + titles.legend
        + titles.title_shapes
        + titles.subtitle_shapes
        + annotations.annotation_label_shapes
    )
    handles: list[Value] = []
    if data.handles:

        def across(h: _DrawnHandle) -> float:
            return _point_across(data, marks, plot_y1, h)

        # A horizontal bar's x axis is its categories, which no handle moves along.
        handles = _drawing_handles(spec, data, True, v_axis, (plot_x0, plot_x1), {}, across)

    def measure() -> _LayoutMeasures:
        return dataclasses.replace(
            _shared_measures(
                spec,
                annotated_data,
                annotated_axis,
                frm,
                legend_box,
                plot,
                data_label_shapes,
                annotations.annotation_label_shapes,
            ),
            x_label_degrees=0.0 if n > 0 else None,
            x_label_stride=min(1, n),
            truncated_category_labels=_truncated_count(data.categories, plot.x_label_texts),
        )

    return _Lowered(_on_canvas(spec.title, accessible_summary, shapes, handles=handles), measure)


def _lower_faceted(  # noqa: PLR0914
    spec_in: ChartSpec, facet_field: str, source_rows: list[Mapping[str, object]]
) -> _Lowered:
    """The facet grid."""
    spec = _layout_spec(spec_in)
    rows = _sorted_rows(spec, source_rows)
    keys = _facet_keys_of(facet_field, rows)
    count = len(keys)
    clauses = _layout_clauses_of(spec, count)
    if count == 0:
        return _lower_series(spec, rows, None, clauses)

    # The whole chart's stages: the shared scales, the legend and the titles.
    data = _series_data(spec, rows)
    v_axis = _value_axis(spec, data)
    x_axis = _category_axis(spec, data)
    frm = _frame(spec, data, v_axis, x_axis)
    legend_box = _legend_layout(spec, data, frm)
    plot = _plot_area(spec, data, v_axis, x_axis, frm, legend_box)
    titles = _legend_and_titles(spec, frm, legend_box, plot)
    # One scale for every panel, so its ends leave room for the widest slot.
    if x_axis.bar_rows > 0:
        fewest = min(sum(_string_of(r, facet_field) == key for r in rows) for key in keys)
        x_axis = dataclasses.replace(x_axis, bar_rows=fewest)
    shared = _SharedScales(data_min=data.data_min, data_max=data.data_max, x_axis=x_axis)

    # The grid: the smallest square number of columns that holds the panels.
    columns = 0
    while columns * columns < count:
        columns += 1
    grid_rows = -(-count // columns)
    headed = spec.title is not None or spec.subtitle is not None or legend_box.legend_pos == "Top"
    grid_y0 = _r2(frm.subtitle_band + legend_box.legend_top_rows_h + 43.0 + _AXIS_LABEL_PADDING) if headed else 0.0
    cell_w = _r2((_W - legend_box.legend_column_w) / columns)
    cell_h = _r2((_H - legend_box.legend_band_h - grid_y0) / grid_rows)
    panel_title_baseline = _r2(_TICK_FONT_SIZE + _AXIS_LABEL_PADDING)
    panel_canvas = _Canvas(
        width=cell_w,
        height=cell_h,
        margin_top=_r2(panel_title_baseline + _TICK_LABEL_GAP),
        title_baseline_y=panel_title_baseline,
        title_size=_TICK_FONT_SIZE,
        title_centred=True,
    )

    # On a category axis each panel holds every category of the chart in its
    # order: its own first row for the category, or a row holding the category
    # alone, which draws the gap a missing value draws.
    category_rows: list[tuple[str, Mapping[str, object]]] | None = None
    if not x_axis.is_continuous_x:
        firsts: dict[str, Mapping[str, object]] = {}
        for r in rows:
            firsts.setdefault(_string_of(r, spec.x_field), r)
        category_rows = list(firsts.items())

    def panel_rows(key: str) -> list[Mapping[str, object]]:
        own = [r for r in rows if _string_of(r, facet_field) == key]
        if category_rows is None:
            return own
        out: list[Mapping[str, object]] = []
        for x, first in category_rows:
            found = next((r for r in own if _string_of(r, spec.x_field) == x), None)
            if found is not None:
                out.append(found)
            else:
                out.append({spec.x_field: first[spec.x_field]} if spec.x_field in first else {})
        return out

    panels: list[_Lowered] = []
    panel_shapes: list[Value] = []
    for i, key in enumerate(keys):
        panel_spec = dataclasses.replace(
            spec, title=_literal(key), subtitle=None, legend_position="None", sort_by=None, facet_field=None, handles=()
        )
        panel = _lower_series(panel_spec, panel_rows(key), shared, [], panel_canvas)
        dx = _r2((i % columns) * cell_w)
        dy = _r2(grid_y0 + (i // columns) * cell_h)
        drawn = panel.drawing.fields["shapes"]
        assert isinstance(drawn, Arr)
        panels.append(panel)
        panel_shapes.extend(_place_in_panel(key, dx, dy, sh) for sh in drawn.items)

    accessible_summary = _accessible_summary_of(spec, data, v_axis, x_axis, frm, clauses)
    shapes = panel_shapes + titles.legend + titles.title_shapes + titles.subtitle_shapes
    return _Lowered(
        _on_canvas(spec.title, accessible_summary, shapes),
        lambda: _faceted_measures(
            _shared_measures(spec, data, x_axis, frm, legend_box, plot, [], []),
            [p.measure() for p in panels],
        ),
    )


def _pie_refusal_words(spec: ChartSpec, data: _SeriesData, frm: _Frame) -> str:
    """Why a pie's or a donut's slices cannot be drawn (Phase 3127), in words that hold for
    a withheld value too: neither its number nor its sign is said."""
    negatives = sum(v is not None and v < 0.0 for v in frm.pie_values)
    if data.m != 1:
        why = f"a {spec.kind.lower()} draws one value column and this one has {data.m}."
    elif negatives > 0:
        values = "value" if negatives == 1 else "values"
        why = f"{negatives} negative {values}; a slice is a share of a total, which has no meaning below zero."
    elif data.n == 0:
        why = "there are no rows to draw."
    else:
        why = "no value that can be shown is above zero, so there are no slices to draw."
    return f"Chart not rendered: {why}"


def _donut_centre(
    centre_label: Value,
    value_format: Mapping[str, object] | None,
    total: float | None,
    cx: float,
    cy: float,
    inner: float,
) -> list[Value]:
    """A ``Donut``'s total and what it is called, in its hole (Phase 3127, D91). The total is
    exact where it fits, then in three figures, then smaller; the label is cut to the hole
    and keeps its whole text as its title. ``None`` is a total one of whose slices is
    withheld: subtracting the others from it would give the slice away, so it says so
    instead."""
    label_size = _TICK_FONT_SIZE
    label_y = cy - label_size * 0.6
    value_y = cy + _CENTRE_VALUE_FONT_SIZE * 0.8

    def room(height: float) -> float:
        chord = math.sqrt(max(0.0, inner * inner - height * height))
        return max(0.0, 2.0 * (chord - _AXIS_LABEL_PADDING))

    value_room = room(value_y - cy)
    exact = figure = _WITHHELD_WORD
    if total is not None:
        exact = figure = _exact_value_text(value_format, math.floor(total * 1000000.0 + 0.5) / 1000000.0)
        if _text_width(_CENTRE_VALUE_FONT_SIZE, exact) > value_room:
            figure = _decade_tick_text(value_format, True, total)
    shrunk = math.floor(_CENTRE_VALUE_FONT_SIZE * value_room / _text_width(_CENTRE_VALUE_FONT_SIZE, figure))
    size = _r2(max(label_size, min(_CENTRE_VALUE_FONT_SIZE, shrunk)))
    text = figure if _text_width(size, figure) <= value_room else _ELLIPSIS
    value_style = _text_style(None, "Middle", size, "Loud")
    label_room = room(cy - label_y + label_size * 0.8)
    label_style = _text_style(_LABEL_OPACITY, "Middle", label_size, "Normal")
    words = _literal_text_of(centre_label)
    if words is not None:
        if _text_width(label_size, words) > label_room:
            label_style = _with_tip(label_style, words)
        centre_label = _literal(_truncate_to_width(label_size, label_room, words))
    return [
        _label(cx, _r2(label_y), centre_label, label_style),
        _label(cx, _r2(value_y), _literal(text), value_style if text == exact else _with_tip(value_style, exact)),
    ]


def _pie_shapes(  # noqa: PLR0914
    spec: ChartSpec, data: _SeriesData, v_axis: _ValueAxis, frm: _Frame, plot: _PlotArea
) -> list[Value]:
    """The Pie arm (Phase 638), and the ``Donut`` (Phase 3127) cut from it — polar, cubic-approximated wedges.

    Bounded v1: exactly ONE series (multi-series pie is a grounded-validation
    refusal upstream, never a silent first-series truncation) and non-negative
    values (any negative refuses the geometry). Zero-value categories draw no
    wedge but keep their legend row. Wedges start at 12 o'clock and sweep
    clockwise; arcs are the standard <=90-degree-segment cubic-Bezier
    approximation (the closed `CurveCommand` vocabulary has no arc case,
    deliberately). A lone 100% category degenerates to a `Circle`. Category
    share reads in the legend ("name (NN%)").

    Phase 880 — this emits WEDGES ONLY. The pie's legend was the vertical
    right-hand column the cartesian arms have now converged on, so it is emitted
    by the shared legend in :func:`lower` (from the shared entry list, which
    carries the shares) and honours ``legend_position`` like any other arm. The
    refusal and the shares themselves are computed by the caller, above
    the margins, because the legend's width is layout input."""
    categories = data.categories
    fractions = frm.pie_fractions
    cx = _r2((frm.plot_x0 + plot.plot_x1) / 2.0)
    cy = _r2((plot.plot_y0 + plot.plot_y1) / 2.0)
    radius = 130.0

    def pt(radius: float, a: float) -> Obj:
        return _pt(_r2(cx + radius * math.cos(a)), _r2(cy + radius * math.sin(a)))

    def arc_cubics(radius: float, a0: float, a1: float) -> list[Obj]:
        segments = max(1, int(math.ceil(abs(a1 - a0) / (math.pi / 2.0) - 1e-9)))
        out: list[Obj] = []
        for s in range(segments):
            t0 = a0 + (a1 - a0) * float(s) / float(segments)
            t1 = a0 + (a1 - a0) * float(s + 1) / float(segments)
            k = 4.0 / 3.0 * math.tan((t1 - t0) / 4.0)
            c1x = _r2(cx + radius * (math.cos(t0) - k * math.sin(t0)))
            c1y = _r2(cy + radius * (math.sin(t0) + k * math.cos(t0)))
            c2x = _r2(cx + radius * (math.cos(t1) + k * math.sin(t1)))
            c2y = _r2(cy + radius * (math.sin(t1) - k * math.cos(t1)))
            c1 = _pt(c1x, c1y)
            c2 = _pt(c2x, c2y)
            out.append(Obj("CubicTo", {"control1": c1, "control2": c2, "to": pt(radius, t1)}))
        return out

    inner: float | None = None
    if spec.kind == "Donut":
        inner = radius * (_DONUT_INNER_RATIO if spec.inner_radius is None else spec.inner_radius)

    def wedge(a0: float, a1: float) -> list[Obj]:
        if inner is None:
            start = [Obj("MoveTo", {"to": _pt(cx, cy)}), Obj("LineTo", {"to": pt(radius, a0)})]
            return [*start, *arc_cubics(radius, a0, a1), Obj("Close", {})]
        return [
            Obj("MoveTo", {"to": pt(radius, a0)}),
            *arc_cubics(radius, a0, a1),
            Obj("LineTo", {"to": pt(inner, a1)}),
            *arc_cubics(inner, a1, a0),
            Obj("Close", {}),
        ]

    def ring(inner: float, a0: float) -> list[Obj]:
        """A lone slice's whole ring: the rim one way round and the hole the other, so that
        either fill rule leaves the hole open."""
        a1 = a0 + 2.0 * math.pi
        return [
            Obj("MoveTo", {"to": pt(radius, a0)}),
            *arc_cubics(radius, a0, a1),
            Obj("Close", {}),
            Obj("MoveTo", {"to": pt(inner, a1)}),
            *arc_cubics(inner, a1, a0),
            Obj("Close", {}),
        ]

    starts = [0.0]
    acc = 0.0
    for f in fractions:
        acc = acc + f
        starts.append(acc)
    top = -math.pi / 2.0

    # Half the angular padding comes off each end of every wedge, so the
    # separation is a sliver of absent ink — no surface colour is needed and
    # the result is theme-invariant, which a stroked wedge border could not be.
    half_gap = _WEDGE_GAP_DEGREES * math.pi / 360.0

    pie = data.plotted[0]
    segs: list[Value] = []
    for i in range(data.n):
        f = fractions[i]
        if f > 0.0:
            colour = _colour_for(i)
            # The wedge's own VALUE, not its share. The share is already
            # stated, once, in the legend entry (``name (NN%)``); restating it
            # here would leave the magnitude behind the slice the one number
            # still unreachable.
            slice_style = _with_mark(_style_fill(colour), f"{pie.field}|{categories[i]}")
            mark_style = v_axis.datum_tip(
                _with_fact(slice_style, data.facts[0][i]), pie.words, categories[i], frm.pie_values[i] or 0.0
            )
            if f >= 1.0 - 1e-9:
                # A lone 100% category is a circle — there is no neighbour to
                # separate from, so no padding.
                segs.append(
                    _circle(cx, cy, radius, mark_style) if inner is None else _curve(ring(inner, top), mark_style)
                )
            else:
                a0 = top + 2.0 * math.pi * starts[i] + half_gap
                a1 = top + 2.0 * math.pi * starts[i + 1] - half_gap
                # A wedge narrower than the padding is DROPPED rather than
                # drawn inverted — the alternative is a sliver sweeping the
                # wrong way round the circle, which is a wrong picture, not a
                # small one.
                if a1 > a0:
                    segs.append(_curve(wedge(a0, a1), mark_style))

    if inner is None or spec.centre_label is None:
        return segs
    total = None if any(data.withheld) else sum(v for v in frm.pie_values if v is not None)
    return segs + _donut_centre(spec.centre_label, spec.value_format, total, cx, cy, inner)


def lower_node(node_id: str, spec: ChartSpec, rows: Sequence[Mapping[str, object]]) -> Node:
    """Lower + wrap the ``Drawing`` kind in a node envelope (id + kind)."""
    return Node(id=node_id, kind=lower(spec, rows))


# ═══ Sparkline → Drawing lowering (Phase 1099) ═══════════════════════════════
#
#  The Python leg of the cross-host parity phase over the reference host's
#  ``sparkline-lowering/*`` goldens. What this host replaces is not an algorithm
#  but a PLACEHOLDER: its `Sparkline` arm emitted an em-dash and never read the
#  series at all, so there was nothing to de-duplicate here and the goldens are
#  the whole specification. Every constant below is read off them.
#
#  WHAT THIS IS NOT. It is not a chart. There is no ``ChartSpec``, so no axes,
#  ticks, gridlines, legend, palette, display unit or scale negotiation — and no
#  §4j provenance stamp, which is minted over the canonical wire encoding of a
#  ``ChartSpec`` and which a `Sparkline` has none to hash. It gains the shared
#  GEOMETRY builder, not the provenance record; a consumer that needs a stamped
#  trend line authors a ``Chart``.
#
#  THE GEOMETRY. Over a series of ``n`` values with ``min`` / ``max``: a 100×30
#  viewBox, ``x = i/(n-1)·100`` (a lone point centred at 50), ``y = 30 −
#  (v−min)/range·28 − 1`` (one unit of inset at each edge so a peak is not
#  clipped by the stroke), and ``range = max − min`` except below the ``1e-9``
#  flat guard, where it is ``1.0`` — a constant series sits on its own line
#  rather than dividing by zero. Both coordinates round through the SAME
#  round-half-up-to-2-dp rule (:func:`_r2`) the chart lowering uses. Chrome is
#  one ``Polyline``, ``currentColor`` at stroke-width 1.5, no fill: the mark inks
#  from the surface's own ``color``, so the container still drives it. No title
#  and no description — a sparkline has no spec to summarise, so it carries no
#  accessible name of its own.
#
#  NON-FINITE VALUES ARE NOT SPECIAL-CASED. They propagate through the
#  arithmetic, reach the wire as the canonical ``"NaN"`` / ``"Infinity"`` /
#  ``"-Infinity"`` string sentinels and render as ``0`` through the drawing
#  builder's number form — which is what every other geometry-bearing kind
#  already does with them. That is the input class where a hand-copied path
#  drifts first, so the ``nonfinite-sentinel`` golden pins it and a divergence
#  becomes a failing test rather than an argument. It is also why :func:`_r2`
#  had to become total.
#
#  THE `try` FORM IS THE ONLY ONE. An empty (or unresolved) series has nothing
#  to draw, and the renderer's declared fallback — the ``fuaran-sparkline-empty``
#  em-dash element — is a HOST element rather than a ``Shape``, so the lowering
#  cannot express it and must not pretend to by emitting an empty canvas. The
#  ``empty`` golden is the JSON literal ``null``, which is exactly that fact.

#: The sparkline canvas — 100 × 30 user units, the viewBox every host emits.
_SPARKLINE_WIDTH = 100.0
_SPARKLINE_HEIGHT = 30.0

#: The sparkline stroke width. Corpus-pinned by ``sparkline-lowering/*``.
SPARKLINE_STROKE_WIDTH = 1.5

#: The vertical inset kept at each edge, so a peak or trough is not clipped by
#: the stroke's own width, and the plotted height that leaves.
_SPARKLINE_INSET = 1.0
_SPARKLINE_PLOT_HEIGHT = 28.0

#: The flat-series guard: a range below this is treated as 1.0.
_SPARKLINE_FLAT_EPSILON = 1e-9


def try_lower_sparkline(series: Sequence[float] | None) -> Obj | None:
    """Lower a resolved ``Sparkline`` series to the canonical ``Drawing`` kind
    every conformant host reproduces byte-for-byte — or ``None`` when there is
    nothing to draw, which is the caller's cue to render its declared fallback
    element.

    ``None`` and the empty series take the same branch: an absent series and an
    empty one mean the same thing to a reader, and the guard belongs here at the
    shared seam rather than repeated in each renderer arm.
    """
    if not series:
        return None
    values = [float(v) for v in series]
    n = len(values)
    min_v = min(values)
    max_v = max(values)
    # `inf - -inf` is `inf` and `nan < eps` is False, so a sentinel-bearing
    # series takes the ordinary branch and the non-finites propagate — which is
    # what the `nonfinite-sentinel` golden pins.
    span = max_v - min_v
    value_range = 1.0 if span < _SPARKLINE_FLAT_EPSILON else span
    points = [
        (
            _r2(50.0 if n <= 1 else i / (n - 1) * _SPARKLINE_WIDTH),
            _r2(_SPARKLINE_HEIGHT - (v - min_v) / value_range * _SPARKLINE_PLOT_HEIGHT - _SPARKLINE_INSET),
        )
        for i, v in enumerate(values)
    ]
    return Obj(
        "Drawing",
        {
            "viewBox": Obj(None, {"minX": 0.0, "minY": 0.0, "width": _SPARKLINE_WIDTH, "height": _SPARKLINE_HEIGHT}),
            "shapes": Arr([_polyline(points, _style_stroke("currentColor", SPARKLINE_STROKE_WIDTH))]),
            "style": Obj(None, {}),
        },
    )


def try_lower_sparkline_node(node_id: str, series: Sequence[float] | None) -> Node | None:
    """Lower + wrap the ``Drawing`` kind in a node envelope (id + kind), or
    ``None`` when there is nothing to draw — the :func:`lower_node` shape for the
    sparkline seam."""
    kind = try_lower_sparkline(series)
    return None if kind is None else Node(id=node_id, kind=kind)


# ═══ The data-table alternative (Phase 2804) ════════════════════════════════
#
# The Python twin of the reference host's ``Charts.tableModel`` (Phase 2776). A
# lowered chart is an image to assistive technology: ``role="img"`` with a title
# and a summary of at most 320 characters. The summary is not the data. This is
# the data: beside the drawing, the lowering yields the values its marks were
# drawn from as a table, and the renderer offers it behind a "View as table"
# disclosure the drawing names in ``aria-details``.
#
# WHAT A TABLE HOLDS — a lowering rule, pinned for every host by the corpus's
# ``chart-lowering/table-model/`` goldens:
#
#  * THE CAPTION is the chart's ``title``, carried unresolved; a chart with no
#    title gets a ``Literal`` minted from its kind, "Bar chart data".
#  * THE COLUMNS are the fields the marks read, under the names the chart gives them: the
#    x field, then each series in order, then the interval's low and high ends,
#    the size and the path order when the kind reads them. A heatmap's are its x
#    field, its row field and its value field. A field that orders or withholds
#    rows is not plotted, so it is not a column.
#  * THE ROWS are the rows the chart plotted, in the order the marks were drawn
#    (after ``sort_by``); a heatmap's are one per cell, the first row of an
#    (x, row) pair, in data order.
#  * A CELL is the value's exact readout through the declared ``value_format``
#    (the hover tip's text), the x cell as the category axis projected it, a size
#    or a path order as a plain number, a withheld value as "withheld" and a
#    missing one as an empty cell. Never a zero for a value that is not there.
#  * THE COST CAPS APPLY, as the reference host's admission applies them: a chart
#    of too many rows or series offers no table, nor does a chart with no rows; a
#    chart refused for what its rows hold still does (Phase 3130); and a table
#    longer than ``TABLE_ROW_LIMIT`` holds its first that many rows and says how
#    many there were (``row_count``).

#: The most rows a chart's data table holds: the bound grid's limit, so the two
#: tables a reader meets are cut at the same place.
TABLE_ROW_LIMIT = 1000

#: The reference host's point cap (``ChartLimits.defaults``); its series cap is
#: ``MAX_SERIES``.
_MAX_POINTS = 10_000


@dataclass(frozen=True)
class ChartTable:
    """A chart's data table: what the renderer draws behind the disclosure."""

    #: The chart's ``title``, unresolved, or a ``Literal`` minted from its kind.
    caption: Value
    #: One header per plotted field, in the name the chart gives it: a series stated with a
    #: label, a role or a right axis (Phase 3126) says so here; anything else is the field's
    #: declared name.
    columns: tuple[str, ...]
    #: One row per plotted row, in draw order; at most ``TABLE_ROW_LIMIT``.
    rows: tuple[tuple[str, ...], ...]
    #: How many rows the chart plotted — more than ``rows`` holds past the limit.
    row_count: int


def _table_cell(fmt: Mapping[str, object] | None, withheld: bool, value: float | None) -> str:
    """A value cell: "withheld", the hover tip's exact readout (unscaled, at the
    datum's own precision), or empty when the value is missing."""
    if withheld:
        return _WITHHELD_WORD
    return "" if value is None else _exact_value_text(fmt, value)


def _table_caption(spec: ChartSpec, normalized: bool, plotted: Sequence[_PlottedSeries]) -> Value:
    if spec.title is not None:
        return spec.title
    return _literal(f"{_summary_kind_words(spec.kind, normalized, plotted)} data")


def _series_table(spec: ChartSpec, admitted: list[Mapping[str, object]]) -> ChartTable:
    rows = _sorted_rows(spec, admitted)
    plotted = _plotted_series(spec)
    withheld = [_is_withheld_row(spec.withheld_field, r) for r in rows]

    def read(field_name: str, i: int) -> float | None:
        # A withheld row reads no value: its interval and size go with it.
        return None if withheld[i] else _present_value_of(rows[i], field_name)

    columns: list[tuple[str, Callable[[int], str]]] = [(spec.x_field, lambda i: _string_of(rows[i], spec.x_field))]
    # Phase 2843 (D86) — a faceted chart's facet column follows the x column: it
    # says which panel each row was drawn in.
    # A histogram's row is a bin, so both its bounds lead (Phase 3127).
    bin_end = spec.bin_end_field
    if bin_end is not None:
        columns.append((bin_end, lambda i: _string_of(rows[i], bin_end)))
    facet_field = _facet_applies(spec)
    if facet_field is not None:
        columns.append((facet_field, lambda i: _string_of(rows[i], facet_field)))

    # Phase 3126 — each series' values are the rows' own (never a share of a total) in its
    # own axis's format, and each interval's ends follow the series, in its format too.
    def format_of(s: _PlottedSeries) -> Mapping[str, object] | None:
        return spec.y2_format if s.secondary else spec.value_format

    def series_cell(s: _PlottedSeries) -> Callable[[int], str]:
        return lambda i: _table_cell(format_of(s), withheld[i], read(s.field, i))

    def end_cell(s: _PlottedSeries, interval: tuple[str, str], pick: Callable[..., float]) -> Callable[[int], str]:
        def cell(i: int) -> str:
            lo, hi = read(interval[0], i), read(interval[1], i)
            return _table_cell(format_of(s), withheld[i], None if lo is None or hi is None else pick(lo, hi))

        return cell

    columns.extend((s.words, series_cell(s)) for s in plotted)
    for s in plotted:
        if s.interval is not None:
            columns.append((s.interval[0], end_cell(s, s.interval, min)))
            columns.append((s.interval[1], end_cell(s, s.interval, max)))
    size_field = _scatter_channel(spec, spec.size_field)
    if size_field is not None:

        def size(i: int) -> float | None:
            v = read(size_field, i)
            return v if v is not None and v >= 0.0 else None

        columns.append((size_field, lambda i: _table_cell(None, withheld[i], size(i))))
    # The path order is a position, read off a withheld row too.
    path_field = _scatter_channel(spec, spec.path_field)
    if path_field is not None:
        columns.append((path_field, lambda i: _table_cell(None, False, _present_value_of(rows[i], path_field))))

    return ChartTable(
        caption=_table_caption(spec, _normalized_applies(spec, plotted), plotted),
        columns=tuple(name for name, _ in columns),
        rows=tuple(tuple(cell(i) for _, cell in columns) for i in range(min(len(rows), TABLE_ROW_LIMIT))),
        row_count=len(rows),
    )


def _heatmap_cell_rows[RowT: Mapping[str, object]](
    x_field: str, row_field: str, rows: Sequence[RowT]
) -> list[tuple[str, str, RowT]]:
    """A heatmap's cells as ``(x, row, source row)``, in data order: the first row of
    an (x, row) pair is the cell, and a later row of the pair is never read."""
    cells: dict[tuple[str, str], RowT] = {}
    for r in rows:
        cells.setdefault((_string_of(r, x_field), _string_of(r, row_field)), r)
    return [(x, y, r) for (x, y), r in cells.items()]


def _heatmap_table(spec: ChartSpec, rows: list[Mapping[str, object]]) -> ChartTable:
    row_field = spec.y_fields[0] if spec.y_fields else ""
    value_field = spec.y_fields[1] if len(spec.y_fields) >= 2 else ""
    keyed = _heatmap_cell_rows(spec.x_field, row_field, rows)
    cells: list[tuple[str, ...]] = []
    for x, y, r in keyed:
        withheld = _is_withheld_row(spec.withheld_field, r)
        cells.append((x, y, _table_cell(spec.value_format, withheld, _present_value_of(r, value_field))))
    return ChartTable(
        caption=_table_caption(spec, False, []),
        columns=(spec.x_field, row_field, value_field),
        rows=tuple(cells[:TABLE_ROW_LIMIT]),
        row_count=len(cells),
    )


def _marks_table(spec: ChartSpec, rows: list[Mapping[str, object]]) -> ChartTable:
    """The table of a kind drawn from its marks (Phase 3130, D95): one row a row, the columns
    that name a mark and then those that say what it is worth. A date stands as it is held."""
    names, values = mark_names(spec), mark_values(spec)

    def value(r: Mapping[str, object], column: str) -> str:
        withheld = _is_withheld_row(spec.withheld_field, r)
        if ends_on_time(spec) and not withheld:
            return _string_of(r, column)
        return _table_cell(spec.value_format, withheld, _present_value_of(r, column))

    return ChartTable(
        caption=_table_caption(spec, False, []),
        columns=(*names, *values),
        rows=tuple(
            (*(_string_of(r, f) for f in names), *(value(r, f) for f in values)) for r in rows[:TABLE_ROW_LIMIT]
        ),
        row_count=len(rows),
    )


def table_model(spec: ChartSpec, rows: Sequence[Mapping[str, object]]) -> ChartTable | None:
    """The data-table alternative of a chart: the values its marks are drawn from,
    or ``None`` when there are none to read, because the chart has no rows or has more of
    them, or more series, than the reference host's cost caps read. A chart that is refused
    for what its rows hold has its table all the same (Phase 3130, D95): the picture would
    mislead, and the values do not. A chart naming no series tabulates the series it reads
    off its rows (Phase 2568).
    """
    rows = list(rows)
    if not rows or len(rows) > _MAX_POINTS:
        return None
    if spec.kind == "Heatmap":
        return _heatmap_table(spec, rows)
    spec = _settled_spec(spec)
    if spec.kind in MARK_KINDS:
        return _marks_table(spec, _sorted_rows(spec, rows))
    spec = _named_spec(spec, rows)
    if len(spec.y_fields) > MAX_SERIES:
        return None
    return _series_table(spec, rows)
