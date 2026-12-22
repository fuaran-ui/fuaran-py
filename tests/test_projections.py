"""The two static projections — the markdown document and the email-safe digest (fuaran#1176).

Three families of assertion, and they prove different things:

* **Scope completeness**, measured against the render-fidelity manifest rather than against a
  list in this file. A new ``NodeKind`` cannot arrive with no declared posture in either
  projection, and every kind the manifest calls ``behavioural`` must be ``openLive`` in both —
  the derivation that stops a dead control reaching an inbox.
* **Output properties**, each with its falsifier: determinism run twice, the email lint run
  BOTH ways (clean over real output, and reddening on a planted construct — a lint that could
  not fail would be decoration), and the markdown escape checked by pushing the output through
  the host's own §14 renderer and asserting the hostile text came back as text.
* **The three-projection agreement** the phase's acceptance criterion names: one tree, three
  outputs, each byte-stable.
"""

from __future__ import annotations

import json

import pytest

from _corpus import CORPUS_ROOT
from fuaran_ui import decode_node, encode_node
from fuaran_ui.model import Node
from fuaran_ui.renderer import (
    DEFAULT_EMAIL_OPTIONS,
    EmailOptions,
    MarkdownOptions,
    lint,
    project_speech,
    render_email,
    render_email_document,
    render_html,
    render_markdown,
    speech_plain_text,
)
from fuaran_ui.renderer import document as doc
from fuaran_ui.renderer import email as digest
from fuaran_ui.renderer import markdown as gfm
from fuaran_ui.renderer.projection import (
    behavioural_wire_kinds,
    duplicate_kinds,
    missing_kinds,
    unknown_kinds,
)
from fuaran_ui.schema.types import ChartInterval, ChartSeriesSpec, ChartSort
from fuaran_ui.ui import binding, node
from fuaran_ui.ui import fuaran as F

_FIDELITY = CORPUS_ROOT / "render-fidelity.json"

# Gated on the ARTEFACT, not on `corpus_required`. The committed offline snapshot pins the
# certification families and deliberately does not carry `render-fidelity.json`, so a checkout
# with no sibling authority has a corpus and no manifest — a state `corpus_required` reports as
# "present" and these tests would then fail on a missing file rather than skip.
fidelity_required = pytest.mark.skipif(
    not _FIDELITY.is_file(),
    reason=f"render-fidelity manifest not found at {_FIDELITY}",
)

_PROJECTIONS = [
    pytest.param(digest.SCOPE, digest._DISPATCH, id="email"),
    pytest.param(doc.SCOPE, doc._DISPATCH, id="document"),
]


def _manifest() -> dict:
    return json.loads(_FIDELITY.read_text(encoding="utf-8"))


def _canonical_kinds() -> list[str]:
    return [row["kind"] for row in _manifest()["kinds"] if isinstance(row.get("kind"), str)]


def _decoded(tree) -> Node:
    result = decode_node(encode_node(tree.to_wire()))
    assert result.ok, result.error
    return result.value


# ── Scope completeness (the contract half) ──────────────────────────────────


@fidelity_required
@pytest.mark.parametrize(("scope", "dispatch"), _PROJECTIONS)
def test_scope_declares_every_canonical_kind(scope, dispatch) -> None:
    """A new NodeKind cannot arrive with no declared posture.

    Measured against the manifest, not against a list here: a second enumeration would drift
    from the artefact silently, and the drift would look exactly like coverage.
    """
    assert missing_kinds(scope, _canonical_kinds()) == []


@fidelity_required
@pytest.mark.parametrize(("scope", "dispatch"), _PROJECTIONS)
def test_scope_declares_nothing_the_wire_format_lacks(scope, dispatch) -> None:
    """The converse: a row kept for a renamed or withdrawn kind is dead weight reading as coverage."""
    assert unknown_kinds(scope, _canonical_kinds()) == []


@pytest.mark.parametrize(("scope", "dispatch"), _PROJECTIONS)
def test_scope_has_no_duplicate_rows(scope, dispatch) -> None:
    assert duplicate_kinds(scope) == []


@pytest.mark.parametrize(("scope", "dispatch"), _PROJECTIONS)
def test_every_row_carries_its_reasoning(scope, dispatch) -> None:
    """A disposition with no note records a verdict and none of the argument for it."""
    assert [kind for kind, d in scope if len(d.note) < 20] == []


