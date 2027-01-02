"""Class-name vocabulary — the parity contract with the F#/TS reference renderers.

The whole value of this renderer is that its output is *visually consistent*
with the F# and TypeScript hosts: it emits the identical ``fuaran-*`` class
vocabulary, so the byte-copied ``content/fuaran-reference.css`` styles it
unchanged. This module owns the projection from a decoded node's wire
discriminator + style section to that vocabulary, mirroring
``Fuaran.UI.Renderer.Core/Theme.fs`` (``kindClass`` / ``className`` /
``nodeClassName``).

The wire ``kind`` discriminator string IS the ``fuaran-kind-*`` suffix source
(end-to-end consistency, §4d), so a structurally-decoded node that this
renderer does not give a typed body still gets the correct wrapper class.
"""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

from ..model import Node, Obj

# ── Style-enum → class-fragment projection (lowercase the wire enum) ─────────
#
# The wire stores tone/weight/emphasis/role/voice as bare PascalCase strings
# (WIRE_FORMAT.md §3.5); the class fragment is the lowercased name. Role.None
# and Voice.Default contribute no fragment (the default tree renders identically
# to one authored before those fields existed).

_NO_ROLE = frozenset({"None"})
_NO_VOICE = frozenset({"Default"})
_NO_APPEARANCE = frozenset({"Auto"})
_NO_SURFACE = frozenset({"Auto"})
# `TextDirection`'s identity (WIRE_FORMAT §3.1). `auto` IS the absence of a
# declaration, so it contributes no class fragment and a node declaring it is
# byte-identical to one omitting the member.
_NO_DIRECTION = frozenset({"auto"})

# ── Wire kind discriminator → `fuaran-kind-*` class ─────────────────────────
#
# Mirrors Theme.kindClass. Note the two deliberately-divergent grid names:
# layout GridLayout → `fuaran-kind-grid-layout`; visualisation DataGrid →
# `fuaran-kind-grid`.
KIND_CLASS: dict[str, str] = {
    # Layout
    # `Box` (Phase 390) is NOT in this flat map — its `fuaran-kind-*` hook is
    # derived from role + layout mode by `_box_kind_class` (mirrors F# kindClass),
    # so the reference CSS (`.fuaran-kind-stack` / `-grid-layout` / `-dashboard` /
    # `-card`) is unchanged and rendered output stays byte-identical.
    "SplitPanel": "fuaran-kind-split-panel",
    "Tabs": "fuaran-kind-tabs",
    "Stepper": "fuaran-kind-stepper",
    "SummaryList": "fuaran-kind-summary-list",
    "Disclosure": "fuaran-kind-disclosure",
    "Modal": "fuaran-kind-modal",
    "ScrollArea": "fuaran-kind-scroll-area",
    # Display
    "Heading": "fuaran-kind-heading",
    "LabelValueRow": "fuaran-kind-label-value-row",
    "Link": "fuaran-kind-link",
    "Image": "fuaran-kind-image",
    "Media": "fuaran-kind-media",
    "List": "fuaran-kind-list",
    "Toast": "fuaran-kind-toast",
    "CodeBlock": "fuaran-kind-code-block",
    "Math": "fuaran-kind-math",
    "Markdown": "fuaran-kind-markdown",
    "Text": "fuaran-kind-text",
    "Metric": "fuaran-kind-metric",
    "Badge": "fuaran-kind-badge",
    "Sparkline": "fuaran-kind-sparkline",
    "Callout": "fuaran-kind-callout",
    "Progress": "fuaran-kind-progress",
    "Skeleton": "fuaran-kind-skeleton",
    "Icon": "fuaran-kind-icon",
    "Divider": "fuaran-kind-divider",
    # Input
    "Form": "fuaran-kind-form",
    "Filters": "fuaran-kind-filters",
    "Button": "fuaran-kind-button",
    "Toggle": "fuaran-kind-toggle",
    "FileUpload": "fuaran-kind-file-upload",
    "Select": "fuaran-kind-select",
    # Visualisation
    "DataGrid": "fuaran-kind-grid",
    "Chart": "fuaran-kind-chart",
    "Table": "fuaran-kind-table",
    "Map": "fuaran-kind-map",
    # Structural
    "ErrorBoundary": "fuaran-kind-error-boundary",
    "Switch": "fuaran-kind-switch",
    "FragmentDecl": "fuaran-kind-fragment-decl",
    "FragmentRef": "fuaran-kind-fragment-ref",
}

