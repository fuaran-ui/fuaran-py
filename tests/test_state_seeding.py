"""``Binding.State`` slot seeding — ``WIRE_FORMAT.md`` §24.4, and its §24.6
conformance leg.

§24.6 is a RENDER-parity obligation, not a codec one: the bytes round-trip
identically with or without the rule, so every codec family in this suite passes
on a host that has not adopted it. That is exactly why this module asserts a
DERIVED VALUE rather than bytes — it is the only leg that can tell an adopting
host from a non-adopting one.

Measured on this host before the pass landed: `nodes/shared-source-seeded-pair`
did not decode at all (the badge's ``"defaultValue": []`` source reached the
columnar codec as a bare array), and once it did, the badge rendered EMPTY
because nothing filled the slot the grid beside it carries the rows for. After:
``2``, the value the two reference tiers pin for this fixture.

Every rule below carries its deliberately mis-seeded case alongside the correct
one: a rule asserted only in its passing direction cannot tell a working
implementation from an absent one.
"""

from __future__ import annotations

import json
from typing import cast

import pytest

from _corpus import CORPUS_ROOT, corpus_required
from fuaran_ui import decode_node
from fuaran_ui.canonical import encode_value
from fuaran_ui.model import Arr, Node, Obj, Value
from fuaran_ui.renderer import collect_state_seeds, render_html, with_state_seeds
from fuaran_ui.renderer.bindings import (
    BindingSources,
    resolve_scalar_bool,
    resolve_scalar_number,
    resolve_scalar_text,
)

SEEDED_PAIR = "shared-source-seeded-pair"
_BADGE_OPEN = 'class="fuaran-badge fuaran-badge-info">'


def badge_text(html: str) -> str:
    """The Info badge's rendered text. Narrow on purpose: it matches the emitted
    element and nothing else, so a renderer that stopped emitting the badge
    fails rather than matching some other span."""
    i = html.find(_BADGE_OPEN)
    assert i >= 0, f"no Info badge in the rendered fragment: {html}"
    return html[i + len(_BADGE_OPEN) :].split("<", 1)[0]


def decode(doc: str) -> Node:
    result = decode_node(doc)
    assert result.ok, f"decode failed: {result.error}"
    return result.value


def metric(node_id: str, key: str, declaration: str) -> str:
    return (
        f'{{"id":"{node_id}","kind":{{"$type":"Metric","label":"L",'
        f'"value":{{"$type":"State",{declaration}"key":"{key}"}}}}}}'
    )


def box(*children: str) -> str:
    return (
        '{"id":"root","kind":{"$type":"Box","children":['
        + ",".join(children)
        + '],"layout":{"$type":"Auto"},"role":"Dashboard"}}'
    )


def seed_of(doc: str, key: str) -> tuple[object, bool]:
    seeds = collect_state_seeds(decode(doc))
    return seeds.get(key), key in seeds


@pytest.fixture
def seeded_pair() -> Node:
    path = CORPUS_ROOT / "nodes" / f"{SEEDED_PAIR}.json"
    return decode(path.read_text(encoding="utf-8"))


# ── §24.6 — the render-parity assertion ──────────────────────────────────────


@corpus_required
def test_seeded_pair_renders_the_declared_count(seeded_pair: Node) -> None:
    """One declared table under ``$state.members``, read by a grid's ``source``
    and by a badge's ``Transform``, resolves the badge's derivation over the
    grid's two rows.

    The VALUE is the assertion, not the markup: ``2`` is what the reference
    tiers render for this fixture, so a host that agrees on the bytes and
    disagrees here is exactly the divergence §24.4 was written to close.
    """
    assert badge_text(render_html(seeded_pair)) == "2"


@corpus_required
def test_the_parity_assertion_is_sensitive_to_the_derived_value(seeded_pair: Node) -> None:
    """The go-red half of the assertion above.

    An assertion nobody has watched fail is a claim about the author's
    confidence, not about the renderer — so the same badge is measured under a
    HOST value that makes the derivation say something else, and it must move.
    Both perturbations are legitimate documents; neither changes a byte of the
    tree.
    """
    one_row = Arr([Obj(None, {"team": "Solo"})])
    assert badge_text(render_html(seeded_pair, {"members": one_row})) == "1"
    assert badge_text(render_html(seeded_pair, {"members": Arr([])})) != "2"


@corpus_required
def test_a_host_store_in_either_representation_reaches_the_evaluator(seeded_pair: Node) -> None:
    """The store legitimately holds values in EITHER representation, and the
    seeded pair is what made that a primary path rather than a corner.

    A host that hands the renderer parsed JSON puts ``list``/``dict`` in the
    store; the tree's own values — a ``defaultValue`` returned by
    ``resolve_binding``, and now a SEED — are structural ``Arr``/``Obj``. Before
    seeding, only a host could put a structural value there; now the seeding
    pass does it on every render, so the two must agree. Measured, not reasoned:
    the first run of the assertion above raised ``TypeError: Object of type Arr
    is not JSON serializable`` out of the compute evaluator.
    """
    structural = Arr([Obj(None, {"team": "A"}), Obj(None, {"team": "B"}), Obj(None, {"team": "C"})])
    parsed = json.loads('[{"team":"A"},{"team":"B"},{"team":"C"}]')
    assert badge_text(render_html(seeded_pair, {"members": structural})) == "3"
    assert badge_text(render_html(seeded_pair, {"members": parsed})) == "3"


# ── §24.4 — the five rules ───────────────────────────────────────────────────


def test_rule1_a_present_default_declares_and_an_absent_one_does_not() -> None:
    """Rule 1 — WHO DECLARES: any ``Binding.State`` with a PRESENT
    ``defaultValue``, in any slot."""
    value, present = seed_of(metric("m", "users", '"defaultValue":7,'), "users")
    assert present and value == 7

    _, present = seed_of(metric("m", "users", ""), "users")
    assert not present, "a State carrying NO defaultValue seeded its slot"