@fidelity_required
@pytest.mark.parametrize(("scope", "dispatch"), _PROJECTIONS)
def test_every_behavioural_kind_projects_to_open_live(scope, dispatch) -> None:
    """The derivation that stops a dead control reaching a static target.

    ``behavioural`` means "inert server-side, gains behaviour at hydration"; a target that
    hydrates nothing must therefore link to it rather than draw it. Derived from the manifest,
    so a NEW interactive kind reddens here rather than shipping.
    """
    interactive = behavioural_wire_kinds(_manifest())
    assert interactive, "the manifest declares no behavioural kind — this check would be vacuous"
    declared = dict(scope)
    assert [k for k in interactive if declared[k].kind != "openLive"] == []


@fidelity_required
@pytest.mark.parametrize(("scope", "dispatch"), _PROJECTIONS)
def test_every_canonical_kind_has_a_dispatch_arm(scope, dispatch) -> None:
    """A declared posture with no arm behind it renders the unprojected note, not the posture."""
    assert [k for k in _canonical_kinds() if k not in dispatch] == []


# ── The tree the output assertions are made against ─────────────────────────


def _broad_tree():
    """One tree exercising a rendered, a structural, an open-live and an omitted kind."""
    rows = [{"region": "EMEA", "revenue": 8300.0}, {"region": "APAC", "revenue": 6800.0}]
    return F.dashboard(
        "dash",
        children=[
            F.heading("title", "Revenue by region", level=1),
            F.stack(
                "kpis",
                orientation="Horizontal",
                children=[
                    F.metric("m-total", label="Total revenue", value=15100.0, subtext="week to date"),
                    F.metric("m-units", label="Units", value=1700),
                ],
            ),
            node.with_tone("Info", F.callout("note", body="Africa is 8% of revenue.", heading="Watch")),
            F.list("bullets", items=["First point", "Second point"]),
            F.table("rows", headers=["Region", "Revenue"], rows=[["EMEA", "8,300"], ["APAC", "6,800"]]),
            F.link("more", href="/reports/weekly", label="Full report"),
            node.bare(
                F.chart(
                    "revenue-chart",
                    source=binding.static(rows),
                    x_field="region",
                    y_fields=["revenue"],
                    kind="Bar",
                    title="Revenue",
                )
            ),
            F.button("refresh", label="Refresh"),
            F.icon("deco", name="star"),
        ],
    )


# ── Determinism ─────────────────────────────────────────────────────────────


def test_all_three_projections_are_byte_stable_across_runs() -> None:
    """The acceptance criterion, stated as a test.

    Run twice from the same tree and the same options: identical bytes. The failure this
    catches is a projection that reached for a clock, a fresh id, or an unordered collection —
    none of which announce themselves in a single run's output.
    """
    tree = _decoded(_broad_tree())
    for render in (
        lambda: render_markdown(tree, title="Weekly"),
        lambda: render_email_document(tree, "Weekly"),
        lambda: render_html(tree),
    ):
        assert render() == render()


def test_the_document_and_the_digest_read_the_same_figures() -> None:
    """A digest that disagreed with the page about a number would be worse than no digest.

    Both projections resolve through the renderer's own number formatting, so the same value
    appears in both — this pins the shared path rather than two coincidentally-equal formats.
    """
    tree = _decoded(_broad_tree())
    md = render_markdown(tree)
    html = render_email(tree)
    for figure in ("15100", "1700"):
        assert figure in md
        assert figure in html


# ── The email lint, both ways ───────────────────────────────────────────────


def test_the_digest_trips_no_hostile_construct() -> None:
    tree = _decoded(_broad_tree())
    assert lint(render_email_document(tree, "Weekly")) == []


def test_the_digest_lint_reddens_on_a_planted_construct() -> None:
    """The go-red half.

    A lint that has only ever been observed passing is indistinguishable from one that cannot
    fail, and every construct below is one this projection is specifically supposed never to
    emit.
    """
    for planted, expected in (
        ('<div style="display:flex">x</div>', {"EMAIL-DIV-LAYOUT", "EMAIL-FLEX"}),
        ("<script>x()</script>", {"EMAIL-SCRIPT"}),
        ('<link rel="stylesheet" href="x.css">', {"EMAIL-EXTERNAL-CSS"}),
        ('<button type="button">Go</button>', {"EMAIL-CONTROL"}),
        ('<svg viewBox="0 0 1 1"></svg>', {"EMAIL-EMBED"}),
        ("<style>p{color:red}</style>", {"EMAIL-EXTERNAL-CSS"}),
    ):
        codes = {f.code for f in lint(planted)}
        assert expected <= codes, f"{planted!r} produced {codes}"


