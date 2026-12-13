"""WIRE_FORMAT.md §21 resource limits — the shape half of the totality claim.

§6 promises every wire-shape violation surfaces a structured, recoverable error
and never a throw. That held on semantics and was false on shape: ``decode_node``
caught ``ValueError`` around ``json.loads`` while CPython raises
``RecursionError`` on deep nesting, so a payload of ``[[[[[…`` escaped the
decoder as a throw.

Both halves are asserted here, and the second is the one easy to leave out: a
limit that refused everything would pass a refusal-only suite. So each bound is
tested from BOTH sides — the largest conformant document MUST decode (§21.2
rule 1: refusing it is non-conformance, not conservatism) and the smallest
over-limit one MUST be refused (rule 2).
"""

from __future__ import annotations

import json

from fuaran_ui.limits import (
    MAX_ARRAY_LENGTH,
    MAX_JSON_DEPTH,
    MAX_MARKDOWN_DEPTH,
    MAX_NODE_DEPTH,
    MAX_NODES,
    MAX_SKELETON_ROWS,
    MAX_STRING_LENGTH,
)
from fuaran_ui.ops.decode import decode_op
from fuaran_ui.result import CODES, INVALID_JSON, LIMIT_EXCEEDED
from fuaran_ui.schema.decode import decode_node

_BOX_OPEN = (
    '{"id":"n","kind":{"$type":"Box","role":"Group",'
    '"layout":{"$type":"Flex","direction":"Vertical","wrap":false},"children":['
)
_BOX_LEAF = (
    '{"id":"leaf","kind":{"$type":"Box","role":"Group",'
    '"layout":{"$type":"Flex","direction":"Vertical","wrap":false},"children":[]}}'
)


def nested_nodes(n: int) -> str:
    """A chain of ``n`` nested Box nodes, innermost an empty Box."""
    return _BOX_OPEN * (n - 1) + _BOX_LEAF + "]}}" * (n - 1)


def nested_batch(n: int) -> str:
    """A chain of ``n`` nested ``Batch`` ops, innermost a ``RemoveNode``."""
    return '{"$type":"Batch","ops":[' * (n - 1) + '{"$type":"RemoveNode","target":"x"}' + "]}" * (n - 1)


# ── the code itself ─────────────────────────────────────────────────────────


def test_limit_exceeded_is_a_canonical_code() -> None:
    assert LIMIT_EXCEEDED in CODES


# ── the node-depth bound ────────────────────────────────────────────────────


def test_accepts_a_tree_at_exactly_max_node_depth() -> None:
    # Rule 1 — refusing a conformant document is non-conformance, not caution.
    result = decode_node(nested_nodes(MAX_NODE_DEPTH))
    assert result.ok, getattr(result, "error", None)


def test_refuses_one_level_past_max_node_depth() -> None:
    result = decode_node(nested_nodes(MAX_NODE_DEPTH + 1))
    assert not result.ok
    assert result.error.code == LIMIT_EXCEEDED
    # Rule 2 — a limit breach is not a syntax error.
    assert result.error.code != INVALID_JSON
    assert str(MAX_NODE_DEPTH) in result.error.message


def test_refuses_a_deep_tree_by_returning_not_raising() -> None:
    # The original defect in one line: this used to escape as RecursionError.
    result = decode_node(nested_nodes(5000))
    assert not result.ok
    assert result.error.code == LIMIT_EXCEEDED


# ── the op-decoder axis ─────────────────────────────────────────────────────
#
# §21.5's note for implementers: bounding the node decoder is NOT sufficient,
# because Batch makes the op decoder self-recursive on a separate axis.


def test_accepts_nested_batch_at_exactly_max_node_depth() -> None:
    result = decode_op(nested_batch(MAX_NODE_DEPTH))
    assert result.ok, getattr(result, "error", None)


def test_refuses_nested_batch_one_level_past_the_limit() -> None:
    result = decode_op(nested_batch(MAX_NODE_DEPTH + 1))
    assert not result.ok
    assert result.error.code == LIMIT_EXCEEDED


def test_refuses_deeply_nested_batch_by_returning_not_raising() -> None:
    result = decode_op(nested_batch(5000))
    assert not result.ok
    assert result.error.code == LIMIT_EXCEEDED


def test_op_axis_is_counted_separately_from_the_node_axis() -> None:
    # A Batch chain within the op bound whose payload node is within the node
    # bound must decode. If the two shared one counter this would breach at the
    # sum of the two depths.
    inner = '{"$type":"ReplaceRoot","node":' + nested_nodes(MAX_NODE_DEPTH) + "}"
    doc = '{"$type":"Batch","ops":[' * (MAX_NODE_DEPTH - 1) + inner + "]}" * (MAX_NODE_DEPTH - 1)
    result = decode_op(doc)
    assert result.ok, getattr(result, "error", None)