def test_rule2_the_host_value_wins_over_the_seed() -> None:
    """Rule 2 — PRECEDENCE: host value > written value > seed. This host holds
    no written values, so the pair that matters is host vs seed."""
    tree = decode(metric("m", "users", '"defaultValue":7,'))

    merged = with_state_seeds(tree, {"users": 99})
    assert merged.values == {"users": 99}, "the seed overrode the host's own value"

    assert with_state_seeds(tree, None).values == {"users": 7}, "the seed did not reach a caller that named nothing"

    # Phase 1663 — the two HOST members ride through the seeding pass untouched.
    # Seeding lays tree-declared values under the caller's; it has no business
    # with the caller's clock or locale, and a merge written as a dict splat over
    # the old flat type would have dropped both silently.
    with_clock = BindingSources(now="2026-08-02T06:59:24Z", locale="en-GB")
    seeded = with_state_seeds(tree, with_clock)
    assert (seeded.now, seeded.locale) == (with_clock.now, with_clock.locale), "seeding dropped a host member"

    # The caller's own mapping is never mutated: a host may reuse one across
    # renders, and a pass that wrote into it would leak the first tree's
    # declarations into the second tree's render.
    callers: dict[str, object] = {}
    with_state_seeds(tree, callers)
    assert callers == {}, "the caller's sources mapping was mutated"


def test_rule3_document_order_carries_no_meaning() -> None:
    """Rule 3 — ORDER-INDEPENDENCE: seeding runs over the WHOLE tree before any
    binding resolves, so a reader that appears before the declaration is not a
    special case."""
    declaring = metric("declares", "users", '"defaultValue":7,')
    reading = metric("reads", "users", "")

    assert seed_of(box(declaring, reading), "users") == seed_of(box(reading, declaring), "users")
    assert seed_of(box(reading, declaring), "users") == (7, True)


def test_rule4_the_first_declaration_wins() -> None:
    """Rule 4 — TWO DECLARATIONS OF ONE KEY. A disagreement is ``FUARAN106``'s
    to name; a renderer must still be deterministic and takes the FIRST in tree
    order."""
    first = metric("first", "k", '"defaultValue":1,')
    second = metric("second", "k", '"defaultValue":2,')

    assert seed_of(box(first, second), "k") == (1, True)
    assert seed_of(box(second, first), "k") == (2, True), "reversing the pair did not reverse the winner"


def test_rule4_the_first_slot_argument_is_the_first_by_its_names_units() -> None:
    """Phase 3285: tree order is the wire's, whose keys stand by UTF-16 unit."""
    args = {
        name: {"$type": "SlotArg", "tree": json.loads(metric(node_id, "k", f'"defaultValue":{seed},'))}
        for name, node_id, seed in [("\uff21", "second", 2), ("\U0001f600", "first", 1)]
    }
    ref = decode_node(json.dumps({"id": "r", "kind": {"$type": "FragmentRef", "name": "f", "args": args}}))
    assert ref.ok
    assert collect_state_seeds(ref.value) == {"k": 1}


def test_rule4_an_empty_declaration_declares_nothing() -> None:
    """Rule 4, second half. The empty declaration must not WIN the race, or a
    badge spelling ``"defaultValue": []`` before the grid that carries the rows
    would seed the slot EMPTY and make rule 3 false — and it must not CONFLICT,
    or that same pair would raise ``FUARAN106`` on the very document the seeding
    rule exists to make work."""
    empty = metric("empty", "rows", '"defaultValue":[],')
    carrying = (
        '{"id":"g","kind":{"$type":"DataGrid","columns":[{"field":"team",'
        '"kind":{"$type":"Text"},"label":"Team"}],"rowKeyField":"team",'
        '"source":{"$type":"State","defaultValue":[{"team":"Ops"}],"key":"rows"}}}'
    )

    value, present = seed_of(box(empty, carrying), "rows")
    assert present, "an empty declaration ahead of a carrying one left the slot unseeded"
    assert value == Arr([Obj(None, {"team": "Ops"})])

    _, present = seed_of(box(empty), "rows")
    assert not present, "an empty declaration seeded its slot on its own"


def test_rule5_a_host_reserved_key_is_never_seeded() -> None:
    """Rule 5 — a seed is a tree-originated write, and §12's reserved ``host.``
    namespace refuses those on every path; the wire must not gain a way around a
    deliberate floor."""
    _, present = seed_of(metric("m", "host.users", '"defaultValue":7,'), "host.users")
    assert not present, "a host-reserved key was seeded from the tree"

    # The identical declaration on an ordinary key DOES seed, so the assertion
    # above is measuring the prefix rather than a broken walk.
    _, present = seed_of(metric("m", "users", '"defaultValue":7,'), "users")
    assert present, "the control declaration did not seed — rule 5's evidence is vacuous"


