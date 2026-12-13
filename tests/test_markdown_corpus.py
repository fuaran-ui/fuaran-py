"""Deterministic GFM markdown renderer — cross-host conformance gate (Phase 292).

Loads the workspace-root corpus ``../wire-format-fixtures/markdown/corpus.json``
and asserts the Python renderer (``fuaran_ui.renderer.markdown``) reproduces
every ``source -> html`` pair byte-for-byte. The F# reference renderer emits the
corpus; this is the Python leg of the §11.1-style cross-host gate
(``Py == corpus``), which together with the F# and TS legs proves
``F# == TS == Py``. Skipped when the corpus is absent (standalone checkout).

**Destination policy (WIRE_FORMAT §14.1).** A fixture MAY carry a ``policy``
naming the policy the render is performed under. The corpus never carries a
policy as *data* — a policy an emission can supply is a policy a hostile
emission can widen — so the host maps the NAME to a policy it CONSTRUCTS, which
is what :data:`_POLICIES` below is.

**Two legs, and both are needed.** The SEAM leg calls
``markdown.to_html_with_egress`` directly — it proves the policy-taking function
is right. The AMBIENT leg renders a ``Markdown`` **node** through
:func:`fuaran_ui.renderer.render_html`, and for the ``denyNonLocal`` fixtures it
names no policy at all — it proves the RENDERER REACHES that function with the
context's policy, which is the fact the seam leg structurally cannot establish.
"""

from __future__ import annotations

import json

import pytest

from _corpus import CORPUS_ROOT, corpus_required
from fuaran_ui import decode_node
from fuaran_ui.model import Node
from fuaran_ui.renderer import markdown, render_html
from fuaran_ui.renderer.egress import (
    DENY_NON_LOCAL_EGRESS,
    PERMISSIVE_EGRESS,
    EgressClass,
    EgressPolicy,
    ExactHost,
    HostSuffix,
    allow_origin,
)

_MARKDOWN_CORPUS = CORPUS_ROOT / "markdown" / "corpus.json"

# `declaredExample` per §14.1's table: denyNonLocal, plus exact host
# `cdn.example` scoped to MEDIA, plus host suffix `docs.example` scoped to
# HYPERLINK. It is what makes the gate falsifiable in both directions — a host
# that refused every non-local destination unconditionally fails its allowed
# fixtures, and one that ignored the policy fails the denyNonLocal ones.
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


def _policy_for(fixture: dict) -> EgressPolicy:
    """The policy this fixture's render is performed under.

    An UNKNOWN name fails loudly rather than falling back to permissive: a
    silent fallback turns a fixture this host cannot evaluate into one it
    appears to pass, which is the one failure mode a conformance gate must not
    have.
    """
    name = fixture.get("policy")
    if name is None:
        return PERMISSIVE_EGRESS
    policy = _POLICIES.get(name)
    if policy is None:
        pytest.fail(
            f"fixture {fixture['id']!r} names an unknown destination policy {name!r}; "
            f"this host constructs only {sorted(_POLICIES)} — see WIRE_FORMAT §14.1"
        )
    return policy


def _markdown_fixtures() -> list[dict]:
    if not _MARKDOWN_CORPUS.is_file():
        return []
    return json.loads(_MARKDOWN_CORPUS.read_text(encoding="utf-8"))["fixtures"]


@corpus_required
def test_markdown_corpus_non_empty() -> None:
    assert len(_markdown_fixtures()) > 0


@corpus_required
def test_markdown_corpus_exercises_a_non_permissive_policy() -> None:
    """At least one fixture must render under a non-permissive policy.

    Without this the whole gate runs on the permissive path, and a host that
    never implemented §14.1 at all would be green on every fixture — the gate
    would be measuring the pure renderer and reporting on the policy.
    """
    named = {f.get("policy") for f in _markdown_fixtures()} - {None, "permissive"}
    assert named, "corpus carries no non-permissive `policy` fixture — the §14.1 leg is vacuous"


@corpus_required
@pytest.mark.parametrize("fixture", _markdown_fixtures(), ids=lambda f: f["id"])
def test_markdown_render_matches_corpus(fixture: dict) -> None:
    policy = _policy_for(fixture)
    citations = [
        markdown.Citation(name=c["name"], reference=c["reference"], label=c.get("label"))
        for c in fixture.get("citations", ())
    ]
    assert markdown.to_html_cited(policy, citations, fixture["source"]) == fixture["html"], fixture["id"]


def _markdown_node(source: str, citations: list | None = None) -> Node:
    """A decoded ``Markdown`` node carrying ``source`` as its literal text."""
    kind: dict = {"$type": "Markdown", "text": source}
    if citations:
        kind["citations"] = citations
    result = decode_node(json.dumps({"id": "md", "kind": kind}))
    assert result.ok, getattr(result, "error", result)
    return result.value