# ── the syntactic and linear bounds ─────────────────────────────────────────


def test_refuses_bare_nesting_past_max_json_depth() -> None:
    n = MAX_JSON_DEPTH + 1
    result = decode_node("[" * n + "]" * n)
    assert not result.ok
    # Well-formed but too deep — LIMIT_EXCEEDED, never INVALID_JSON (rule 2).
    assert result.error.code == LIMIT_EXCEEDED


def test_accepts_bare_nesting_at_exactly_max_json_depth() -> None:
    # It is not a valid NODE, so the decode fails — but it must fail on SHAPE,
    # not on the limit. This is what stops the syntactic guard being set one
    # level too tight, which a refusal-only test could never detect.
    n = MAX_JSON_DEPTH
    result = decode_node("[" * n + "]" * n)
    assert not result.ok
    assert result.error.code != LIMIT_EXCEEDED


def test_a_scalar_in_the_deepest_container_adds_no_level() -> None:
    # §21.1 counts every `{` and `[`; the scalar inside the 256th container is not
    # a 257th level. The shape check charged it one until Phase 2653, refusing a
    # document every other host accepts.
    n = MAX_JSON_DEPTH
    result = decode_node("[" * n + "0" + "]" * n)
    assert not result.ok
    assert result.error.code != LIMIT_EXCEEDED


def test_still_calls_genuinely_malformed_input_invalid_json() -> None:
    # Non-vacuity for the classification: it must distinguish, not relabel.
    result = decode_node("}{ not json")
    assert not result.ok
    assert result.error.code == INVALID_JSON


def test_refuses_an_over_long_string() -> None:
    doc = json.dumps({"id": "x", "kind": {"$type": "Text", "text": "a" * (MAX_STRING_LENGTH + 1)}})
    result = decode_node(doc)
    assert not result.ok
    assert result.error.code == LIMIT_EXCEEDED


def test_refuses_an_over_long_array() -> None:
    doc = "[" + ",".join(["1"] * (MAX_ARRAY_LENGTH + 1)) + "]"
    result = decode_node(doc)
    assert not result.ok
    assert result.error.code == LIMIT_EXCEEDED


# ── the counters do not leak between calls ──────────────────────────────────
#
# The counters are module-level, so the one way this goes wrong is a walk
# raising part-way and leaving one poisoned for the next caller. The decoders
# decrement in `finally` and the entry points reset; these say so.


def test_a_refused_deep_decode_does_not_poison_the_next() -> None:
    assert not decode_node(nested_nodes(MAX_NODE_DEPTH + 1)).ok
    assert decode_node(nested_nodes(MAX_NODE_DEPTH)).ok


def test_a_shape_failure_does_not_poison_the_next_decode() -> None:
    assert not decode_node('{"id":"x","kind":{"$type":"NoSuchKind"}}').ok
    assert decode_node(nested_nodes(MAX_NODE_DEPTH)).ok


def test_a_refused_op_decode_does_not_poison_the_next() -> None:
    assert not decode_op(nested_batch(MAX_NODE_DEPTH + 1)).ok
    assert decode_op(nested_batch(MAX_NODE_DEPTH)).ok


def _nested_local_binding(levels: int) -> str:
    head = '{"$type":"Local","flushOn":{"$type":"OnBlur"},"format":"<closure>","initialFrom":'
    leaf = '{"$type":"Static","value":"ok"}'
    inner = head * (levels - 1) + leaf + ',"parse":"<closure>"}' * (levels - 1)
    return json.dumps({"id": "lb", "kind": {"$type": "Text", "text": {"$type": "Bound", "binding": json.loads(inner)}}})


def _nested_shape_groups(levels: int) -> str:
    shape: dict = {"$type": "Circle", "cx": 5, "cy": 5, "r": 2, "style": {}}
    for _ in range(levels - 1):
        shape = {"$type": "Group", "children": [shape], "style": {}}
    return json.dumps(
        {
            "id": "sg",
            "kind": {
                "$type": "Drawing",
                "shapes": [shape],
                "style": {},
                "viewBox": {"height": 100, "minX": 0, "minY": 0, "width": 200},
            },
        }
    )


def test_binding_and_shape_group_depth_boundaries() -> None:
    assert MAX_MARKDOWN_DEPTH == 32
    ok_binding = decode_node(_nested_local_binding(MAX_NODE_DEPTH))
    assert ok_binding.ok, getattr(ok_binding, "error", None)
    bad_binding = decode_node(_nested_local_binding(MAX_NODE_DEPTH + 1))
    assert not bad_binding.ok
    assert bad_binding.error.code == LIMIT_EXCEEDED

    ok_shape = decode_node(_nested_shape_groups(MAX_NODE_DEPTH))
    assert ok_shape.ok, getattr(ok_shape, "error", None)
    bad_shape = decode_node(_nested_shape_groups(MAX_NODE_DEPTH + 1))
    assert not bad_shape.ok
    assert bad_shape.error.code == LIMIT_EXCEEDED