# ── Phase 2945: an unreadable scalar default seeds nothing (§5 rule 2, §24.9) ──
#
# One row per typed scalar ``Binding`` position the premise probe measured: a
# document whose one ``State`` default is the placeholder ``"@D@"``, the defaults
# the slot reads (each seeds ``k`` with itself), and the defaults it cannot read
# (each seeds nothing). The answers are the reference host's, measured on all five
# codec hosts. A TEST table: the seeding walk never consults a slot list, it is
# typed by the generated field rows.
_SCALAR_POSITIONS: tuple[tuple[str, str, tuple[str, ...], tuple[str, ...]], ...] = (
    (
        "Checkbox.chip-state",
        '{"id":"t","kind":{"$type":"Filters","items":[{"kind":{"$type":"Checkbox","value":{"$type":"State","defaultValue":"@D@","key":"k"}},"label":"L","name":"n"}]}}',
        ("true",),
        (
            "[1,2]",
            '{"b":1,"a":"x"}',
            "1",
            '"yes"',
        ),
    ),
    (
        "Checkbox",
        '{"id":"t","kind":{"$type":"Form","fields":[{"id":"f","kind":{"$type":"Checkbox","value":{"$type":"State","defaultValue":"@D@","key":"k"}},"label":"F"}],"onSubmit":{"$type":"Chain","ops":[]},"submitLabel":"Go"}}',
        ("true",),
        (
            "[1,2]",
            '{"b":1,"a":"x"}',
            "1",
            '"yes"',
        ),
    ),
    (
        "Color.chip-state",
        '{"id":"t","kind":{"$type":"Filters","items":[{"kind":{"$type":"Color","value":{"$type":"State","defaultValue":"@D@","key":"k"}},"label":"L","name":"n"}]}}',
        ('"#a0b0c0"',),
        (
            "[1,2]",
            '{"b":1,"a":"x"}',
            "5",
            "true",
        ),
    ),
    (
        "Color",
        '{"id":"t","kind":{"$type":"Form","fields":[{"id":"f","kind":{"$type":"Color","value":{"$type":"State","defaultValue":"@D@","key":"k"}},"label":"F"}],"onSubmit":{"$type":"Chain","ops":[]},"submitLabel":"Go"}}',
        (
            '"#a0b0c0"',
            '"red"',
        ),
        (
            "[1,2]",
            '{"b":1,"a":"x"}',
            "5",
            "true",
        ),
    ),
    (
        "DateTime.chip-state",
        '{"id":"t","kind":{"$type":"Filters","items":[{"kind":{"$type":"DateTime","value":{"$type":"State","defaultValue":"@D@","key":"k"},"variant":"Date"},"label":"L","name":"n"}]}}',
        ('"#a0b0c0"',),
        (
            "[1,2]",
            '{"b":1,"a":"x"}',
            "5",
            "true",
        ),
    ),
    (
        "DateTime",
        '{"id":"t","kind":{"$type":"Form","fields":[{"id":"f","kind":{"$type":"DateTime","value":{"$type":"State","defaultValue":"@D@","key":"k"},"variant":"Date"},"label":"F"}],"onSubmit":{"$type":"Chain","ops":[]},"submitLabel":"Go"}}',
        (
            '"#a0b0c0"',
            '"zzz"',
        ),
        (
            "[1,2]",
            '{"b":1,"a":"x"}',
            "5",
            "true",
        ),
    ),
    (
        "Switch.on",
        '{"id":"w","kind":{"$type":"Switch","cases":[{"child":{"id":"a","kind":{"$type":"Markdown","text":"A"}},"match":"a"}],"default":{"id":"b","kind":{"$type":"Markdown","text":"B"}},"on":{"$type":"State","defaultValue":"@D@","key":"k"}}}',
        ('"a"',),
        (
            "[1,2]",
            '{"b":1,"a":"x"}',
            "5",
            "true",
        ),
    ),
    (
        "Text.chip-state",
        '{"id":"t","kind":{"$type":"Filters","items":[{"kind":{"$type":"Text","value":{"$type":"State","defaultValue":"@D@","key":"k"}},"label":"L","name":"n"}]}}',
        ('"#a0b0c0"',),
        (
            "[1,2]",
            '{"b":1,"a":"x"}',
            "5",
            "true",
        ),
    ),
    (
        "Text",
        '{"id":"t","kind":{"$type":"Form","fields":[{"id":"f","kind":{"$type":"Text","value":{"$type":"State","defaultValue":"@D@","key":"k"}},"label":"F"}],"onSubmit":{"$type":"Chain","ops":[]},"submitLabel":"Go"}}',
        ('"#a0b0c0"',),
        (
            "[1,2]",
            '{"b":1,"a":"x"}',
            "5",
            "true",
        ),
    ),
    (
        "TextArea.chip-state",
        '{"id":"t","kind":{"$type":"Filters","items":[{"kind":{"$type":"TextArea","rows":3,"value":{"$type":"State","defaultValue":"@D@","key":"k"}},"label":"L","name":"n"}]}}',
        ('"#a0b0c0"',),
        (
            "[1,2]",
            '{"b":1,"a":"x"}',
            "5",
            "true",
        ),
    ),
    (
        "TextArea",
        '{"id":"t","kind":{"$type":"Form","fields":[{"id":"f","kind":{"$type":"TextArea","rows":3,"value":{"$type":"State","defaultValue":"@D@","key":"k"}},"label":"F"}],"onSubmit":{"$type":"Chain","ops":[]},"submitLabel":"Go"}}',
        ('"#a0b0c0"',),
        (
            "[1,2]",
            '{"b":1,"a":"x"}',
            "5",
            "true",
        ),
    ),
    (
        "Toggle.chip-state",
        '{"id":"t","kind":{"$type":"Filters","items":[{"kind":{"$type":"Toggle","value":{"$type":"State","defaultValue":"@D@","key":"k"}},"label":"L","name":"n"}]}}',
        ("true",),
        (
            "[1,2]",
            '{"b":1,"a":"x"}',
            "1",
            '"yes"',
        ),
    ),
    (
        "Toggle",
        '{"id":"t","kind":{"$type":"Form","fields":[{"id":"f","kind":{"$type":"Toggle","value":{"$type":"State","defaultValue":"@D@","key":"k"}},"label":"F"}],"onSubmit":{"$type":"Chain","ops":[]},"submitLabel":"Go"}}',
        ("true",),
        (
            "[1,2]",
            '{"b":1,"a":"x"}',
            "1",
            '"yes"',
        ),
    ),
    (
        "Button.disabled",
        '{"id":"s","kind":{"$type":"Button","disabled":{"$type":"State","defaultValue":"@D@","key":"k"},"label":"B","onClick":{"$type":"Chain","ops":[]}}}',
        ("true",),
        (
            '{"b":1,"a":"x"}',
            "1",
            '"yes"',
        ),
    ),
    (
        "Disclosure.open",
        '{"id":"s","kind":{"$type":"Disclosure","children":[{"id":"m","kind":{"$type":"Markdown","text":"A"}}],"defaultOpen":false,"heading":"H","open":{"$type":"State","defaultValue":"@D@","key":"k"}}}',
        ("true",),
        (
            '{"b":1,"a":"x"}',
            "1",
            '"yes"',
        ),
    ),
    (
        "Image.src",
        '{"id":"s","kind":{"$type":"Image","alt":"A","src":{"$type":"State","defaultValue":"@D@","key":"k"}}}',
        ('"a"',),
        (
            '{"b":1,"a":"x"}',
            "5",
            "true",
        ),
    ),
    (
        "Link.href",
        '{"id":"s","kind":{"$type":"Link","href":{"$type":"State","defaultValue":"@D@","key":"k"},"label":"L"}}',
        ('"a"',),
        (
            '{"b":1,"a":"x"}',
            "5",
            "true",
        ),
    ),
    (
        "Metric.value",
        '{"id":"s","kind":{"$type":"Metric","label":"L","value":{"$type":"State","defaultValue":"@D@","key":"k"}}}',
        ("2",),
        (
            '{"b":1,"a":"x"}',
            "true",
            '"x"',
        ),
    ),
    (
        "Modal.open",
        '{"id":"s","kind":{"$type":"Modal","children":[{"id":"m","kind":{"$type":"Markdown","text":"A"}}],"open":{"$type":"State","defaultValue":"@D@","key":"k"}}}',
        ("true",),
        (
            '{"b":1,"a":"x"}',
            "1",
            '"yes"',
        ),
    ),
    (
        "Progress.fraction",
        '{"id":"s","kind":{"$type":"Progress","fraction":{"$type":"State","defaultValue":"@D@","key":"k"}}}',
        ("2",),
        (
            '{"b":1,"a":"x"}',
            "true",
            '"x"',
        ),
    ),
    (
        "RangedNumber",
        '{"id":"t","kind":{"$type":"Form","fields":[{"id":"f","kind":{"$type":"RangedNumber","max":12,"min":1,"step":1,"value":{"$type":"State","defaultValue":"@D@","key":"k"}},"label":"F"}],"onSubmit":{"$type":"Chain","ops":[]},"submitLabel":"Go"}}',
        ("2",),
        (
            '{"b":1,"a":"x"}',
            "true",
            '"x"',
        ),
    ),
    (
        "Rating",
        '{"id":"t","kind":{"$type":"Form","fields":[{"id":"f","kind":{"$type":"Rating","max":5,"value":{"$type":"State","defaultValue":"@D@","key":"k"}},"label":"F"}],"onSubmit":{"$type":"Chain","ops":[]},"submitLabel":"Go"}}',
        ("2",),
        (
            '{"b":1,"a":"x"}',
            "true",
            '"x"',
        ),
    ),
    (
        "SegmentedChoice",
        '{"id":"t","kind":{"$type":"Form","fields":[{"id":"f","kind":{"$type":"SegmentedChoice","options":{"$type":"Static","value":[{"label":"A","value":"a"}]},"value":{"$type":"State","defaultValue":"@D@","key":"k"}},"label":"F"}],"onSubmit":{"$type":"Chain","ops":[]},"submitLabel":"Go"}}',
        ('"a"',),
        (
            '{"b":1,"a":"x"}',
            "5",
            "true",
        ),
    ),
    (
        "Select.value",
        '{"id":"s","kind":{"$type":"Select","label":"L","source":{"$type":"Static","value":[{"label":"A","value":"a"}]},"value":{"$type":"State","defaultValue":"@D@","key":"k"}}}',
        ('"a"',),
        (
            '{"b":1,"a":"x"}',
            "5",
            "true",
        ),
    ),
    (
        "Stepper.activeStep",
        '{"id":"s","kind":{"$type":"Stepper","activeStep":{"$type":"State","defaultValue":"@D@","key":"k"},"children":[{"id":"m","kind":{"$type":"Markdown","text":"A"}}]}}',
        ("1",),
        (
            '{"b":1,"a":"x"}',
            "true",
            '"x"',
        ),
    ),
    (
        "Tabs.activeIndex",
        '{"id":"s","kind":{"$type":"Tabs","activeIndex":{"$type":"State","defaultValue":"@D@","key":"k"},"children":[{"id":"m","kind":{"$type":"Markdown","text":"A"}}]}}',
        (
            "1",
            "2147483647",
            "-1",
        ),
        (
            '{"b":1,"a":"x"}',
            "true",
            '"x"',
            "2.5",
            "2147483648",
            "3000000000",
            "1e+20",
            "-3000000000",
        ),
    ),
    (
        "Tabs.activeTag",
        '{"id":"s","kind":{"$type":"Tabs","activeTag":{"$type":"State","defaultValue":"@D@","key":"k"},"children":[{"id":"m","kind":{"$type":"Markdown","text":"A"}}]}}',
        ('"a"',),
        (
            '{"b":1,"a":"x"}',
            "5",
            "true",
        ),
    ),
    (
        "Toast.open",
        '{"id":"s","kind":{"$type":"Toast","message":"M","open":{"$type":"State","defaultValue":"@D@","key":"k"}}}',
        ("true",),
        (
            '{"b":1,"a":"x"}',
            "1",
            '"yes"',
        ),
    ),
    (
        "Metric.Format",
        '{"id":"s","kind":{"$type":"Metric","label":"L","value":{"$type":"Format","format":{"$type":"Number","decimals":0},"locale":{"$type":"Ambient"},"source":{"$type":"State","defaultValue":"@D@","key":"k"}}}}',
        (
            "5",
            "2",
        ),
        (
            "[1]",
            '"a"',
            "[1,2]",
            '{"b":1,"a":"x"}',
            "true",
            '"x"',
        ),
    ),
    (
        "Number",
        '{"id":"t","kind":{"$type":"Form","fields":[{"id":"f","kind":{"$type":"Number","value":{"$type":"State","defaultValue":"@D@","key":"k"}},"label":"F"}],"onSubmit":{"$type":"Chain","ops":[]},"submitLabel":"Go"}}',
        (
            "-2.5",
            "2",
        ),
        (
            '"2"',
            "true",
            '"x"',
        ),
    ),
    (
        "Select.disabled",
        '{"id":"s","kind":{"$type":"Select","disabled":{"$type":"State","defaultValue":"@D@","key":"k"},"label":"L","source":{"$type":"Static","value":[{"label":"A","value":"a"}]},"value":{"$type":"Static","value":"a"}}}',
        ("true",),
        (
            '{"a":1}',
            '"yes"',
        ),
    ),
    (
        "SwitchCase.when",
        '{"id":"w","kind":{"$type":"Switch","cases":[{"child":{"id":"m","kind":{"$type":"Markdown","text":"A"}},"when":{"$type":"State","defaultValue":"@D@","key":"k"}}],"default":{"id":"m","kind":{"$type":"Markdown","text":"A"}},"stateKey":"s"}}',
        ("true",),
        (
            '{"a":1}',
            '"yes"',
        ),
    ),
    (
        "Text.BoundWrap",
        '{"id":"t","kind":{"$type":"Form","fields":[{"id":"f","kind":{"$type":"Text","value":{"$type":"Bound","binding":{"$type":"State","defaultValue":"@D@","key":"k"}}},"label":"F"}],"onSubmit":{"$type":"Chain","ops":[]},"submitLabel":"Go"}}',
        ('"a"',),
        (
            "[1]",
            "5",
        ),
    ),
    (
        "Text.Local",
        '{"id":"t","kind":{"$type":"Form","fields":[{"id":"f","kind":{"$type":"Text","value":{"$type":"Local","flushOn":{"$type":"OnBlur"},"format":"<closure>","initialFrom":{"$type":"State","defaultValue":"@D@","key":"k"},"parse":"<closure>"}},"label":"F"}],"onSubmit":{"$type":"Chain","ops":[]},"submitLabel":"Go"}}',
        ('"a"',),
        (
            "[1]",
            "5",
        ),
    ),
    (
        "Text.alias-initialValue",
        '{"id":"t","kind":{"$type":"Form","fields":[{"id":"f","kind":{"$type":"Text","value":{"$type":"State","initialValue":"@D@","key":"k"}},"label":"F"}],"onSubmit":{"$type":"Chain","ops":[]},"submitLabel":"Go"}}',
        ('"a"',),
        (
            "[1]",
            "5",
        ),
    ),
    (
        "TextSource.Bound",
        '{"id":"s","kind":{"$type":"Button","label":{"$type":"Bound","binding":{"$type":"State","defaultValue":"@D@","key":"k"}},"onClick":{"$type":"Chain","ops":[]}}}',
        ('"a"',),
        (
            "[1]",
            "5",
        ),
    ),
    (
        "a11y.hidden",
        '{"accessibility":{"hidden":{"$type":"State","defaultValue":"@D@","key":"k"}},"id":"s","kind":{"$type":"Markdown","text":"A"}}',
        ("true",),
        (
            '{"a":1}',
            '"yes"',
        ),
    ),
    (
        "a11y.label",
        '{"accessibility":{"label":{"$type":"State","defaultValue":"@D@","key":"k"}},"id":"s","kind":{"$type":"Markdown","text":"A"}}',
        ('"a"',),
        (
            "[1]",
            "5",
        ),
    ),
    (
        "DataGrid.rowTotal",
        '{"id":"s","kind":{"$type":"DataGrid","columns":[],"rowTotal":{"$type":"State","defaultValue":"@D@","key":"k"},"source":{"$type":"Static","value":[]}}}',
        ("1",),
        (
            "[1,2]",
            '{"b":1,"a":"x"}',
            "2.5",
            '"x"',
        ),
    ),
    (
        "DrawStyle.fill",
        '{"id":"s","kind":{"$type":"Drawing","shapes":[{"$type":"Rectangle","height":4,"style":{"fill":{"$type":"State","defaultValue":"@D@","key":"k"}},"width":8,"x":1,"y":1}],"style":{},"viewBox":{"height":100,"minX":0,"minY":0,"width":100}}}',
        ('"a"',),
        (
            "[1,2]",
            '{"b":1,"a":"x"}',
            "5",
            "true",
        ),
    ),
    (
        "DrawStyle.opacity",
        '{"id":"s","kind":{"$type":"Drawing","shapes":[],"style":{"opacity":{"$type":"State","defaultValue":"@D@","key":"k"}},"viewBox":{"height":100,"minX":0,"minY":0,"width":100}}}',
        ("2",),
        (
            "[1,2]",
            '{"b":1,"a":"x"}',
            "true",
            '"x"',
        ),
    ),
    (
        "Embed.src",
        '{"id":"s","kind":{"$type":"Embed","src":{"$type":"State","defaultValue":"@D@","key":"k"},"title":"T"}}',
        ('"a"',),
        (
            "[1,2]",
            '{"b":1,"a":"x"}',
            "5",
            "true",
        ),
    ),
    (
        "FileUpload.disabled",
        '{"id":"s","kind":{"$type":"FileUpload","accept":[".csv"],"disabled":{"$type":"State","defaultValue":"@D@","key":"k"},"label":"U"}}',
        ("true",),
        (
            "[1,2]",
            '{"b":1,"a":"x"}',
            "1",
            '"yes"',
        ),
    ),
    (
        "Form.disabled",
        '{"id":"t","kind":{"$type":"Form","disabled":{"$type":"State","defaultValue":"@D@","key":"k"},"fields":[{"id":"f","kind":{"$type":"Text"},"label":"F"}],"onSubmit":{"$type":"Chain","ops":[]},"submitLabel":"Go"}}',
        ("true",),
        (
            "[1,2]",
            '{"b":1,"a":"x"}',
            "1",
            '"yes"',
        ),
    ),
    (
        "LabelValueRow.value",
        '{"id":"s","kind":{"$type":"LabelValueRow","label":"L","value":{"$type":"State","defaultValue":"@D@","key":"k"}}}',
        ("2",),
        (
            "[1,2]",
            '{"b":1,"a":"x"}',
            "true",
            '"x"',
        ),
    ),
    (
        "Media.src",
        '{"id":"s","kind":{"$type":"Media","kind":{"$type":"Video"},"label":"L","src":{"$type":"State","defaultValue":"@D@","key":"k"}}}',
        ('"a"',),
        (
            "[1,2]",
            '{"b":1,"a":"x"}',
            "5",
            "true",
        ),
    ),
    (
        "Metric.trend",
        '{"id":"s","kind":{"$type":"Metric","label":"L","trend":{"$type":"State","defaultValue":"@D@","key":"k"},"value":{"$type":"Static","value":1}}}',
        ("2",),
        (
            "[1,2]",
            '{"b":1,"a":"x"}',
            "true",
            '"x"',
        ),
    ),
    (
        "MetricComparison.value",
        '{"id":"s","kind":{"$type":"Metric","comparisons":[{"label":"vs","value":{"$type":"State","defaultValue":"@D@","key":"k"}}],"label":"L","value":{"$type":"Static","value":1}}}',
        ("2",),
        (
            "[1,2]",
            '{"b":1,"a":"x"}',
            "true",
            '"x"',
        ),
    ),
    (
        "Node.visible",
        '{"id":"s","kind":{"$type":"Markdown","text":"A"},"visible":{"$type":"State","defaultValue":"@D@","key":"k"}}',
        ("true",),
        (
            "[1,2]",
            '{"b":1,"a":"x"}',
            "1",
            '"yes"',
        ),
    ),
    (
        "SrcSetEntry.src",
        '{"id":"s","kind":{"$type":"Image","alt":"A","src":{"$type":"Static","value":"/a.jpg"},"srcSet":[{"src":{"$type":"State","defaultValue":"@D@","key":"k"},"width":800}]}}',
        ('"a"',),
        (
            "[1,2]",
            '{"b":1,"a":"x"}',
            "5",
            "true",
        ),
    ),
    (
        "TrackEntry.src",
        '{"id":"s","kind":{"$type":"Media","kind":{"$type":"Video"},"label":"L","src":{"$type":"Static","value":"/v.mp4"},"tracks":[{"kind":"Captions","label":"E","src":{"$type":"State","defaultValue":"@D@","key":"k"},"srcLang":"en"}]}}',
        ('"a"',),
        (
            "[1,2]",
            '{"b":1,"a":"x"}',
            "5",
            "true",
        ),
    ),
    (
        "Video.poster",
        '{"id":"s","kind":{"$type":"Media","kind":{"$type":"Video","poster":{"$type":"State","defaultValue":"@D@","key":"k"}},"label":"L","src":{"$type":"Static","value":"/v.mp4"}}}',
        ('"a"',),
        (
            "[1,2]",
            '{"b":1,"a":"x"}',
            "5",
            "true",
        ),
    ),
    (
        "Choice",
        '{"id":"t","kind":{"$type":"Form","fields":[{"id":"f","kind":{"$type":"Choice","options":["a","b"],"value":{"$type":"State","defaultValue":"@D@","key":"k"}},"label":"F"}],"onSubmit":{"$type":"Chain","ops":[]},"submitLabel":"Go"}}',
        ('"#a0b0c0"',),
        (
            "5",
            "true",
        ),
    ),
    (
        "Combobox",
        '{"id":"t","kind":{"$type":"Form","fields":[{"id":"f","kind":{"$type":"Combobox","options":["a","b"],"value":{"$type":"State","defaultValue":"@D@","key":"k"}},"label":"F"}],"onSubmit":{"$type":"Chain","ops":[]},"submitLabel":"Go"}}',
        ('"#a0b0c0"',),
        (
            "5",
            "true",
        ),
    ),
)


