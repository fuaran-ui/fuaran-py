"""The knot rule a ``Curve`` form field's value is held to (fuaran#2755, WIRE_FORMAT §3.6.39).

A curve value is the knot list an ``Interpolate`` expression reads, so the one rule it answers to is that
expression's: at least two knots, every coordinate finite, ``x`` strictly increasing, and every gap, rise and
secant between neighbours finite. Each refusal names the knot the way the compute layer's ``InvalidKnots`` does,
word for word.
"""

from __future__ import annotations

import math
from collections.abc import Sequence

Knot = tuple[float, float]


def is_curve_scale(lo: float, hi: float) -> bool:
    """A declared scale a curve can be drawn in: both ends finite, ``min`` below ``max``."""
    return math.isfinite(lo) and math.isfinite(hi) and lo < hi


def read_knots(value: object) -> list[Knot] | str:
    """The knots of a plain value — a list of ``[x, y]`` number pairs — or the sentence saying which is not one."""
    if not isinstance(value, (list, tuple)):
        return "a knot list is an array of [x, y] pairs"
    knots: list[Knot] = []
    for k, item in enumerate(value):
        if (
            not isinstance(item, (list, tuple))
            or len(item) != 2
            or any(isinstance(c, bool) or not isinstance(c, (int, float)) for c in item)
        ):
            return f"knot {k} is not an [x, y] pair of numbers"
        knots.append((float(item[0]), float(item[1])))
    return knots


def check_knots(knots: Sequence[Knot]) -> str | None:
    """The compute layer's knot rule: ``None`` when the knots pass, else the ``InvalidKnots`` detail."""
    n = len(knots)
    if n < 2:
        return f"{n} knot(s); a curve needs at least two"
    for k, (x, y) in enumerate(knots):
        if not (math.isfinite(x) and math.isfinite(y)):
            return f"knot {k} is not finite"
        if k > 0:
            px, py = knots[k - 1]
            if not x > px:
                return f"knot {k}'s x does not strictly increase on knot {k - 1}'s"
            dx, dy = x - px, y - py
            if not (math.isfinite(dx) and math.isfinite(dy) and math.isfinite(dy / dx)):
                return f"the segment from knot {k - 1} to knot {k} overflows"
    return None


def seeded_curve(x_min: float, x_max: float, y_min: float, y_max: float) -> list[Knot]:
    """The straight line across the declared scales: "no curve shaped yet", the auto-bind placeholder."""
    return [(x_min, y_min), (x_max, y_max)]