def test_the_digest_emits_no_control_for_an_interactive_kind() -> None:
    """The scope line, checked in the bytes rather than in the table.

    A ``Button`` in the tree must reach the inbox as a labelled affordance and never as a
    control — which is the one thing the table could declare correctly while the renderer did
    something else.
    """
    tree = _decoded(F.dashboard("d", children=[F.button("go", label="Refresh")]))
    html = render_email(tree)
    assert "<button" not in html
    # "Action", not "Refresh": the affordance's words are the node's declared ACCESSIBLE
    # label where it has one, and the kind name otherwise — the reference host's rule, kept
    # rather than improved on, because a button's `label` is a verb for a control that is not
    # there ("Refresh — open live" promises the digest can refresh) while the accessible label
    # names the thing.
    assert "Action — available in the live view" in html


def test_a_declared_live_surface_turns_the_note_into_a_link() -> None:
    tree = _decoded(F.dashboard("d", children=[F.button("go", label="Refresh")]))
    html = render_email(tree, options=EmailOptions(live_url="https://app.example/weekly"))
    assert 'href="https://app.example/weekly#go"' in html
    assert "Action — open live" in html


def test_a_closed_toast_is_omitted_from_both_projections() -> None:
    """OMITTED rather than hidden: a notification that leaks into a projection it was closed
    in is a disclosure bug, and neither target honours ``hidden`` reliably."""
    tree = _decoded(
        F.dashboard("d", children=[node.with_tone("Critical", F.toast("t", message="Deploy failed", open=False))])
    )
    assert "Deploy failed" not in render_email(tree)
    assert "Deploy failed" not in render_markdown(tree)


# ── The markdown escape, checked through the host's own §14 renderer ────────

_HOSTILE_TEXT = "# not a heading, - not a list, 1. not ordered, > not a quote, *not emphasis*, [not](a link)"


def test_no_resolved_text_lands_at_block_start() -> None:
    """The invariant the narrowed escape set rests on.

    ``_INLINE_SPECIALS`` deliberately omits the leading-position constructs, on the grounds
    that no arm ever emits resolved text as a block's first character. This is the falsifier:
    a tree whose every text slot begins with a block construct, pushed through the host's own
    §14 renderer, must come back with that text as TEXT — no heading, no list, no blockquote
    the tree did not declare.
    """
    tree = _decoded(
        F.dashboard(
            "d",
            children=[
                F.metric("m", label=_HOSTILE_TEXT, value=1.0),
                F.label_value_row("lv", label=_HOSTILE_TEXT, value=2.0),
                F.progress("p", fraction=0.5, label=_HOSTILE_TEXT),
                F.list("l", items=[_HOSTILE_TEXT]),
                F.callout("c", body=_HOSTILE_TEXT),
                F.badge("b", label=_HOSTILE_TEXT),
            ],
        )
    )
    html = gfm.to_html(render_markdown(tree))
    # The literal text survived: no emphasis was manufactured out of the asterisks and no
    # anchor out of the brackets.
    assert "not emphasis" in html
    assert "<em>not emphasis</em>" not in html
    assert "<a href" not in html
    # And nothing became a heading it was not: the tree declares no heading at all.
    assert "<h1" not in html and "<h2" not in html and "<h3" not in html


def test_a_table_cell_survives_a_pipe_and_a_newline() -> None:
    """A raw pipe ends the cell and a newline ends the row, and a ragged GFM table is silently
    read as a paragraph — so the data would simply be gone rather than mis-rendered."""
    tree = _decoded(
        F.dashboard(
            "d",
            children=[F.table("t", headers=["a|b"], rows=[["one|two"], ["line\nbreak"]])],
        )
    )
    md = render_markdown(tree)
    html = gfm.to_html(md)
    assert "<table" in html
    assert md.count("\n|") >= 3  # header, delimiter, and each row on its own line
    assert "one|two" not in md  # the raw pipe never reaches the cell


# ── Charts: the two honest readings ─────────────────────────────────────────


def test_a_chart_carries_its_picture_under_svg_mode() -> None:
    tree = _decoded(_broad_tree())
    md = render_markdown(tree, options=MarkdownOptions(charts="svg"))
    assert "<svg" in md
    # The bare element, with none of the page's wrapper markup around it.
    assert "<div><svg" not in md