def _at(template: str, default: str) -> Node:
    return decode(template.replace('"@D@"', default, 1))


@pytest.mark.parametrize(
    ("position", "template", "seeds", "nothing"), _SCALAR_POSITIONS, ids=[p[0] for p in _SCALAR_POSITIONS]
)
def test_an_unreadable_default_seeds_nothing(
    position: str, template: str, seeds: tuple[str, ...], nothing: tuple[str, ...]
) -> None:
    for default in nothing:
        assert collect_state_seeds(_at(template, default)) == {}, f"{position}: {default} seeded"


@pytest.mark.parametrize(
    ("position", "template", "seeds", "nothing"), _SCALAR_POSITIONS, ids=[p[0] for p in _SCALAR_POSITIONS]
)
def test_a_readable_default_seeds_itself(
    position: str, template: str, seeds: tuple[str, ...], nothing: tuple[str, ...]
) -> None:
    for default in seeds:
        got = collect_state_seeds(_at(template, default))
        assert list(got) == ["k"], f"{position}: {default} seeded {got}"
        assert encode_value(cast(Value, got["k"])) == default


def test_an_unreadable_declaration_does_not_win_its_key() -> None:
    """An unreadable default is no declaration, so a readable one after it is the first (§24.4 rule 4)."""
    doc = (
        '{"id":"t","kind":{"$type":"Form","fields":['
        '{"id":"a","kind":{"$type":"Checkbox","value":{"$type":"State","defaultValue":"yes","key":"k"}},"label":"A"},'
        '{"id":"b","kind":{"$type":"Text","value":{"$type":"State","defaultValue":"hello","key":"k"}},"label":"B"}],'
        '"onSubmit":{"$type":"Chain","ops":[]},"submitLabel":"Go"}}'
    )
    assert collect_state_seeds(decode(doc)) == {"k": "hello"}