_CLASS_FRAGMENT = re.compile(r"[^a-zA-Z0-9_-]")


def _class_fragment_dashes(match: re.Match[str]) -> str:
    """One ``-`` per UTF-16 code unit: a code point above U+FFFF is two."""
    return "--" if ord(match.group()) > 0xFFFF else "-"


def sanitise_class_fragment(raw: str) -> str:
    """The class-fragment rule (WIRE_FORMAT 25.7), mirroring Theme.

    Every UTF-16 code unit outside ``[a-zA-Z0-9_-]`` becomes ``-``, one for
    one, so a character above U+FFFF (a surrogate pair) becomes ``--``. Case
    and ``_`` are kept and a run is not collapsed. The one copy, shared by the
    kind class and the Custom placeholder.
    """
    return _CLASS_FRAGMENT.sub(_class_fragment_dashes, raw)


_BOX_ROLE_TAG_AND_CLASS: dict[str, tuple[str, str]] = {
    "Group": ("div", "fuaran-box-group"),
    "Section": ("section", "fuaran-box-section"),
    "Main": ("main", "fuaran-box-main"),
    "Navigation": ("nav", "fuaran-box-navigation"),
    "Aside": ("aside", "fuaran-box-aside"),
    "Header": ("header", "fuaran-box-header"),
    "Footer": ("footer", "fuaran-box-footer"),
}


def box_role_tag_and_class(role: object) -> tuple[str, str]:
    """Semantic HTML tag and `.fuaran-box-*` class for a decoded BoxRole."""
    return _BOX_ROLE_TAG_AND_CLASS.get(role if isinstance(role, str) else "Group", ("div", "fuaran-box-group"))


def _box_kind_class(kind: Obj) -> str:
    """The ``fuaran-kind-*`` hook for a Box, derived purely from its layout mode (D78)."""
    layout = kind.fields.get("layout")
    layout_mode = layout.tag if isinstance(layout, Obj) else None
    if layout_mode == "Grid":
        return "fuaran-kind-grid-layout"
    if layout_mode == "Masonry":
        # WIRE_FORMAT §3.6.7 — `Masonry` has no retired kind to inherit a hook
        # from, and deliberately does NOT share the grid's: the two modes fill
        # differently, so a host styling "the grid container" must not catch both.
        return "fuaran-kind-masonry"
    if layout_mode == "Auto":
        return "fuaran-kind-dashboard"
    # Flex, and any unexpected layout, fall to stack.
    return "fuaran-kind-stack"


def kind_class(kind: Obj) -> str:
    """The ``fuaran-kind-*`` class for a decoded node ``kind`` object."""
    tag = kind.tag or ""
    if tag == "Box":
        return _box_kind_class(kind)
    if tag == "Custom":
        module_id = sanitise_class_fragment(str(kind.fields.get("moduleId", "")))
        component_id = sanitise_class_fragment(str(kind.fields.get("componentId", "")))
        return f"fuaran-kind-custom fuaran-custom-{module_id}-{component_id}"
    # A recognised-but-unmapped kind still keys off the wire discriminator so the
    # vocabulary stays consistent end-to-end.
    return KIND_CLASS.get(tag, f"fuaran-kind-{sanitise_class_fragment(tag.lower())}")


def _style_fragment(value: object) -> str:
    return str(value).lower()


def style_class(style: Obj | None) -> str:
    """Project a decoded ``style`` section (or the default) to the BEM-style class.

    Default (no style section): tone=Default, weight=Standard, emphasis=Normal,
    role=None, voice=Default → ``fuaran-node fuaran-tone-default
    fuaran-weight-standard fuaran-emphasis-normal``.
    """
    fields = style.fields if style is not None else {}
    tone = _style_fragment(fields.get("tone", "Default"))
    weight = _style_fragment(fields.get("weight", "Standard"))
    emphasis = _style_fragment(fields.get("emphasis", "Normal"))
    base = f"fuaran-node fuaran-tone-{tone} fuaran-weight-{weight} fuaran-emphasis-{emphasis}"

    role = fields.get("role")
    voice = fields.get("voice")
    appearance = fields.get("appearance")
    surface = fields.get("surface")
    direction = fields.get("direction")
    parts = [base]
    if role is not None and str(role) not in _NO_ROLE:
        parts.append(f"fuaran-role-{_style_fragment(role)}")
    if voice is not None and str(voice) not in _NO_VOICE:
        parts.append(f"fuaran-voice-{_style_fragment(voice)}")
    if appearance is not None and str(appearance) not in _NO_APPEARANCE:
        parts.append(f"fuaran-appearance-{_style_fragment(appearance)}")
    if surface is not None and str(surface) not in _NO_SURFACE:
        parts.append(f"fuaran-surface-{_style_fragment(surface)}")
    # fuaran#1472 / fuaran#1696 — appended LAST, after the role/voice/appearance/
    # surface pairs, so every class string a document without non-default
    # extensions produces is byte-identical to what it was before. The CLASS is
    # what carries the ISOLATION: the reference stylesheet gives `.fuaran-dir-ltr,
    # .fuaran-dir-rtl` `unicode-bidi: isolate`, and `dir` alone would state a
    # direction while leaving the text AROUND the run reordered (§3.1 rule 2).
    if direction is not None and str(direction) not in _NO_DIRECTION:
        parts.append(f"fuaran-dir-{_style_fragment(direction)}")
    return " ".join(parts)