def test_a_chart_carries_its_data_under_table_mode() -> None:
    tree = _decoded(_broad_tree())
    md = render_markdown(tree, options=MarkdownOptions(charts="table"))
    assert "<svg" not in md
    assert "| region | revenue |" in md
    assert "| EMEA | 8300 |" in md


def _series_chart(rows: list[dict], y_fields: list[str]) -> Node:
    return _decoded(
        node.bare(
            F.chart("c", source=binding.static(rows), x_field="region", y_fields=y_fields, kind="Bar", title="Mix")
        )
    )


# Mixed columns: `units` and `cost` are numeric everywhere; `note` is text; `flag` is a
# boolean; `zeta` is numeric in one row and text in another, so it is disqualified.
_MIXED_ROWS = [
    {"region": "EMEA", "units": 3, "note": "a", "cost": 1.5, "flag": True, "zeta": 1},
    {"region": "APAC", "units": 4, "note": "b", "cost": 2.5, "flag": False, "zeta": "x"},
]


def test_a_chart_naming_no_series_tabulates_the_derived_series() -> None:
    """Phase 2872: an empty ``yFields`` draws every numeric column, so the table mode shows
    the same columns the drawing and its data table read, in the reference (Ordinal) order."""
    md = render_markdown(_series_chart(_MIXED_ROWS, []), options=MarkdownOptions(charts="table"))
    assert "| region | cost | units |" in md
    assert "| EMEA | 1.5 | 3 |" in md
    assert "| APAC | 2.5 | 4 |" in md
    for excluded in ("note", "flag", "zeta"):
        assert excluded not in md


def test_a_chart_naming_its_series_tabulates_them_as_authored() -> None:
    md = render_markdown(_series_chart(_MIXED_ROWS, ["units", "note"]), options=MarkdownOptions(charts="table"))
    assert "| region | units | note |" in md
    assert "| EMEA | 3 | a |" in md


def test_a_chart_deriving_more_series_than_the_cap_offers_no_table() -> None:
    """Over ``MAX_SERIES`` the drawing is the refusal and the chart offers no data table, so
    the table mode tabulates nothing either — never a silently truncated table."""
    from fuaran_ui.charts import MAX_SERIES

    wide = [{"region": r, **{f"s{i:02d}": i for i in range(MAX_SERIES + 1)}} for r in ("EMEA", "APAC")]
    md = render_markdown(_series_chart(wide, []), options=MarkdownOptions(charts="table"))
    assert "|" not in md
    assert "Mix — available in the live view" in md
    at_cap = [{"region": r, **{f"s{i:02d}": i for i in range(MAX_SERIES)}} for r in ("EMEA", "APAC")]
    md = render_markdown(_series_chart(at_cap, []), options=MarkdownOptions(charts="table"))
    assert f"| s{MAX_SERIES - 1:02d} |" in md


# ── A withheld row's values reach no reader (WIRE_FORMAT §3.6.36) ───────────

#: The value a disclosure gate suppressed: no projection may print it.
_SECRET = 918273

_WITHHELD_ROWS = [
    {"region": "EMEA", "units": 3, "cost": 1.5, "suppressed": False},
    {"region": "APAC", "units": _SECRET, "cost": _SECRET + 1, "suppressed": True},
]


def _withheld_table(rows: list[dict], **chart) -> str:
    chart = {"kind": "Bar", "x_field": "region", "withheld_field": "suppressed", **chart}
    tree = _decoded(node.bare(F.chart("c", source=binding.static(rows), title="Mix", **chart)))
    return render_markdown(tree, options=MarkdownOptions(charts="table"))


@pytest.mark.parametrize(
    ("named", "header"),
    [
        pytest.param({"y_fields": ["units", "cost"]}, "| region | units | cost |", id="yFields"),
        pytest.param(
            {"series": [ChartSeriesSpec("units"), ChartSeriesSpec("cost", kind="Line")]},
            "| region | units | cost |",
            id="series",
        ),
        pytest.param({"y_fields": []}, "| region | cost | units |", id="derived"),
    ],
)
def test_a_withheld_row_keeps_its_category_and_prints_no_value(named: dict, header: str) -> None:
    md = _withheld_table(_WITHHELD_ROWS, **named)
    assert header in md
    assert "| APAC | withheld | withheld |" in md
    assert str(_SECRET)[:5] not in md
    assert "1.5" in md  # a released row keeps its values