def test_an_unreadable_default_resolves_to_nothing_for_its_reader() -> None:
    """The control's own reader (ruled 2026-12-03, point 4); a written value still wins."""

    def state(default: object) -> Obj:
        return Obj("State", {"key": "k", "defaultValue": cast(Value, default)})

    assert resolve_scalar_text(state(5)) is None
    assert resolve_scalar_text(state(Obj(None, {"a": 1}))) is None
    assert resolve_scalar_text(state("a")) == "a"
    assert resolve_scalar_number(state("2")) is None
    assert resolve_scalar_number(state(True)) is None
    assert resolve_scalar_number(state(2.5)) == 2.5
    assert resolve_scalar_bool(state("yes")) is None
    assert resolve_scalar_bool(state(True)) is True
    assert resolve_scalar_text(state(5), BindingSources(values={"k": "w"})) == "w"


def test_a_switch_does_not_select_on_its_unreadable_default() -> None:
    doc = (
        '{"id":"w","kind":{"$type":"Switch","cases":[{"child":{"id":"a","kind":{"$type":"Markdown","text":"FIVE"}},'
        '"match":"5"}],"default":{"id":"b","kind":{"$type":"Markdown","text":"OTHER"}},'
        '"on":{"$type":"State","defaultValue":5,"key":"k"}}}'
    )
    html = render_html(decode(doc))
    assert "FIVE" not in html and "OTHER" in html