def node_class_name(node: Node) -> str:
    """The full wrapper className: kind class + semantic-style class."""
    style = node.extras.get("style")
    style_obj = style if isinstance(style, Obj) else None
    return kind_class(node.kind) + " " + style_class(style_obj)


def badge_variant_class(style: Obj | None) -> str:
    """Map `Node.style.tone` to its `fuaran-badge-{x}` fragment (`Default`/`Subdued`/absent -> `'neutral'`)."""
    tone = str(style.fields.get("tone", "Default")) if style is not None else "Default"
    return "neutral" if tone in ("Default", "Subdued") else tone.lower()


def button_variant_class(style: Obj | None) -> str:
    """Map `Node.style` (`appearance` + `tone`) to its `fuaran-button-{x}` fragment."""
    fields = style.fields if style is not None else {}
    appearance = str(fields.get("appearance", "Auto"))
    tone = str(fields.get("tone", "Default"))
    if appearance == "Solid":
        return "destructive" if tone == "Critical" else "primary"
    if appearance == "Plain":
        return "tertiary"
    return "secondary"


def heading_variant_class(style: Obj | None) -> str:
    """Map `Node.style.role` to its ` fuaran-heading-{x}` modifier (`''` for `None`/`Data`/absent)."""
    role = str(style.fields.get("role", "None")) if style is not None else "None"
    if role == "Eyebrow":
        return " fuaran-heading-eyebrow"
    if role == "Caption":
        return " fuaran-heading-caption"
    if role == "Lede":
        return " fuaran-heading-lead"
    return ""


# ── Trend sentiment (fuaran#867, WIRE_FORMAT §3.6.1) ────────────────────────


def trend_sentiment(polarity: object, trend: float) -> tuple[str, str]:
    """``(sentiment, glyph)`` for a resolved trend under a declared polarity.

    Mirrors the reference host's ``Theme.trendSentiment``. ``sentiment =
    sign(trend) x polarity``, where ``HigherIsBetter`` is ``+1`` and
    ``LowerIsBetter`` is ``-1``: a positive product is an improvement, a negative
    product a regression, a zero trend neither. An ABSENT polarity is
    ``HigherIsBetter`` (§3.6's omit-when-default table), which is why the
    parameter is typed loosely — the decoded model omits the field at its
    default, so ``None`` is the ordinary case and not a missing value.

    Two things this deliberately does NOT do, each ruling out a spelling someone
    will otherwise propose. It never negates the value: the numeric text, its
    sign included, is identical under either declaration, so polarity changes how
    the number READS and never what it SAYS. And it never writes to ``tone``: a
    renderer that inferred "improving => tile is Success" would re-create in the
    render the exact conflation the wire slot exists to remove, and would
    override an emitter's deliberate ``Critical`` on a metric improving from a
    bad place.

    The glyphs are U+25B2 BLACK UP-POINTING TRIANGLE, U+25BC BLACK DOWN-POINTING
    TRIANGLE and U+2192 RIGHTWARDS ARROW — named here so a mojibake in this file
    is a diff a reviewer can catch rather than a rendered byte nobody pinned.
    They carry the sentiment on a NON-COLOUR channel (WCAG 1.4.1 — colour alone
    fails), and the renderer hangs the fragment on the glyph as an ``aria-label``
    so assistive technology hears the sentiment without the numeric text being
    replaced by it. The glyph tracks SENTIMENT, not the number's direction: under
    an inverted polarity the triangle deliberately disagrees with the sign, and
    that disagreement is the visible evidence the declaration was honoured.
    """
    direction = -1.0 if str(polarity) == "LowerIsBetter" else 1.0
    sentiment = trend * direction
    if sentiment > 0.0:
        return "improving", "▲"
    if sentiment < 0.0:
        return "regressing", "▼"
    return "unchanged", "→"