def test_a_withheld_heatmap_cell_keeps_both_its_keys_and_the_first_row_of_a_pair_wins() -> None:
    rows = [
        {"region": "EMEA", "quarter": "Q1", "units": 3, "suppressed": False},
        {"region": "APAC", "quarter": "Q1", "units": _SECRET, "suppressed": True},
        # The pair is withheld already: a later row of it is never read.
        {"region": "APAC", "quarter": "Q1", "units": _SECRET, "suppressed": False},
        # The pair is released already: a later withheld row does not change it.
        {"region": "EMEA", "quarter": "Q1", "units": _SECRET, "suppressed": True},
    ]
    md = _withheld_table(rows, kind="Heatmap", y_fields=["quarter", "units"])
    body = [line for line in md.splitlines() if line.startswith("|")][2:]
    assert body == ["| EMEA | Q1 | 3 |", "| APAC | Q1 | withheld |"]


@pytest.mark.parametrize("flag", ["true", 1, None, False])
def test_only_the_boolean_true_withholds_a_row(flag: object) -> None:
    rows = [{"region": "APAC", "units": 41, "suppressed": flag}]
    md = _withheld_table(rows, y_fields=["units"])
    assert "| APAC | 41 |" in md
    assert "withheld" not in md


def _withheld_probe(secret: float, kind: str, extra: dict) -> Node:
    """A chart whose one withheld row holds ``secret`` in every column a mark could read."""

    def row(i: int, value: float, withheld: bool) -> dict:
        return {"x": i, "cat": f"c{i}", "row": "r", "a": value, "b": value, "lo": value - 1, "hi": value + 1} | {
            "size": value,
            "suppressed": withheld,
        }

    rows = [row(1, 10, False), row(2, secret, True), row(3, 30, False)]
    y_fields = {"Heatmap": ["row", "a"], "Pie": ["a"]}.get(kind, ["a", "b"])
    chart = {"y_fields": y_fields, "x_field": "x" if kind == "Scatter" else "cat", "data_labels": "Ends"} | extra
    if "series" in chart:
        del chart["y_fields"]
    return _decoded(
        node.bare(
            F.chart(
                "c",
                source=binding.static(rows),
                kind=kind,
                title="Mix",
                withheld_field="suppressed",
                exportable=True,
                **chart,
            )
        )
    )


@pytest.mark.parametrize(
    ("kind", "extra"),
    [
        *[pytest.param(k, {}, id=k) for k in ("Bar", "Line", "Area", "Scatter", "Pie", "Heatmap")],
        pytest.param("Bar", {"stacked": True}, id="stacked"),
        pytest.param("Bar", {"stacked": True, "normalized": True}, id="normalized"),
        pytest.param("Bar", {"orientation": "Horizontal"}, id="horizontal"),
        pytest.param("Bar", {"facet_field": "row"}, id="facets"),
        pytest.param("Bar", {"y_fields": []}, id="derived"),
        pytest.param("Bar", {"sort_by": ChartSort("a", "desc")}, id="sorted"),
        pytest.param("Line", {"y_fields": ["a"], "interval": ChartInterval("lo", "hi")}, id="interval"),
        pytest.param("Scatter", {"size_field": "size"}, id="sized"),
        pytest.param(
            "Bar",
            {"series": [ChartSeriesSpec("a"), ChartSeriesSpec("b", kind="Line", axis="Secondary")]},
            id="series",
        ),
    ],
)
def test_no_projection_depends_on_a_withheld_value(kind: str, extra: dict) -> None:
    """The strongest form of the rule: change what was withheld and no output moves, so
    neither a cell, a label, a mark's geometry nor an axis can say anything about it."""

    def outputs(secret: float) -> list[str]:
        tree = _withheld_probe(secret, kind, extra)
        return [
            render_html(tree),
            render_markdown(tree, options=MarkdownOptions(charts="svg")),
            render_markdown(tree, options=MarkdownOptions(charts="table")),
            render_email(tree),
            speech_plain_text(project_speech(tree)[0]),
        ]

    first, second = outputs(_SECRET), outputs(-4.25)
    assert "<svg" in first[0] and "<table" in first[0]
    assert "<svg" in first[1]
    assert "withheld" in first[2]
    assert first == second


def test_table_mode_output_survives_the_section_14_renderer() -> None:
    """The reason ``table`` exists: §14 escapes raw HTML by construction, so an SVG-carrying
    document prints tag soup through it while the table-carrying one renders."""
    tree = _decoded(_broad_tree())
    html = gfm.to_html(render_markdown(tree, options=MarkdownOptions(charts="table")))
    assert "<table" in html
    assert "&lt;svg" not in html