# Phase 2960 — a State default written as a Static envelope seeds the value it wraps where the slot
# can read that value, and nothing otherwise, at every position, the options slot and Switch.on
# included; the envelope object is never a seed (WIRE_FORMAT §24.9, ruled 2026-12-03). At the options
# slot the wrapped list is read as the same list written bare is, so a bare-string row is the option.
_ENVELOPE_TEXT = (
    '{"id":"t","kind":{"$type":"Form","fields":[{"id":"f","kind":{"$type":"Text","value":'
    '{"$type":"State","defaultValue":@D@,"key":"k"}},"label":"F"}],'
    '"onSubmit":{"$type":"Chain","ops":[]},"submitLabel":"Go"}}'
)
_ENVELOPE_OPTIONS = (
    '{"id":"s","kind":{"$type":"Select","label":"L","source":{"$type":"State","defaultValue":@D@,"key":"k"},'
    '"value":{"$type":"State","key":"v"}}}'
)
_ENVELOPE_SWITCH = (
    '{"id":"w","kind":{"$type":"Switch","cases":[{"child":{"id":"a","kind":{"$type":"Markdown","text":"A"}},'
    '"match":"a"}],"default":{"id":"b","kind":{"$type":"Markdown","text":"B"}},'
    '"on":{"$type":"State","defaultValue":@D@,"key":"k"}}}'
)