def test_renderer_fragment_cycle_budget_skeleton_drawing_and_binding_caps() -> None:
    from fuaran_ui.model import Arr, Node, Obj
    from fuaran_ui.renderer import render_email, render_html, render_markdown
    from fuaran_ui.renderer.render import Renderer
    from fuaran_ui.renderer.speech import project as project_speech

    # Hand-built >24-deep Shape.Group and Format chain exercise renderer-layer truncation too.
    deep_shape: Obj = Obj("Circle", {"cx": 5, "cy": 5, "r": 2, "style": Obj(None, {})})
    for _ in range(MAX_NODE_DEPTH + 3):
        deep_shape = Obj("Group", {"children": Arr([deep_shape]), "style": Obj(None, {})})
    drawing_doc = Node(
        "d",
        Obj("Drawing", {"shapes": Arr([deep_shape]), "viewBox": Obj(None, {"width": 10, "height": 10})}),
        {},
    )
    svg_html = render_html(drawing_doc)
    assert 'data-fuaran-drawing-depth="exceeded"' in svg_html

    fmt_chain: Obj = Obj("Static", {"value": 42})
    for _ in range(MAX_NODE_DEPTH + 4):
        fmt_chain = Obj(
            "Format",
            {
                "format": Obj("Number", {}),
                "locale": Obj("Ambient", {}),
                "source": fmt_chain,
            },
        )
    deep_fmt_node = Node("f", Obj("Text", {"text": Obj("Bound", {"binding": fmt_chain})}), {})
    assert render_html(deep_fmt_node)  # does not raise RecursionError

    # Shared limits/ corpus fixtures when present.
    from _corpus import CORPUS_ROOT

    limits_dir = CORPUS_ROOT / "limits"
    if not (limits_dir / "manifest.json").is_file():
        return

    for name in ("binding-over-max-depth.json", "shape-group-over-max-depth.json", "theme-json-over-max-depth.json"):
        res = decode_node((limits_dir / name).read_text(encoding="utf-8"))
        assert not res.ok, name
        assert res.error.code == LIMIT_EXCEEDED, name

    cyc = decode_node((limits_dir / "fragment-cycle.json").read_text(encoding="utf-8"))
    assert cyc.ok, getattr(cyc, "error", None)
    cyc_html = render_html(cyc.value)
    assert "data-fuaran-fragment-cycle" in cyc_html
    assert render_markdown(cyc.value)
    assert render_email(cyc.value)
    project_speech(cyc.value)

    dag_over = decode_node((limits_dir / "fragment-dag-explosion.json").read_text(encoding="utf-8"))
    assert dag_over.ok, getattr(dag_over, "error", None)
    over_html = render_html(dag_over.value)
    assert 'data-fuaran-fragment-budget="exceeded"' in over_html
    assert render_markdown(dag_over.value)
    assert render_email(dag_over.value)
    project_speech(dag_over.value)

    dag_within = decode_node((limits_dir / "fragment-dag-within-budget.json").read_text(encoding="utf-8"))
    assert dag_within.ok, getattr(dag_within, "error", None)
    within_html = render_html(dag_within.value)
    assert 'data-fuaran-fragment-budget="exceeded"' not in within_html

    skel_over = decode_node((limits_dir / "skeleton-cumulative-over-limit.json").read_text(encoding="utf-8"))
    assert skel_over.ok, getattr(skel_over, "error", None)
    skel_over_html = render_html(skel_over.value)
    assert skel_over_html.count("fuaran-skeleton-row") == MAX_SKELETON_ROWS
    assert 'data-fuaran-skeleton-truncated="true"' in skel_over_html

    skel_frag = decode_node((limits_dir / "skeleton-cumulative-via-fragment.json").read_text(encoding="utf-8"))
    assert skel_frag.ok, getattr(skel_frag, "error", None)
    skel_frag_html = render_html(skel_frag.value)
    assert skel_frag_html.count("fuaran-skeleton-row") == MAX_SKELETON_ROWS
    assert 'data-fuaran-skeleton-truncated="true"' in skel_frag_html

    skel_within = decode_node((limits_dir / "skeleton-cumulative-within-limit.json").read_text(encoding="utf-8"))
    assert skel_within.ok, getattr(skel_within, "error", None)
    skel_within_html = render_html(skel_within.value)
    assert skel_within_html.count("fuaran-skeleton-row") == MAX_SKELETON_ROWS
    assert 'data-fuaran-skeleton-truncated="true"' not in skel_within_html
    assert isinstance(Renderer(None, {}), Renderer)
    assert MAX_NODES == 100000