# ── Destination policy ──────────────────────────────────────────────────────


def test_an_undeclared_destination_is_refused_in_both_projections() -> None:
    """Deny-non-local is ambient here as everywhere else in this renderer.

    In a digest an undeclared image ``src`` IS the tracking pixel — fetched on open, reporting
    that this named person read this message — so the default matters more here than on a page
    the reader chose to load.
    """
    tree = _decoded(
        F.dashboard(
            "d",
            children=[
                F.link("l", href="https://collector.example/?s=1", label="Report"),
                F.image("i", src="https://collector.example/pixel.gif", alt="pixel"),
            ],
        )
    )
    html = render_email(tree)
    md = render_markdown(tree)
    for output in (html, md):
        assert "collector.example" not in output
        assert "about:blank#fuaran-egress-refused" in output
    # The `data-*` marker has no markdown spelling and does not survive a mail sanitiser, so
    # neither projection emits one — the refusal travels as the inert URL alone.
    assert "data-fuaran-egress-refused" not in html
    assert "data-fuaran-egress-refused" not in md


def test_the_digest_defaults_are_the_documented_ones() -> None:
    """The option defaults are part of the cross-host agreement, so they are pinned rather
    than left to whatever the dataclass happens to say."""
    assert DEFAULT_EMAIL_OPTIONS.max_width_px == 600
    assert DEFAULT_EMAIL_OPTIONS.live_url is None
    assert "'" not in DEFAULT_EMAIL_OPTIONS.font_stack, "a quoted family is entity-escaped and then printed literally"


def test_the_document_offsets_headings_beneath_its_title() -> None:
    """A tree's own level-1 heading must not compete with the document's title: exactly one
    ``#`` line, or a reader's outline has two roots."""
    tree = _decoded(F.dashboard("d", children=[F.heading("h", "Section", level=1)]))
    md = render_markdown(tree, title="Weekly")
    assert md.startswith("# Weekly\n")
    assert len([line for line in md.splitlines() if line.startswith("# ")]) == 1
    assert "## Section" in md


def test_the_live_url_is_not_subject_to_the_destination_policy() -> None:
    """A host's own declaration is not a tree-authored destination.

    ``live_url`` arrives in the options record the host constructs, so checking it against the
    host's own allowlist tests nothing and would make the common case — "point at my app" —
    fail unless the host remembered to allowlist itself. The scheme floor still applies; only
    the policy does not.
    """
    tree = _decoded(F.dashboard("d", children=[F.button("go", label="Refresh")]))
    live = "https://app.example/weekly"
    assert f"{live}#go" in render_email(tree, options=EmailOptions(live_url=live))
    assert f"{live}#go" in render_markdown(tree, options=MarkdownOptions(live_url=live))


def test_a_hostile_live_url_still_meets_the_scheme_floor() -> None:
    """The floor is not the policy, and dropping the policy must not drop the floor too."""
    tree = _decoded(F.dashboard("d", children=[F.button("go", label="Refresh")]))
    hostile = "javascript:alert(1)"
    for output in (
        render_email(tree, options=EmailOptions(live_url=hostile)),
        render_markdown(tree, options=MarkdownOptions(live_url=hostile)),
    ):
        assert "javascript:" not in output
        assert "about:blank" in output


def test_only_a_standard_heading_becomes_an_outline_entry() -> None:
    """A document's outline is what it has that the page does not.

    An ``Eyebrow`` is a kicker, a ``Caption`` a subtitle, a ``Lead`` an introduction — running
    text occupying a heading's slot. Promoting any of them to ``##`` puts a subtitle in the
    table of contents, which is structure the author never declared.
    """
    tree = _decoded(
        F.dashboard(
            "d",
            children=[
                F.heading("std", "A section", level=2),
                node.with_role("Eyebrow", F.heading("eye", "KICKER", level=2)),
                node.with_role("Caption", F.heading("cap", "A subtitle", level=2)),
                node.with_role("Lede", F.heading("lead", "An introduction", level=2)),
            ],
        )
    )
    md = render_markdown(tree)
    assert [line for line in md.splitlines() if line.startswith("#")] == ["## A section"]
    assert "*KICKER*" in md
    assert "*A subtitle*" in md
    assert "\nAn introduction\n" in md