@pytest.mark.parametrize(
    ("template", "wrapped", "seed"),
    [
        (_ENVELOPE_TEXT, '"x"', '"x"'),
        (_ENVELOPE_TEXT, "5", None),
        (_ENVELOPE_TEXT, '{"a":"x"}', None),
        (_ENVELOPE_TEXT, "[1,2]", None),
        (_ENVELOPE_OPTIONS, '[{"label":"A","value":"a"}]', '[{"label":"A","value":"a"}]'),
        (_ENVELOPE_OPTIONS, '["a","b"]', '[{"label":"a","value":"a"},{"label":"b","value":"b"}]'),
        (_ENVELOPE_OPTIONS, '"x"', None),
        (_ENVELOPE_OPTIONS, "5", None),
        (_ENVELOPE_OPTIONS, "true", None),
        (_ENVELOPE_OPTIONS, '{"a":"x"}', None),
        (_ENVELOPE_SWITCH, '"a"', '"a"'),
        (_ENVELOPE_SWITCH, '{"a":"x"}', None),
        (_ENVELOPE_SWITCH, '["a"]', None),
    ],
)
def test_a_static_envelope_default_seeds_the_value_it_wraps(template: str, wrapped: str, seed: str | None) -> None:
    doc = template.replace("@D@", '{"$type":"Static","value":' + wrapped + "}", 1)
    seeds = collect_state_seeds(decode(doc))
    if seed is None:
        assert seeds == {}
    else:
        assert {k: encode_value(cast(Value, v)) for k, v in seeds.items()} == {"k": seed}


