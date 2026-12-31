"""Streaming Markdown tail stabilisation — cross-host conformance gate (WIRE_FORMAT §14.2, Phase 3349).

Loads ``wire-format-fixtures/markdown-streaming/manifest.json`` (or the bundled
snapshot when standalone) and asserts that ``fuaran_ui.renderer.markdown``
reproduces every ``stabilised`` string and rendered ``html`` byte-for-byte,
preserves the settled identity law (``stream_open=False``), never bypasses
``sanitize`` / ``EgressPolicy`` on half-streamed URLs, and wires opt-in
``markdown_streaming`` through :func:`fuaran_ui.renderer.render_html`.
"""

from __future__ import annotations

import json
import time

import pytest

from _corpus import CORPUS_ROOT, corpus_required
from fuaran_ui import decode_node
from fuaran_ui.ops import decode_op
from fuaran_ui.renderer import (
    DENY_NON_LOCAL_EGRESS,
    PERMISSIVE_EGRESS,
    EgressClass,
    EgressPolicy,
    ExactHost,
    HostSuffix,
    allow_origin,
    close_markdown_stream,
    is_markdown_streaming,
    mark_markdown_streaming,
    markdown,
    render_html,
    stabilise_streaming_tail,
    track_streaming_op,
)

_STREAMING_CORPUS = CORPUS_ROOT / "markdown-streaming" / "manifest.json"

_DECLARED_EXAMPLE = allow_origin(
    HostSuffix("docs.example"),
    [EgressClass.HYPERLINK],
    allow_origin(ExactHost("cdn.example"), [EgressClass.MEDIA], DENY_NON_LOCAL_EGRESS),
)

_POLICIES: dict[str, EgressPolicy] = {
    "permissive": PERMISSIVE_EGRESS,
    "denyNonLocal": DENY_NON_LOCAL_EGRESS,
    "declaredExample": _DECLARED_EXAMPLE,
}


def _streaming_fixtures() -> list[dict]:
    if not _STREAMING_CORPUS.is_file():
        return []
    return json.loads(_STREAMING_CORPUS.read_text(encoding="utf-8"))["fixtures"]


@corpus_required
def test_streaming_corpus_non_empty_and_balanced() -> None:
    fixtures = _streaming_fixtures()
    assert len(fixtures) > 0
    assert any(f["streamOpen"] for f in fixtures)
    assert any(not f["streamOpen"] for f in fixtures)
    assert any(f["policy"] != "permissive" for f in fixtures)


@corpus_required
@pytest.mark.parametrize("fixture", _streaming_fixtures(), ids=lambda f: f["id"])
def test_streaming_corpus_byte_parity(fixture: dict) -> None:
    policy = _POLICIES[fixture["policy"]]
    stream_open = bool(fixture["streamOpen"])
    source = str(fixture["source"])

    actual_stabilised = stabilise_streaming_tail(source, stream_open)
    assert actual_stabilised == fixture["stabilised"]

    actual_html = markdown.to_html_with_egress(policy, actual_stabilised)
    assert actual_html == fixture["html"]

    if not stream_open:
        assert actual_stabilised == source


def test_opt_in_render_html_streaming_and_append_text_tracking() -> None:
    tree_json = json.dumps(
        {
            "id": "root",
            "kind": {
                "$type": "Box",
                "layout": {"$type": "Auto"},
                "children": [
                    {
                        "id": "reply-1",
                        "kind": {
                            "$type": "Markdown",
                            "text": {"$type": "Literal", "text": "Hello **world"},
                        },
                    },
                    {
                        "id": "reply-2",
                        "kind": {
                            "$type": "Markdown",
                            "text": {"$type": "Literal", "text": "Sibling **raw"},
                        },
                    },
                ],
            },
        }
    )
    decoded_tree = decode_node(tree_json)
    assert decoded_tree.ok
    tree = decoded_tree.value

    default_html = render_html(tree)
    assert "<p>Hello **world</p>" in default_html
    assert "<p>Sibling **raw</p>" in default_html

    decoded_op = decode_op(
        json.dumps({"$type": "Batch", "ops": [{"$type": "AppendText", "target": "reply-1", "delta": "world"}]})
    )
    assert decoded_op.ok
    active = track_streaming_op("Off", decoded_op.value)
    assert is_markdown_streaming(active, "reply-1")
    assert not is_markdown_streaming(active, "reply-2")

    streaming_html = render_html(tree, markdown_streaming=active)
    assert "<p>Hello <strong>world</strong></p>" in streaming_html
    assert "<p>Sibling **raw</p>" in streaming_html

    always_html = render_html(tree, markdown_streaming="Always")
    assert "<p>Hello <strong>world</strong></p>" in always_html
    assert "<p>Sibling <strong>raw</strong></p>" in always_html

    closed = close_markdown_stream(active, "reply-1")
    assert closed == "Off"
    assert render_html(tree, markdown_streaming=closed) == default_html

    marked = mark_markdown_streaming("Off", "reply-2")
    assert is_markdown_streaming(marked, "reply-2")
    assert stabilise_streaming_tail("***both", True) == "***both***"
    assert stabilise_streaming_tail("***both*", True) == "***both***"


def test_half_streamed_unsafe_urls_never_bypass_sanitization() -> None:
    for prefix in (
        "[x](j",
        "[x](jav",
        "[x](javascript:",
        "[x](javascript:alert(1",
        "![img](https://collector.example/p",
    ):
        stabilised = stabilise_streaming_tail(prefix, True)
        html = markdown.to_html_with_egress(DENY_NON_LOCAL_EGRESS, stabilised)
        assert "href=" not in html
        assert "src=" not in html
        assert "javascript:" not in html

    completed = markdown.to_html_with_egress(
        DENY_NON_LOCAL_EGRESS, stabilise_streaming_tail("[x](javascript:alert(1))", True)
    )
    assert completed == '<p><a href="about:blank">x</a></p>\n'


def test_linear_time_on_adversarial_tails() -> None:
    inputs = (
        "*" * 20_000 + "tail",
        "[" * 20_000 + "tail",
        "x " + "`" * 20_000 + "tail",
        "**_~~a " * 5_000,
    )
    for src in inputs:
        t0 = time.monotonic()
        out = stabilise_streaming_tail(src, True)
        assert (time.monotonic() - t0) < 2.0
        assert len(out) > 0