@corpus_required
@pytest.mark.parametrize(
    "fixture",
    [f for f in _markdown_fixtures() if f.get("policy") == "denyNonLocal"],
    ids=lambda f: f["id"],
)
def test_markdown_node_renders_the_deny_fixture_with_no_caller_opt_in(fixture: dict) -> None:
    """The AMBIENT leg — a ``Markdown`` node through the DEFAULT entry point.

    The seam-level leg above proves the policy-taking markdown function is
    correct. It cannot prove the renderer REACHES it: that function existed while
    every emission site still called the pure form, and a decoded tree's egress
    was therefore policy-checked only where a host had remembered to ask.

    So this leg names NO policy at all. ``render_html(node)`` is the whole call —
    exactly what a host that has read nothing about §14.1 writes — and the
    ``denyNonLocal`` fixture's expected HTML must appear byte-exact inside this
    host's markdown wrapper. It is the acceptance criterion ("no caller opt-in")
    expressed as an assertion rather than a claim.
    """
    html = render_html(_markdown_node(fixture["source"], fixture.get("citations")))
    assert fixture["html"] in html, fixture["id"]


@corpus_required
@pytest.mark.parametrize(
    "fixture",
    [f for f in _markdown_fixtures() if f.get("policy") in ("declaredExample", "permissive")],
    ids=lambda f: f["id"],
)
def test_markdown_node_renders_the_named_policy_fixtures(fixture: dict) -> None:
    """The other half of the ambient leg: a host that DECLARES a policy gets it.

    A default-deny that could not be widened by name would pass the leg above
    while being useless, so the two run against the same fixtures from opposite
    directions — the deny cases with nothing named, these with the fixture's own
    policy constructed by this host.
    """
    html = render_html(_markdown_node(fixture["source"], fixture.get("citations")), egress_policy=_policy_for(fixture))
    assert fixture["html"] in html, fixture["id"]


@corpus_required
@pytest.mark.parametrize(
    "fixture",
    [f for f in _markdown_fixtures() if f.get("policy", "permissive") == "permissive" and "citations" not in f],
    ids=lambda f: f["id"],
)
def test_pure_to_html_is_the_permissive_case(fixture: dict) -> None:
    """``to_html`` IS ``to_html_with_egress PERMISSIVE_EGRESS``, byte-for-byte.

    Pinned rather than asserted in prose: the pure function is published surface
    that this corpus has fixed since Phase 292, and it must not acquire a policy
    by default in the act of the renderer gaining one.
    """
    assert markdown.to_html(fixture["source"]) == fixture["html"], fixture["id"]


@corpus_required
def test_markdown_adversarial_limits_corpus() -> None:
    """WIRE_FORMAT §21.9: shared adversarial markdown fixtures stay O(N) and within MaxMarkdownDepth = 32."""
    import time

    from fuaran_ui.limits import MAX_MARKDOWN_DEPTH

    assert MAX_MARKDOWN_DEPTH == 32
    path = CORPUS_ROOT / "limits" / "markdown-adversarial.json"
    if not path.is_file():
        pytest.skip("limits/markdown-adversarial.json absent")
    doc = json.loads(path.read_text(encoding="utf-8"))
    for case in doc["cases"]:
        t0 = time.perf_counter()
        html = markdown.to_html(case["source"])
        elapsed = time.perf_counter() - t0
        assert elapsed < 2.0, f"{case['id']} took {elapsed:.2f}s"
        inv = {**case, **case.get("invariant", {})}
        if "maxBlockquoteDepth" in inv:
            depth = 0
            max_d = 0
            idx = 0
            while idx < len(html):
                if html.startswith("<blockquote>", idx):
                    depth += 1
                    max_d = max(max_d, depth)
                    idx += 12
                elif html.startswith("</blockquote>", idx):
                    depth = max(0, depth - 1)
                    idx += 13
                else:
                    idx += 1
            assert max_d <= inv["maxBlockquoteDepth"], case["id"]
        if "maxListDepth" in inv:
            depth = 0
            max_d = 0
            idx = 0
            while idx < len(html):
                if html.startswith("<ul>", idx) or html.startswith("<ol", idx):
                    depth += 1
                    max_d = max(max_d, depth)
                    idx += 3
                elif html.startswith("</ul>", idx) or html.startswith("</ol>", idx):
                    depth = max(0, depth - 1)
                    idx += 5
                else:
                    idx += 1
            assert max_d <= inv["maxListDepth"], case["id"]
        if "maxLinkCount" in inv:
            assert html.count("<a ") <= inv["maxLinkCount"], case["id"]
        mc = inv.get("mustContain", ())
        for needle in [mc] if isinstance(mc, str) else mc:
            assert needle in html, f"{case['id']}: missing {needle!r}"
        mnc = inv.get("mustNotContain", ())
        for needle in [mnc] if isinstance(mnc, str) else mnc:
            assert needle not in html, f"{case['id']}: forbidden {needle!r}"