# Phase 3290 — only a binding declares a slot. An object spelled as a State where the schema types the
# value as plain JSON, or in a member the schema does not declare, is data (WIRE_FORMAT §24.4). "@S@"
# marks where the declaration stands.
_DECLARATION = '{"$type":"State","key":"s","defaultValue":"SEEDED"}'
_LITERAL_POSITIONS = [
    ("Custom.props value", '{"id":"c","kind":{"$type":"Custom","componentId":"c","moduleId":"m","props":{"x":"@S@"}}}'),
    (
        "Custom.props nested",
        '{"id":"c","kind":{"$type":"Custom","componentId":"c","moduleId":"m","props":{"x":{"y":["@S@"]}}}}',
    ),
    (
        "Action.Call payload, undeclared",
        '{"id":"b","kind":{"$type":"Button","label":"Go","onClick":{"$type":"Call","endpoint":"e","payload":"@S@"}}}',
    ),
    (
        "Action.Notify payload",
        '{"id":"b","kind":{"$type":"Button","label":"Go","onClick":{"$type":"Notify","channel":"e","payload":"@S@"}}}',
    ),
    (
        "Action.SetState value",
        '{"id":"b","kind":{"$type":"Button","label":"Go","onClick":{"$type":"SetState","key":"t","value":"@S@"}}}',
    ),
    (
        "Action.SetState Chain nested value",
        '{"id":"b","kind":{"$type":"Button","label":"Go","onClick":{"$type":"Chain","ops":[{"$type":"SetState","key":"t","value":{"a":"@S@"}}]}}}',
    ),
    (
        "Action.AiTool args",
        '{"id":"b","kind":{"$type":"Button","label":"Go","onClick":{"$type":"AiTool","toolName":"t","args":{"q":"@S@"}}}}',
    ),
    (
        "Binding.I18n arg Static holding",
        '{"id":"d","kind":{"$type":"Badge","label":{"$type":"Bound","binding":{"$type":"I18n","key":"k","args":{"a":{"$type":"Static","value":{"x":"@S@"}}}}},"style":{"tone":"Info"}}}',
    ),
    (
        "Binding.I18n arg State default holding",
        '{"id":"d","kind":{"$type":"Badge","label":{"$type":"Bound","binding":{"$type":"I18n","key":"k","args":{"a":{"$type":"State","key":"q","defaultValue":{"x":"@S@"}}}}},"style":{"tone":"Info"}}}',
    ),
    (
        "TextSource.I18n arg literal object",
        '{"id":"d","kind":{"$type":"Badge","label":{"$type":"I18n","key":"k","args":{"a":{"x":"@S@"}}},"style":{"tone":"Info"}}}',
    ),
    ("Node undeclared member", '{"id":"d","kind":{"$type":"Badge","label":"D","style":{"tone":"Info"}},"zz":"@S@"}'),
    (
        "Transform undeclared member",
        '{"id":"g","kind":{"$type":"DataGrid","columns":[{"field":"team","kind":{"$type":"Text"},"label":"Team"}],"rowKeyField":"team","source":{"$type":"Transform","source":{"columns":{"n":{"validity":[true],"values":[1]}},"schema":[{"name":"n","type":"int"}]},"pipeline":[],"zz":"@S@"}}}',
    ),
    (
        "Options Static extra member",
        '{"id":"f","kind":{"$type":"Form","fields":[{"id":"x","label":"X","required":false,"kind":{"$type":"Choice","options":{"$type":"Static","value":[{"value":"a","label":"A","z":"@S@"}]}}}],"onSubmit":{"$type":"Print"},"submitLabel":"S"}}',
    ),
]
_BINDING_POSITIONS = [
    (
        "Options Static label",
        '{"id":"f","kind":{"$type":"Form","fields":[{"id":"x","label":"X","required":false,"kind":{"$type":"Choice","options":{"$type":"Static","value":[{"value":"a","label":{"$type":"Bound","binding":"@S@"}}]}}}],"onSubmit":{"$type":"Print"},"submitLabel":"S"}}',
    ),
    (
        "Map Static label",
        '{"id":"m","kind":{"$type":"Map","centreLatitude":1.0,"centreLongitude":1.0,"zoom":3,"source":{"$type":"Static","value":[{"label":{"$type":"Bound","binding":"@S@"},"latitude":1.0,"longitude":2.0}]}}}',
    ),
    (
        "Binding.I18n arg State",
        '{"id":"d","kind":{"$type":"Badge","label":{"$type":"Bound","binding":{"$type":"I18n","key":"k","args":{"a":"@S@"}}},"style":{"tone":"Info"}}}',
    ),
    (
        "TextSource.I18n arg State",
        '{"id":"d","kind":{"$type":"Badge","label":{"$type":"I18n","key":"k","args":{"a":"@S@"}},"style":{"tone":"Info"}}}',
    ),
    (
        "Binding.I18n arg Local.initialFrom",
        '{"id":"d","kind":{"$type":"Badge","label":{"$type":"Bound","binding":{"$type":"I18n","key":"k","args":{"a":{"$type":"Local","flushOn":{"$type":"OnBlur"},"initialFrom":"@S@","format":"<closure>","parse":"<closure>"}}}},"style":{"tone":"Info"}}}',
    ),
    (
        "Transform.param from",
        '{"id":"g","kind":{"$type":"DataGrid","columns":[{"field":"team","kind":{"$type":"Text"},"label":"Team"}],"rowKeyField":"team","source":{"$type":"Transform","source":{"columns":{"n":{"validity":[true],"values":[1]}},"schema":[{"name":"n","type":"int"}]},"pipeline":[{"$type":"derive","name":"team","expr":{"$type":"param","name":"p"}}],"params":[{"name":"p","from":"@S@"}]}}}',
    ),
    (
        "Expr.param from",
        '{"id":"d","kind":{"$type":"Badge","label":{"$type":"Bound","binding":{"$type":"Expr","expr":{"$type":"param","name":"p"},"params":[{"name":"p","from":"@S@"}]}},"style":{"tone":"Info"}}}',
    ),
    (
        "Accessibility.label",
        '{"id":"d","kind":{"$type":"Badge","label":"D","style":{"tone":"Info"}},"accessibility":{"label":{"$type":"Bound","binding":"@S@"}}}',
    ),
    (
        "StaticRows cell",
        '{"id":"g","kind":{"$type":"DataGrid","columns":[],"source":{"$type":"Static","value":[]},"staticRows":{"headers":["H"],"rows":[[{"$type":"Bound","binding":"@S@"}]]}}}',
    ),
    (
        "FormField Text value",
        '{"id":"f","kind":{"$type":"Form","fields":[{"id":"x","label":"X","required":false,"kind":{"$type":"Text","value":"@S@"}}],"onSubmit":{"$type":"Print"},"submitLabel":"S"}}',
    ),
]


def _declared_at(template: str) -> Node:
    assert template.count('"@S@"') == 1
    return decode(template.replace('"@S@"', _DECLARATION))


@pytest.mark.parametrize("template", [t for _, t in _LITERAL_POSITIONS], ids=[p for p, _ in _LITERAL_POSITIONS])
def test_a_state_inside_a_literal_value_seeds_nothing(template: str) -> None:
    assert "s" not in collect_state_seeds(_declared_at(template))


@pytest.mark.parametrize("template", [t for _, t in _BINDING_POSITIONS], ids=[p for p, _ in _BINDING_POSITIONS])
def test_a_state_at_a_binding_position_seeds_its_default(template: str) -> None:
    assert collect_state_seeds(_declared_at(template)) == {"s": "SEEDED"}


def test_a_literal_does_not_win_a_key_from_the_declaration_after_it() -> None:
    """The first declaration wins its key (§24.4 rule 4), and a literal is not one."""
    custom = _LITERAL_POSITIONS[0][1].replace('"@S@"', _DECLARATION)
    assert seed_of(box(custom, metric("m", "s", '"defaultValue":7,')), "s") == (7, True)