def text_direction_attrs(style: Obj | None) -> list[tuple[str, str]]:
    """The `dir` attribute a declared `style.direction` emits (§3.1 rule 1).

    Empty for `auto` and for an absent member, which are the same statement: this
    host has NOT adopted the reference tier's `dir="auto"` isolation heuristic
    over runtime-bound display leaves, and inventing one under a declaration slot
    would conflate two different claims. `fuaran-go` and `fuaran-rs` take the
    same posture, so the three read alike.

    Separate from ``style_class`` because the two halves land in different places
    - the class on the wrapper's class list, the attribute in its attribute list
    - and because §3.1 states them as two obligations: a host can emit the
    direction and fail to isolate the run, which is half the contract and the
    half that reorders the text around the value.
    """
    fields = style.fields if style is not None else {}
    direction = fields.get("direction")
    if direction is None or str(direction) in _NO_DIRECTION:
        return []
    return [("dir", str(direction))]


def grid_row_interactive_class(has_row_action: bool) -> str:
    """Phase 1701 - the row-action affordance marker on a data-bound grid row.

    The reference stylesheet's pointer rule keys on THIS class rather than on
    ``.fuaran-grid-row:hover`` / ``.fuaran-table-row:hover``, so a pointer
    promises interactivity exactly where the document declared a row action and
    nowhere else. A grid that declares none keeps the hover background and the
    ordinary arrow, which is what its rows are: content.

    Emitted on the BOUND leg only, and that is a property of the format rather
    than of this host (``WIRE_FORMAT.md`` 3.6.24): a ``staticRows`` grid honours
    no row action in any tier, so its rows carry no marker whatever the grid
    declares.

    The leading space is the caller's convention - the fragment is appended to a
    base class string.
    """
    return " fuaran-grid-row-interactive" if has_row_action else ""


_ROOT_BLOCK_RE = re.compile(r":root\s*\{([\s\S]*?)\n\}")
_CSS_COMMENT_RE = re.compile(r"/\*[\s\S]*?\*/")
_ROOT_DECL_RE = re.compile(r"(--fuaran-[a-z0-9-]+)\s*:\s*([^;]+);")


def root_anchor_var_name(name: str) -> str:
    """Phase 3343 — derive ``--fuaran-root-*`` anchor name for a ``--fuaran-*`` token."""
    return f"--fuaran-root-{name[9:]}" if name.startswith("--fuaran-") else name


@lru_cache(maxsize=1)
def default_root_theme_vars() -> dict[str, str]:
    """Extract the canonical 191 ``:root`` custom properties from the bundled reference CSS."""
    css_path = Path(__file__).resolve().parent / "content" / "fuaran-reference.css"
    css = css_path.read_text(encoding="utf-8")
    match = _ROOT_BLOCK_RE.search(css)
    if match is None:
        return {}
    body = _CSS_COMMENT_RE.sub("", match.group(1))
    return {m.group(1).strip(): m.group(2).strip() for m in _ROOT_DECL_RE.finditer(body)}


def merge_theme_scope(
    outer: dict[str, str],
    inner_decls: list[tuple[str, str]],
) -> dict[str, str]:
    """Phase 3343 — merge validated inner ``Box.themeScope`` declarations over an outer scope."""
    if not inner_decls:
        return outer
    merged = dict(outer)
    for k, v in inner_decls:
        merged[k] = v
    return merged


def theme_scope_declarations(scope: dict[str, str]) -> list[tuple[str, str]]:
    """Phase 3343 — deterministic sorted declarations for an active lexical theme scope."""
    if not scope:
        return []
    return sorted(scope.items(), key=lambda kv: kv[0])


def mount_boundary_reanchor_declarations(active_scope: dict[str, str]) -> list[tuple[str, str]]:
    """Phase 3343 — deterministic re-anchor declarations for an isolated ``Mount`` boundary."""
    if not active_scope:
        return []
    defaults = default_root_theme_vars()
    out: list[tuple[str, str]] = []
    for k in sorted(active_scope.keys()):
        default_val = defaults.get(k)
        if default_val is not None:
            out.append((k, f"var({root_anchor_var_name(k)}, {default_val})"))
        else:
            out.append((k, "initial"))
    return out
