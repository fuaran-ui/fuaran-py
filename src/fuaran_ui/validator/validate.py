"""Pre-emit validation surface (default-deny by shape).

The decoder already rejects malformed *wire* input; this surface validates a
*constructed* tree before it is emitted, catching the structural defects an
author is most likely to introduce — empty node ids, duplicate ids, and
unrecognised node kinds — and returning structured findings rather than throwing.
It is intentionally small for the bootstrap; the full rule set (the analogue of
the language tier's validator framework) is filled in incrementally.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TypeGuard, cast

from ..charts import (
    MARK_KINDS,
    PROMOTED_KINDS,
    ChartSpec,
    _string_of,
    _try_parse_day,
    _try_parse_instant,
    chart_spec_of,
    ends_on_time,
    handle_problem,
    mark_field_problem,
    scale_problem,
)
from ..charts.mark_rows import mark_rows_problem, promoted_spec_problem, region_problem
from ..emission_grammar import find_src_doc_unsafe_reason, is_fuaran_custom_property_name, is_safe_theme_scope_value
from ..limits import MAX_BUTTON_MENU_ITEMS
from ..model import Arr, Node, Obj, Value
from ..ops.enumeration import Position, Slot, slots
from ..schema.decode import KNOWN_KINDS, kept_member_paths

# ``_string_of`` / ``_try_parse_day`` are the LOWERING's own projections, imported
# rather than re-derived: the annotation grounding below decides which category
# keys and which dates exist, and the picture decides the same thing when it
# labels its bands and places its ticks. A second copy is how a validator ends up
# refusing a key the chart goes on to draw, or admitting one it cannot find.


@dataclass(frozen=True)
class Finding:
    """A structural validation finding at a ``$``-rooted path."""

    code: str
    path: str
    message: str


def validate_node(node: Node) -> list[Finding]:
    """Walk a node tree, returning any structural findings (empty list ⇒ clean)."""
    findings: list[Finding] = []
    seen_ids: set[str] = set()
    _walk(node, "$", findings, seen_ids)
    _check_main_landmarks(node, "$", findings)
    _check_filter_edges(node, findings)
    return findings


def _walk(node: Node, path: str, findings: list[Finding], seen_ids: set[str]) -> None:
    if node.id == "":
        findings.append(Finding("FUARAN-EMPTY-ID", f"{path}.id", "a node carries an empty id"))
    elif node.id in seen_ids:
        findings.append(Finding("FUARAN-DUP-ID", f"{path}.id", f"node id '{node.id}' appears more than once"))
    else:
        seen_ids.add(node.id)

    if node.kind.tag not in KNOWN_KINDS:
        findings.append(Finding("UNKNOWN_NODE_KIND", f"{path}.kind.$type", f"unrecognised node kind '{node.kind.tag}'"))

    # FUARAN175 (Warning; §15.8, D45) — one per member this node's objects keep. A kept member is
    # never read, so validation judges declared content only and reports the member, never refuses
    # it: the finding is advisory like every other here. Its `path` is the member's document path;
    # the message names the node and the member's `$`-rooted path inside it (the vocabulary shape).
    for member in kept_member_paths(node):
        findings.append(
            Finding(
                "FUARAN175",
                path + member[1:],
                f"node '{node.id}' carries '{member}', a member its shape does not declare — it is kept on "
                "re-encode and never read here (WIRE_FORMAT 15.8); drop it, or check the spelling against the "
                "declared members (Phase 2880)",
            )
        )

    if node.kind.tag == "Switch":
        _check_switch(node.kind, f"{path}.kind", findings)

    if node.kind.tag == "Chart":
        _check_chart(node, node.kind, f"{path}.kind", findings)

    if node.kind.tag == "Form":
        _check_field_rules(node, node.kind, f"{path}.kind", findings)
        _check_sliders(node.id, node.kind, f"{path}.kind", "fields", findings)

    if node.kind.tag == "Filters":
        _check_sliders(node.id, node.kind, f"{path}.kind", "items", findings)

    if node.kind.tag == "Media":
        _check_media_label(node, node.kind, f"{path}.kind", findings)

    if node.kind.tag == "Drawing":
        _check_drawing(node, node.kind, f"{path}.kind", findings)

    if node.kind.tag == "Embed":
        _check_embed(node, node.kind, f"{path}.kind", findings)

    if node.kind.tag == "Box":
        _check_box_theme_scope(node, node.kind, f"{path}.kind", findings)
        _check_box_key_bindings(node, node.kind, f"{path}.kind", findings)

    if node.kind.tag == "DataGrid":
        _check_tree_grid(node, node.kind, f"{path}.kind", findings)

    if node.kind.tag == "Button":
        _check_button_menu(node, node.kind, f"{path}.kind", findings)

    if node.kind.tag == "SplitPanel":
        _check_split_panel(node, node.kind, f"{path}.kind", findings)

    _check_inert_control(node, node.kind, f"{path}.kind", findings)

    # Every position the node holds another node in (the keyed walk): the kind's own
    # children and arms, slot arguments, the `state` alternatives and the author-declared
    # `fallback` (fuaran#1812), so NodeId uniqueness (8.1) and every rule hold across them.
    # Walked in wire-document order, the node object's members in canonical (code point)
    # order: `fallback` before the kind's positions, `state` after them, so "the first
    # occurrence" of a repeated id is the first in the document (WIRE_FORMAT 27.8.2).
    for slot in sorted(slots(node), key=_document_order):
        child_path = path + "".join(f"[{step}]" if isinstance(step, int) else f".{step}" for step in slot.address)
        _walk(slot.node, child_path, findings, seen_ids)


def _document_order(slot: Slot) -> tuple[str, tuple[str, ...]]:
    """A slot's place among its node's members: the member, then (outside the kind,
    whose positions keep the order ``slots`` gives) the rest of its address."""
    address = slot.address
    head = str(address[0])
    return head, () if head == "kind" else tuple(str(step) for step in address[1:])


def _check_media_label(node: Node, kind: Obj, path: str, findings: list[Finding]) -> None:
    """FUARAN108 (fuaran#1076) — a media transport with no accessible name.

    Only a LITERAL is judged. A ``Bound`` or ``I18n`` label resolves at render
    time from data this walk cannot see, so calling it empty would be a guess.
    What is left is the case that is decidable and is also the case that actually
    happens: an author who fills the source and forgets the name.

    Whitespace counts as empty. A label of ``" "`` is not a name a listener can
    act on, and admitting it would make the rule trivially evadable by a space —
    which is worse than not having the rule, because the document would then carry
    a green gate saying it had been checked.

    Error rather than Warning because there is no legitimate shape it refuses: a
    media element is a transport, not a picture, so unlike an image's ``alt``
    there is no honest empty case for it to have.
    """
    label = kind.fields.get("label")
    # A decoded `TextSource.Literal` IS the bare string on this host's structural
    # model; every other case is an `Obj` and is deliberately not judged.
    if isinstance(label, str) and label.strip() == "":
        findings.append(
            Finding(
                "FUARAN108",
                f"{path}.label",
                f"media node '{node.id}' has an EMPTY label — a media element is a transport, not a "
                "picture, so it is never decorative and there is no honest empty case the way there is "
                'for an image\'s alt; without a name it is announced to a screen reader as "video" or '
                '"audio" and nothing more, telling the reader that a player exists and not what it '
                "plays. Give 'label' the text a listener needs to decide whether to play it",
            )
        )

    # FUARAN113 (fuaran#1110) — the same judgement, per track. Reported
    # INDEPENDENTLY of FUARAN108 rather than short-circuiting on it: a node can
    # carry both defects, and a walk that reported only the node-level one would
    # send an author back for a second pass after fixing it.
    #
    # The wire REQUIRES the member (`reject-media-track-missing-srclang` is its
    # sibling for `srcLang`); what a decoder cannot refuse is the empty value
    # that satisfies the requirement while meaning nothing, which is exactly the
    # split §3.6.6 draws between the wire and an authoring-side gate.
    tracks = kind.fields.get("tracks")
    if isinstance(tracks, Arr):
        for i, entry in enumerate(tracks.items):
            if not isinstance(entry, Obj):
                continue
            label = entry.fields.get("label")
            if isinstance(label, str) and label.strip() == "":
                findings.append(
                    Finding(
                        "FUARAN113",
                        f"{path}.tracks[{i}].label",
                        f"media node '{node.id}' carries a text track at index {i} with an EMPTY label - a "
                        "track's label IS its entry in the user agent's track menu, and it is the only thing "
                        "that tells one track from another there, so an unlabelled one is offered as its kind "
                        "alone and a reader choosing between two captions tracks is shown two identical "
                        "choices. Give the track's 'label' the text a reader needs to pick it",
                    )
                )


_MAX_DRAWING_HANDLES = 64


def _check_drawing(node: Node, kind: Obj, path: str, findings: list[Finding]) -> None:
    """Phase 3076 / Phase 3077 — ``DrawingSpec.manipulation`` (FUARAN184–FUARAN189)
    and ``DrawingSpec.handles`` (FUARAN190–FUARAN198) pre-emit invariants."""

    def _is_finite_num(v: object) -> TypeGuard[int | float]:
        return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(float(v))

    def _viewbox_is_degenerate() -> tuple[bool, object, object]:
        vb = kind.fields.get("viewBox")
        if not isinstance(vb, Obj):
            return False, None, None
        min_x = vb.fields.get("minX")
        min_y = vb.fields.get("minY")
        width = vb.fields.get("width")
        height = vb.fields.get("height")
        degen = (
            not _is_finite_num(min_x)
            or not _is_finite_num(min_y)
            or not _is_finite_num(width)
            or not _is_finite_num(height)
            or float(width) <= 0.0
            or float(height) <= 0.0
        )
        return degen, width, height

    vb_degen, vb_width, vb_height = _viewbox_is_degenerate()

    manip = kind.fields.get("manipulation")
    manip_seen_keys: dict[str, list[str]] = {}
    if isinstance(manip, Obj):
        if vb_degen:
            findings.append(
                Finding(
                    "FUARAN189",
                    f"{path}.viewBox",
                    f"drawing '{node.id}' declares manipulation over a degenerate viewBox "
                    f"(width={vb_width}, height={vb_height}) — coordinate inversion requires a finite viewBox "
                    "with strictly positive width and height (Phase 3076)",
                )
            )

        channels: list[tuple[str, Obj]] = [
            (name, item)
            for name in ("x", "y", "panX", "panY", "zoom")
            if isinstance((item := manip.fields.get(name)), Obj)
        ]

        if not channels:
            findings.append(
                Finding(
                    "FUARAN184",
                    f"{path}.manipulation",
                    f"drawing '{node.id}' declares manipulation with no active channels "
                    "(x, y, panX, panY and zoom are all absent) — declare at least one channel or omit manipulation "
                    "(Phase 3076)",
                )
            )
        else:
            for channel, binding in channels:
                ch_path = f"{path}.manipulation.{channel}"
                key = binding.fields.get("stateKey")
                if not isinstance(key, str) or key.strip() == "":
                    bad_key = key if isinstance(key, str) else ""
                    findings.append(
                        Finding(
                            "FUARAN185",
                            f"{ch_path}.stateKey",
                            f"drawing '{node.id}' manipulation.{channel} has invalid stateKey '{bad_key}': "
                            "stateKey must be non-empty — supply a non-empty state key outside the host-reserved "
                            "'host.' prefix (Phase 3076)",
                        )
                    )
                elif key.startswith("host."):
                    findings.append(
                        Finding(
                            "FUARAN185",
                            f"{ch_path}.stateKey",
                            f"drawing '{node.id}' manipulation.{channel} has invalid stateKey '{key}': "
                            "stateKey must not start with 'host.' — supply a non-empty state key outside the "
                            "host-reserved 'host.' prefix (Phase 3076)",
                        )
                    )
                else:
                    manip_seen_keys.setdefault(key, []).append(channel)

                is_zoom = channel == "zoom"

                def _check_finite_bound(
                    field_name: str,
                    ch: str = channel,
                    bp: str = ch_path,
                    b: Obj = binding,
                ) -> tuple[bool, float | None]:
                    if field_name not in b.fields:
                        return True, None
                    raw = b.fields[field_name]
                    if not _is_finite_num(raw):
                        findings.append(
                            Finding(
                                "FUARAN186",
                                f"{bp}.{field_name}",
                                f"drawing '{node.id}' manipulation.{ch} has invalid bounds: "
                                f"{field_name} must be a finite number — supply finite ordered bounds "
                                "(strictly positive for zoom) containing any explicit initial value (Phase 3076)",
                            )
                        )
                        return False, None
                    return True, float(raw)

                min_finite, min_val = _check_finite_bound("min")
                max_finite, max_val = _check_finite_bound("max")
                init_finite, init_val = _check_finite_bound("initial")

                if is_zoom:
                    min_pos_ok = True
                    if min_val is not None and min_val <= 0.0:
                        findings.append(
                            Finding(
                                "FUARAN186",
                                f"{ch_path}.min",
                                f"drawing '{node.id}' manipulation.{channel} has invalid bounds: "
                                f"zoom min ({min_val:g}) must be strictly positive — supply finite ordered bounds "
                                "(strictly positive for zoom) containing any explicit initial value (Phase 3076)",
                            )
                        )
                        min_pos_ok = False
                    max_pos_ok = True
                    if max_val is not None and max_val <= 0.0:
                        findings.append(
                            Finding(
                                "FUARAN186",
                                f"{ch_path}.max",
                                f"drawing '{node.id}' manipulation.{channel} has invalid bounds: "
                                f"zoom max ({max_val:g}) must be strictly positive — supply finite ordered bounds "
                                "(strictly positive for zoom) containing any explicit initial value (Phase 3076)",
                            )
                        )
                        max_pos_ok = False
                    if min_finite and max_finite and min_pos_ok and max_pos_ok:
                        eff_min = min_val if min_val is not None else 0.25
                        eff_max = max_val if max_val is not None else 4.0
                        if eff_min > eff_max:
                            findings.append(
                                Finding(
                                    "FUARAN186",
                                    ch_path,
                                    f"drawing '{node.id}' manipulation.{channel} has invalid bounds: "
                                    f"effective zoom bounds [{eff_min:g}, {eff_max:g}] have min > max — supply finite "
                                    "ordered bounds (strictly positive for zoom) containing any explicit initial value "
                                    "(Phase 3076)",
                                )
                            )
                        elif init_val is not None and init_finite and (init_val < eff_min or init_val > eff_max):
                            findings.append(
                                Finding(
                                    "FUARAN186",
                                    f"{ch_path}.initial",
                                    f"drawing '{node.id}' manipulation.{channel} has invalid bounds: "
                                    f"initial ({init_val:g}) lies outside effective zoom bounds "
                                    f"[{eff_min:g}, {eff_max:g}] — supply finite ordered bounds "
                                    "(strictly positive for zoom) containing any explicit initial value (Phase 3076)",
                                )
                            )
                else:
                    order_ok = True
                    if min_val is not None and max_val is not None and min_finite and max_finite and min_val > max_val:
                        findings.append(
                            Finding(
                                "FUARAN186",
                                ch_path,
                                f"drawing '{node.id}' manipulation.{channel} has invalid bounds: "
                                f"min ({min_val:g}) is greater than max ({max_val:g}) — supply finite ordered bounds "
                                "(strictly positive for zoom) containing any explicit initial value (Phase 3076)",
                            )
                        )
                        order_ok = False
                    if order_ok and init_finite and init_val is not None:
                        below_min = min_val is not None and min_finite and init_val < min_val
                        above_max = max_val is not None and max_finite and init_val > max_val
                        if below_min or above_max:
                            findings.append(
                                Finding(
                                    "FUARAN186",
                                    f"{ch_path}.initial",
                                    f"drawing '{node.id}' manipulation.{channel} has invalid bounds: "
                                    f"initial ({init_val:g}) lies outside declared bounds — supply finite ordered "
                                    "bounds (strictly positive for zoom) containing any explicit initial value "
                                    "(Phase 3076)",
                                )
                            )

                if "sensitivity" in binding.fields:
                    sens = binding.fields["sensitivity"]
                    if not _is_finite_num(sens):
                        findings.append(
                            Finding(
                                "FUARAN187",
                                f"{ch_path}.sensitivity",
                                f"drawing '{node.id}' manipulation.{channel} has invalid parameter: "
                                "sensitivity must be a finite non-zero number — sensitivity must be finite and "
                                "non-zero, and step must be finite and strictly positive (Phase 3076)",
                            )
                        )
                    elif float(sens) == 0.0:
                        findings.append(
                            Finding(
                                "FUARAN187",
                                f"{ch_path}.sensitivity",
                                f"drawing '{node.id}' manipulation.{channel} has invalid parameter: "
                                "sensitivity must be non-zero — sensitivity must be finite and non-zero, "
                                "and step must be finite and strictly positive (Phase 3076)",
                            )
                        )

                if "step" in binding.fields:
                    step = binding.fields["step"]
                    if not _is_finite_num(step):
                        findings.append(
                            Finding(
                                "FUARAN187",
                                f"{ch_path}.step",
                                f"drawing '{node.id}' manipulation.{channel} has invalid parameter: "
                                "step must be a finite strictly positive number — sensitivity must be finite and "
                                "non-zero, and step must be finite and strictly positive (Phase 3076)",
                            )
                        )
                    elif float(step) <= 0.0:
                        findings.append(
                            Finding(
                                "FUARAN187",
                                f"{ch_path}.step",
                                f"drawing '{node.id}' manipulation.{channel} has invalid parameter: "
                                f"step ({float(step):g}) must be strictly positive — sensitivity must be finite and "
                                "non-zero, and step must be finite and strictly positive (Phase 3076)",
                            )
                        )

            for dup_key, dup_channels in manip_seen_keys.items():
                if len(dup_channels) > 1:
                    findings.append(
                        Finding(
                            "FUARAN188",
                            f"{path}.manipulation",
                            f"drawing '{node.id}' manipulation binds stateKey '{dup_key}' on multiple channels "
                            f"({', '.join(dup_channels)}) — each manipulation channel on a drawing must target a "
                            "distinct state key (Phase 3076)",
                        )
                    )

    handles_raw = kind.fields.get("handles")
    handles = [item for item in handles_raw.items if isinstance(item, Obj)] if isinstance(handles_raw, Arr) else []
    if not handles:
        return

    if vb_degen:
        findings.append(
            Finding(
                "FUARAN198",
                f"{path}.viewBox",
                f"drawing '{node.id}' declares handles over a degenerate viewBox "
                f"(width={vb_width}, height={vb_height}) — coordinate inversion requires a finite viewBox "
                "with strictly positive width and height (Phase 3077)",
            )
        )

    if len(handles) > _MAX_DRAWING_HANDLES:
        findings.append(
            Finding(
                "FUARAN190",
                f"{path}.handles",
                f"drawing '{node.id}' declares {len(handles)} handles, exceeding the ceiling of "
                f"{_MAX_DRAWING_HANDLES} — keep handles within the bounded limit (Phase 3077)",
            )
        )

    seen_ids: set[str] = set()
    handle_seen_keys: dict[str, list[str]] = {}

    for idx, handle in enumerate(handles):
        h_path = f"{path}.handles[{idx}]"
        raw_id = handle.fields.get("id")
        hid = raw_id if isinstance(raw_id, str) else ""
        if hid.strip() == "":
            findings.append(
                Finding(
                    "FUARAN191",
                    f"{h_path}.id",
                    f"drawing '{node.id}' handles[{idx}] has invalid id '{hid}': handle id must be non-empty — "
                    "supply a unique non-empty handle id (Phase 3077)",
                )
            )
        elif hid in seen_ids:
            findings.append(
                Finding(
                    "FUARAN191",
                    f"{h_path}.id",
                    f"drawing '{node.id}' handles[{idx}] has invalid id '{hid}': duplicate handle id on drawing — "
                    "supply a unique non-empty handle id (Phase 3077)",
                )
            )
        else:
            seen_ids.add(hid)

        label = handle.fields.get("label")
        if isinstance(label, str) and label.strip() == "":
            findings.append(
                Finding(
                    "FUARAN192",
                    f"{h_path}.label",
                    f"drawing '{node.id}' handles[{idx}] ('{hid}') has an empty accessible label — "
                    "supply a non-empty label for screen readers (Phase 3077)",
                )
            )

        has_x_key = "xStateKey" in handle.fields
        has_y_key = "yStateKey" in handle.fields
        if not has_x_key and not has_y_key:
            findings.append(
                Finding(
                    "FUARAN193",
                    h_path,
                    f"drawing '{node.id}' handles[{idx}] ('{hid}') omits both xStateKey and yStateKey — "
                    "bind at least one coordinate axis to a state key (Phase 3077)",
                )
            )

        for axis_key in ("xStateKey", "yStateKey"):
            if axis_key not in handle.fields:
                continue
            raw_key = handle.fields[axis_key]
            if not isinstance(raw_key, str) or raw_key.strip() == "":
                bad_key = raw_key if isinstance(raw_key, str) else ""
                findings.append(
                    Finding(
                        "FUARAN194",
                        f"{h_path}.{axis_key}",
                        f"drawing '{node.id}' handles[{idx}] ('{hid}') {axis_key} has invalid stateKey '{bad_key}': "
                        "stateKey must be non-empty — supply a non-empty state key outside the host-reserved "
                        "'host.' prefix (Phase 3077)",
                    )
                )
            elif raw_key.startswith("host."):
                findings.append(
                    Finding(
                        "FUARAN194",
                        f"{h_path}.{axis_key}",
                        f"drawing '{node.id}' handles[{idx}] ('{hid}') {axis_key} has invalid stateKey '{raw_key}': "
                        "stateKey must not start with 'host.' — supply a non-empty state key outside the "
                        "host-reserved 'host.' prefix (Phase 3077)",
                    )
                )
            else:
                handle_seen_keys.setdefault(raw_key, []).append(f"handles[{idx}].{axis_key}")

        for axis_name, bounds_name in (("x", "xBounds"), ("y", "yBounds")):
            coord_finite = True
            coord_val: float | None = None
            if axis_name in handle.fields:
                raw_coord = handle.fields[axis_name]
                if not _is_finite_num(raw_coord):
                    coord_finite = False
                    findings.append(
                        Finding(
                            "FUARAN195",
                            f"{h_path}.{axis_name}",
                            f"drawing '{node.id}' handles[{idx}] ('{hid}') has invalid {axis_name} bounds: "
                            f"{axis_name} must be a finite number (Phase 3077)",
                        )
                    )
                else:
                    coord_val = float(raw_coord)

            bounds = handle.fields.get(bounds_name)
            if isinstance(bounds, Obj):
                b_min = bounds.fields.get("min")
                b_max = bounds.fields.get("max")
                if not _is_finite_num(b_min) or not _is_finite_num(b_max):
                    findings.append(
                        Finding(
                            "FUARAN195",
                            f"{h_path}.{bounds_name}",
                            f"drawing '{node.id}' handles[{idx}] ('{hid}') has invalid {axis_name} bounds: "
                            f"{bounds_name} min and max must be finite numbers (Phase 3077)",
                        )
                    )
                elif float(b_min) > float(b_max):
                    findings.append(
                        Finding(
                            "FUARAN195",
                            f"{h_path}.{bounds_name}",
                            f"drawing '{node.id}' handles[{idx}] ('{hid}') has invalid {axis_name} bounds: "
                            f"{bounds_name} min ({float(b_min):g}) is greater than max ({float(b_max):g}) (Phase 3077)",
                        )
                    )
                elif coord_val is not None and coord_finite and (coord_val < float(b_min) or coord_val > float(b_max)):
                    findings.append(
                        Finding(
                            "FUARAN195",
                            f"{h_path}.{axis_name}",
                            f"drawing '{node.id}' handles[{idx}] ('{hid}') has invalid {axis_name} bounds: "
                            f"{axis_name} ({coord_val:g}) lies outside {bounds_name} "
                            f"[{float(b_min):g}, {float(b_max):g}] (Phase 3077)",
                        )
                    )

            scale = handle.fields.get(f"{axis_name}Scale")
            lower = bounds.fields.get("min") if isinstance(bounds, Obj) else None
            problem = (
                scale_problem(scale, float(lower) if _is_finite_num(lower) else None, axis_name)
                if isinstance(scale, Obj)
                else None
            )
            if problem is not None:
                findings.append(
                    Finding(
                        "FUARAN216",
                        f"{h_path}.{axis_name}Scale",
                        f"drawing '{node.id}' handles[{idx}] ('{hid}') {axis_name}Scale cannot be turned back "
                        f"into a value: {problem} (Phase 3129)",
                    )
                )

        if "step" in handle.fields:
            st = handle.fields["step"]
            if not _is_finite_num(st):
                findings.append(
                    Finding(
                        "FUARAN196",
                        f"{h_path}.step",
                        f"drawing '{node.id}' handles[{idx}] ('{hid}') has invalid parameter: "
                        "step must be a finite strictly positive number (Phase 3077)",
                    )
                )
            elif float(st) <= 0.0:
                findings.append(
                    Finding(
                        "FUARAN196",
                        f"{h_path}.step",
                        f"drawing '{node.id}' handles[{idx}] ('{hid}') has invalid parameter: "
                        f"step ({float(st):g}) must be strictly positive (Phase 3077)",
                    )
                )

        if "hitRadius" in handle.fields:
            hr = handle.fields["hitRadius"]
            if not _is_finite_num(hr):
                findings.append(
                    Finding(
                        "FUARAN196",
                        f"{h_path}.hitRadius",
                        f"drawing '{node.id}' handles[{idx}] ('{hid}') has invalid parameter: "
                        "hitRadius must be a finite strictly positive number (Phase 3077)",
                    )
                )
            elif float(hr) <= 0.0:
                findings.append(
                    Finding(
                        "FUARAN196",
                        f"{h_path}.hitRadius",
                        f"drawing '{node.id}' handles[{idx}] ('{hid}') has invalid parameter: "
                        f"hitRadius ({float(hr):g}) must be strictly positive (Phase 3077)",
                    )
                )

    for key, h_owners in handle_seen_keys.items():
        all_owners = [f"manipulation.{ch}" for ch in manip_seen_keys.get(key, ())] + list(h_owners)
        if len(all_owners) > 1:
            findings.append(
                Finding(
                    "FUARAN197",
                    f"{path}.handles",
                    f"drawing '{node.id}' binds stateKey '{key}' across multiple owners ({', '.join(all_owners)}) — "
                    "every handle axis and manipulation channel on a drawing must target a distinct state key "
                    "(Phase 3077)",
                )
            )


def _check_switch(kind: Obj, path: str, findings: list[Finding]) -> None:
    """Switch-specific structural checks (Phase 392): duplicate match values
    (dead cases, FUARAN082) and an empty/ungrounded state key (FUARAN083)."""
    if kind.fields.get("stateKey") == "":
        findings.append(
            Finding(
                "FUARAN083",
                f"{path}.stateKey",
                "switch has an empty stateKey — it can never resolve a case and is stuck on its "
                "default; name the key it should read",
            )
        )
    cases = kind.fields.get("cases")
    if isinstance(cases, Arr):
        seen: set[str] = set()
        for index, case in enumerate(cases.items):
            if isinstance(case, Obj):
                # fuaran#1535 — FUARAN147: a case selects on a string ``match``
                # XOR a ``when`` predicate. The PRE-EMIT twin of the decoder's
                # own refusal, and it exists for the reason every pre-emit shape
                # rule does: a tree authored in Python never passes through the
                # decoder, so without it the one shape the wire refuses is
                # reachable by construction.
                has_match = "match" in case.fields
                has_when = "when" in case.fields
                if has_match and has_when:
                    findings.append(
                        Finding(
                            "FUARAN147",
                            f"{path}.cases[{index}]",
                            "switch case carries both 'match' and 'when' — exactly one selects a "
                            "case; 'match' compares the switch's `on` selector against a literal, "
                            "'when' evaluates a Binding<bool> and needs no selector",
                        )
                    )
                elif not has_match and not has_when:
                    findings.append(
                        Finding(
                            "FUARAN147",
                            f"{path}.cases[{index}]",
                            "switch case carries neither 'match' nor 'when' — a case that names no "
                            "condition can never be selected; give it a literal 'match' against the "
                            "switch's `on` selector, or a 'when' Binding<bool> predicate",
                        )
                    )
                # FUARAN082 is over the MATCH cases only (fuaran#1535). Two
                # predicate cases are not duplicates of each other: ``when``
                # carries a binding, two bindings equal today may resolve
                # differently tomorrow, and structural equality of two predicates
                # is not the question this rule asks.
                # One finding at EACH case after the first that repeats the value, located at that case
                # (WIRE_FORMAT 27.8.2): each is a dead case.
                match = case.fields.get("match")
                if isinstance(match, str):
                    if match in seen:
                        findings.append(
                            Finding(
                                "FUARAN082",
                                f"{path}.cases[{index}].match",
                                f"switch case {index} matches '{match}', which an earlier case already matches — "
                                "first-match-wins makes this case dead; give each case a distinct match value",
                            )
                        )
                    seen.add(match)


_NUMERIC_COLUMN_TYPES = frozenset({"int", "float", "bool"})  # bool coerces 1/0 at lowering

_DATED_COLUMN_TYPES = frozenset({"date", "timestamp", "timestamp_ms", "timestamp_us", "timestamp_ns"})
"""The column types a temporal x-axis can read (FUARAN097, Phase 882; every timestamp
unit since Phase 2206). All are honoured: a timestamp's time-of-day is DISCARDED by
the lowering, which is a documented narrowing, not a mismatch."""


def _non_finite_spelling(value: object) -> str | None:
    """How a non-finite number would be *named* in a finding, or ``None`` when the
    value is finite — or is not a number at all, which is the decoder's defect and
    not this one's."""
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return None
    f = float(value)
    if math.isnan(f):
        return "NaN"
    if f == math.inf:
        return "Infinity"
    if f == -math.inf:
        return "-Infinity"
    return None


def _annotation_value_subjects(declared: list[Obj]) -> list[tuple[str, object]]:
    """Every VALUE-axis number an annotation carries, each with the subject that
    names it in a finding.

    The ordinal is per CASE, matching the ``<n>`` in the lowering's mark id, so a
    finding names the mark the picture would have drawn — and it is counted over
    ALL of the case's members rather than over the surviving ones: a defect is
    something to repair, not a member to renumber around, and a fix must not
    silently move its neighbours' identities. A band's two ends carry their own
    subjects so a pair with one bad end names that end.
    """
    out: list[tuple[str, object]] = []
    for i, ann in enumerate(a for a in declared if a.tag == "ReferenceLine"):
        out.append((f"reference line {i}", ann.fields.get("value")))
    for i, ann in enumerate(a for a in declared if a.tag == "RangeBand"):
        rng = ann.fields.get("range")
        if isinstance(rng, Obj) and rng.tag == "ValueRange":
            out.append((f"range band {i} (from)", rng.fields.get("from")))
            out.append((f"range band {i} (to)", rng.fields.get("to")))
    return out


def _check_chart_annotations(kind: Obj, path: str, findings: list[Finding]) -> None:
    """The §4l annotation family's grounding — FUARAN137-141.

    §4l rule 1's declared-not-sniffed posture made a refusal: an annotation
    addresses the axis in the axis's OWN form, and the language refuses a
    mismatch rather than coercing it, because a date read as a category grounds
    against no band and a category read as a date lands on the epoch.

    Two windows, and the difference is the whole design. FUARAN137 reads the
    SPEC's own literal, so it needs no data and is total over every source shape.
    FUARAN138/141's category arms need the ROWS, so they fire only where the rows
    are literally in the tree (a `Static` source) and stand down otherwise — the
    FUARAN086 posture: refuse only what is PROVABLY wrong.
    """
    raw = kind.fields.get("annotations")
    declared = [a for a in raw.items if isinstance(a, Obj)] if isinstance(raw, Arr) else []
    if not declared:
        return

    # FUARAN137 (Error) — a non-finite annotation value. It cannot arrive from the
    # wire (the canonical-float codec refuses it), so this is the AUTHORING path's
    # half: the damage is not local, because the value joins the axis domain and
    # takes every gridline, tick and mark to NaN with it.
    for subject, value in _annotation_value_subjects(declared):
        spelling = _non_finite_spelling(value)
        if spelling is not None:
            findings.append(
                Finding(
                    "FUARAN137",
                    f"{path}.annotations",
                    f"chart {subject} carries the value {spelling} — an annotation addresses a place on the "
                    "value axis, and NaN / Infinity names none; it would also enter the axis domain and take "
                    "every gridline, tick and mark to NaN with it. Give a finite value in the axis's own "
                    "units, or drop the annotation",
                )
            )

    # PIE IS SILENT for the address rules, matching the lowering, which
    # neutralises the whole annotation family there: the polar arm HAS no x axis,
    # so there is no axis form for an address to match or mismatch, and a code
    # that fired on one would report the absence of a space rather than a defect.
    chart_kind = kind.fields.get("kind")
    if chart_kind in ("Pie", "Donut") or chart_kind in MARK_KINDS or chart_kind in PROMOTED_KINDS:
        return

    # A continuous axis of dates, or of instants (Phase 3127): the first discards an
    # address's time of day and the second keeps it.
    temporal_x = kind.fields.get("xScale") in ("Temporal", "Instant")
    place_of = _try_parse_instant if kind.fields.get("xScale") == "Instant" else _try_parse_day
    # The x is a BAND axis on exactly the arms the lowering draws bands on: not
    # Scatter or Histogram, whose x is a continuous numeric measure, and not a temporal
    # declaration, whose x is a continuous calendar.
    band_x = not temporal_x and chart_kind not in ("Scatter", "Histogram")
    axis_form = "temporal" if temporal_x else ("band (category)" if band_x else "continuous numeric")

    static_keys = _static_x_keys(kind)

    def occurrences_of(key: str) -> int | None:
        """How many rows carry a category key — ``None`` when the window is open,
        which is the case the rules stand down on."""
        return None if static_keys is None else sum(1 for k in static_keys if k == key)

    def check_address(subject: str, at: Obj) -> None:
        """One x address, grounded and form-checked. Lifted out of the marker's own
        loop so a RANGE BAND's two ends go through the identical rule: an address
        is an address, and a second copy of three refusals is how two of them end
        up disagreeing about what "grounded" means."""
        if at.tag == "Category":
            key = at.fields.get("key")
            if not isinstance(key, str):
                return
            if not band_x:
                findings.append(_axis_mismatch(path, subject, "category", axis_form))
                return
            hits = occurrences_of(key)
            if hits is not None and hits != 1:
                # The two spellings are different repairs, which is why one
                # message would not do: a key that is ABSENT wants a different
                # key, and a key that appears TWICE wants the rows aggregated.
                detail = (
                    "which none of the rows carries — a band axis's domain IS the set of keys in its rows, so "
                    "a key outside that set names no band to draw at. Use a key the x column carries, or "
                    "declare xScale 'Temporal' and address a date"
                    if hits == 0
                    else f"which {hits} rows carry — an annotation is placed from the band's own extent, and a "
                    "duplicated key has two, so which one it lands on would depend on traversal order rather "
                    "than on the data. Aggregate the rows to one per key, or address a key that appears once"
                )
                findings.append(
                    Finding(
                        "FUARAN138",
                        f"{path}.annotations",
                        f"chart {subject} addresses the category '{key}', {detail}",
                    )
                )
        elif at.tag == "Date":
            iso = at.fields.get("iso")
            if not isinstance(iso, str):
                return
            # Both facts are reported when both hold: a date that does not parse
            # AND sits under a band axis has two separate repairs, and naming one
            # would leave the author fixing it twice.
            if place_of(iso) is None:
                findings.append(
                    Finding(
                        "FUARAN140",
                        f"{path}.annotations",
                        f"chart {subject} carries the date '{iso}', which is not a readable ISO-8601 day — a "
                        "temporal address enters the axis extent before the ticks are chosen, so an "
                        "unreadable one would be placed at 1970-01-01 and drag the whole axis back with it. "
                        "Give a canonical YYYY-MM-DD date naming a real calendar day",
                    )
                )
            if not temporal_x:
                findings.append(_axis_mismatch(path, subject, "date", axis_form))

    def address_text(at: Obj) -> str:
        key = at.fields.get("key")
        iso = at.fields.get("iso")
        return key if isinstance(key, str) else (iso if isinstance(iso, str) else "")

    def out_of_order(a: Obj, b: Obj) -> bool:
        """Whether a band's pair runs BACKWARDS, decided on the axis it addresses.

        AN UNGROUNDED END RAISES NO ORDERING FINDING: `check_address` has already
        said the key names no band, and an interval with one end nowhere has no
        order to be wrong about — reporting both would be two findings for one
        repair.
        """
        if a.tag == "Category" and b.tag == "Category" and band_x:
            ka, kb = address_text(a), address_text(b)
            if static_keys is None or occurrences_of(ka) != 1 or occurrences_of(kb) != 1:
                return False
            return static_keys.index(ka) > static_keys.index(kb)
        if a.tag == "Date" and b.tag == "Date" and temporal_x:
            da, db = place_of(address_text(a)), place_of(address_text(b))
            return da is not None and db is not None and da > db
        return False

    # FUARAN141 (Error) — the band pair's ORDER. A CATEGORY pair is ordered by the
    # ROWS, so it is decided only under the closed static window; a DATE pair is
    # ordered by the calendar and a VALUE pair by arithmetic, so both of those are
    # decidable wherever they appear.
    for i, ann in enumerate(a for a in declared if a.tag == "RangeBand"):
        rng = ann.fields.get("range")
        if not isinstance(rng, Obj):
            continue
        if rng.tag == "ValueRange":
            lo, hi = rng.fields.get("from"), rng.fields.get("to")
            if (
                isinstance(lo, (int, float))
                and isinstance(hi, (int, float))
                and _non_finite_spelling(lo) is None
                and _non_finite_spelling(hi) is None
                and float(lo) > float(hi)
            ):
                findings.append(_range_unordered(path, f"range band {i}", _num_text(lo), _num_text(hi)))
        elif rng.tag == "XRange":
            lo_at, hi_at = rng.fields.get("from"), rng.fields.get("to")
            if not (isinstance(lo_at, Obj) and isinstance(hi_at, Obj)):
                continue
            check_address(f"range band {i} (from)", lo_at)
            check_address(f"range band {i} (to)", hi_at)
            if out_of_order(lo_at, hi_at):
                findings.append(_range_unordered(path, f"range band {i}", address_text(lo_at), address_text(hi_at)))

    for i, ann in enumerate(a for a in declared if a.tag == "EventMarker"):
        at = ann.fields.get("at")
        if isinstance(at, Obj):
            check_address(f"event marker {i}", at)


def _static_x_keys(kind: Obj) -> list[str] | None:
    """The x labels the lowering will draw, when — and ONLY when — the rows are
    literally in the tree. A ``Ref``, a ``Query``, a ``State`` or a pipeline is an
    open window and the grounding stands down rather than guessing."""
    x_field = kind.fields.get("xField")
    rows = _static_rows(kind)
    return [_string_of(r, x_field) for r in rows] if rows is not None and isinstance(x_field, str) else None


def _static_rows(kind: Obj) -> list[dict[str, Value]] | None:
    """The chart's rows, where they are literally in the tree."""
    source = kind.fields.get("source")
    rows = source.fields.get("value") if isinstance(source, Obj) and source.tag == "Static" else None
    return [r.fields for r in rows.items if isinstance(r, Obj)] if isinstance(rows, Arr) else None


def _num_text(value: float) -> str:
    """A finite annotation end as a finding quotes it — the shortest round-tripping
    spelling, so ``200.0`` reads back as the ``200`` the author wrote."""
    f = float(value)
    return str(int(f)) if f.is_integer() else repr(f)


def _axis_mismatch(path: str, subject: str, address_form: str, axis_form: str) -> Finding:
    return Finding(
        "FUARAN139",
        f"{path}.annotations",
        f"chart {subject} carries a {address_form} address on a {axis_form} x axis — an annotation "
        "addresses the axis in the axis's own form, and the language refuses the mismatch rather than "
        "coercing it (a date read as a category grounds against no band; a category read as a date lands "
        "on 1970-01-01). Give the address in the axis's form, or change the axis",
    )


def _range_unordered(path: str, subject: str, from_text: str, to_text: str) -> Finding:
    return Finding(
        "FUARAN141",
        f"{path}.annotations",
        f"chart {subject} runs from '{from_text}' to '{to_text}', which is backwards on the axis it "
        "addresses — a band names an interval, and the ends are not interchangeable. Swap them; the "
        "language will not, because a pair written backwards is a mistake about the data and drawing the "
        "band you did not describe would carry it through to the reader",
    )


def _check_chart(node: Node, kind: Obj, path: str, findings: list[Finding]) -> None:
    """Schema-grounded ChartSpec validation (Phase 640, FUARAN086-089; Phase 882,
    FUARAN097).

    An ungrounded field reference is the LANGUAGE's defect to catch before
    lowering — a wrong field name otherwise lowers to a silently flat/empty
    chart. Grounding fires only where the schema is statically known: a
    `Binding.Transform` over an Embedded table with an EMPTY pipeline (a
    non-empty pipeline changes the column set; a Ref/Query/Static source is
    unknowable pre-emit and deliberately passes ungrounded — only refuse what
    is PROVABLY wrong)."""
    chart_kind = kind.fields.get("kind")
    y_fields_raw = kind.fields.get("yFields")
    y_fields = [y for y in y_fields_raw.items if isinstance(y, str)] if isinstance(y_fields_raw, Arr) else []
    # Phase 3126 — the series a chart states one by one are its series columns.
    stated = kind.fields.get("series")
    series = (
        [f for s in stated.items if isinstance(s, Obj) and isinstance(f := s.fields.get("field"), str)]
        if isinstance(stated, Arr)
        else y_fields
    )

    # FUARAN088 (Error) — pie needs exactly one series (the Phase 638 lowering
    # refuses multi-series geometry rather than truncating).
    if chart_kind in ("Pie", "Donut") and len(y_fields) != 1:
        findings.append(
            Finding(
                "FUARAN088",
                f"{path}.yFields",
                f"a {chart_kind} chart carries {len(y_fields)} series — a pie or a donut is drawn from exactly one "
                "(plot one share column, or switch kind)",
            )
        )

    # FUARAN089 (Warning) — `stacked` is dead intent outside Bar/Area.
    if kind.fields.get("stacked") is True and (
        chart_kind in MARK_KINDS
        or chart_kind in PROMOTED_KINDS
        or chart_kind in ("Line", "Scatter", "Pie", "Donut", "Histogram")
    ):
        findings.append(
            Finding(
                "FUARAN089",
                f"{path}.stacked",
                f"stacked is meaningless on a {chart_kind} chart — the lowering ignores the flag",
            )
        )

    # FUARAN137-141 (§4l) — the annotation family's own grounding. Run BEFORE the
    # FUARAN086/087 window below, which returns early on a source it cannot read:
    # the annotation rules have their own two windows and must not inherit that
    # one's exit.
    _check_chart_annotations(kind, path, findings)

    # FUARAN217 (Phase 3129) — a handle a reader could not drag, or whose value could not
    # be held, each for the first thing wrong with it.
    spec = chart_spec_of(chart_kind, kind.fields) if isinstance(chart_kind, str) else None
    for i in range(len(spec.handles) if spec is not None else 0):
        problem = handle_problem(cast(ChartSpec, spec), i)
        if problem is not None:
            at = f"{path}.handles[{i}]"
            findings.append(Finding("FUARAN217", at, f"chart '{node.id}' handles[{i}] {problem} (Phase 3129)"))

    # FUARAN218 (Phase 3130) — what a box plot, a range bar, a treemap, a flow diagram or a map
    # (Phase 3131) is given to draw: its columns, its regions, and its rows where they are in
    # the tree.
    def refuse_marks(at: str, problem: str) -> None:
        phase = 2656 if chart_kind in PROMOTED_KINDS else (3131 if chart_kind == "Choropleth" else 3130)
        findings.append(Finding("FUARAN218", at, f"chart '{node.id}' {problem} (Phase {phase})"))

    marks = spec if spec is not None and spec.kind in MARK_KINDS | PROMOTED_KINDS else None
    if marks is not None:
        if ends_on_time(marks) and marks.value_format is not None:
            refuse_marks(
                f"{path}.valueFormat",
                "declares valueFormat for ends that are dates, which the axis writes itself; drop valueFormat",
            )
        columns = mark_field_problem(marks)
        outlines = region_problem(marks) if marks.series is None else None
        promoted_spec = promoted_spec_problem(marks) if marks.series is None else None
        rows = _static_rows(kind)
        if columns is not None:
            refuse_marks(f"{path}.yFields", columns)
        elif outlines is not None:
            refuse_marks(f"{path}.regions", outlines)
        elif promoted_spec is not None:
            refuse_marks(f"{path}.{promoted_spec[0]}", promoted_spec[1])
        elif rows is not None:
            held = mark_rows_problem(marks, rows)
            if held is not None:
                refuse_marks(f"{path}.source", held)

    # FUARAN086/087 — grounding, only where the schema is statically known.
    source = kind.fields.get("source")
    if not (isinstance(source, Obj) and source.tag == "Transform"):
        return
    pipeline = source.fields.get("pipeline")
    if not isinstance(pipeline, Arr) or pipeline.items:
        return
    embedded = source.fields.get("source")
    if not isinstance(embedded, Obj) or "ref" in embedded.fields:
        return
    schema = embedded.fields.get("schema")
    if not isinstance(schema, Arr):
        return
    col_types: dict[str, str] = {}
    for entry in schema.items:
        if isinstance(entry, Obj):
            name = entry.fields.get("name")
            ty = entry.fields.get("type")
            if isinstance(name, str) and isinstance(ty, str):
                col_types[name] = ty

    def ground(field_name: str, require_numeric: bool) -> None:
        ty = col_types.get(field_name)
        if ty is None:
            findings.append(
                Finding(
                    "FUARAN086",
                    path,
                    f"chart field '{field_name}' names a column absent from the embedded schema",
                )
            )
        elif require_numeric and ty not in _NUMERIC_COLUMN_TYPES:
            findings.append(
                Finding(
                    "FUARAN087",
                    path,
                    f"chart field '{field_name}' is a '{ty}' column — the lowering reads non-numeric "
                    "cells as 0.0, a silently flat series",
                )
            )

    # FUARAN097 (Phase 882) — a temporal x-axis is a DECLARATION, and this is
    # where the language grounds it. A non-date column cannot parse as a date, so
    # every row's x would read as the epoch and the chart would draw every point
    # stacked on one date. Refused, never coerced; and refused only where the
    # schema is statically known (the window above), so an unknowable source
    # passes ungrounded — refuse only what is PROVABLY wrong.
    #
    # Pie is NOT excluded here even though the lowering neutralises the
    # declaration: a dead declaration on a pie is still a claim about the column,
    # and the reference raises it wherever the x field is grounded.
    temporal_x = kind.fields.get("xScale") in ("Temporal", "Instant")

    x_field = kind.fields.get("xField")
    if isinstance(x_field, str):
        x_type = col_types.get(x_field)
        if temporal_x and x_type is not None and x_type not in _DATED_COLUMN_TYPES:
            findings.append(
                Finding(
                    "FUARAN097",
                    path,
                    f"chart declares a temporal x-axis over field '{x_field}' of type '{x_type}' — a date axis "
                    "needs a date column, and every row's x would read as 1970-01-01; give the column type "
                    "'date' (canonical ISO-8601 YYYY-MM-DD cells), or drop xScale to plot the values as "
                    "categories (FUARAN097)",
                )
            )
        # FUARAN087's x arm is NARROWED by a temporal declaration: a temporal
        # Scatter reads its x as dates, so a date column there is correct rather
        # than "not numeric", and FUARAN097 above is the rule that governs it.
        # Without the narrowing a correctly-authored time-series scatter would
        # raise a mismatch about the very column it declared.
        # A bin starts at a number, whatever the chart declares its x to mean (Phase 3127).
        ground(
            x_field,
            require_numeric=chart_kind in ("Histogram", "CorrespondenceMap")
            or (chart_kind == "Scatter" and not temporal_x),
        )
    # yFields[0] is a Heatmap's categorical row field and the node a Sankey's flow goes to:
    # a name on both, grounded (FUARAN086) and not required to be a number (FUARAN087). A
    # range bar's ends on an axis of dates are dates (Phase 3130).
    dated = marks is not None and ends_on_time(marks)
    for i, yf in enumerate(series):
        ground(yf, require_numeric=not (dated or (chart_kind in ("Heatmap", "Sankey") and i == 0)))
        y_type = col_types.get(yf)
        if dated and y_type is not None and y_type not in _DATED_COLUMN_TYPES:
            refuse_marks(
                f"{path}.yFields",
                f"reads '{yf}' as dates, and that column holds {y_type}; name a date column, or drop yScale",
            )


# ── The declared-rule family (fuaran#864, FUARAN100 / FUARAN101) ─────────────
#
# `FormField.rule` declares the ACCEPTED SET where `FormFieldKind` names the
# CONTROL, so the two can disagree, and the two ways they disagree are both
# decidable from the field alone: a slot the control cannot honour, and a literal
# operand duplicating a bound the control already declares. Neither needs the
# tree, which is why they are here while FUARAN099 — the third rule of the same
# phase — is a declared abstention (see `validator-coverage.json`): that one asks
# whether ANYTHING IN THE TREE writes a state key, and this host has no
# tree-wide write-key projection to answer with.

_RULE_SLOTS: tuple[tuple[str, str], ...] = (
    ("format", "rule.format"),
    ("pattern", "rule.pattern"),
    ("minLength", "rule.minLength"),
    ("maxLength", "rule.maxLength"),
)

#: Controls that can honour `rule.format` (the `email` / `url` / `tel`
#: shorthands): a free-text single-line control and nothing else. `TextArea` is
#: excluded deliberately — the reference host's table, where a multi-line control
#: is not a place an email shorthand applies.
_HONOURS_FORMAT = frozenset({"Text"})

#: Controls that can honour the text bounds (`pattern` / `minLength` /
#: `maxLength`): the two that carry a string value.
_HONOURS_TEXT_BOUNDS = frozenset({"Text", "TextArea"})

#: Controls declaring their own numeric / temporal bounds, which a LITERAL
#: compare operand can duplicate (FUARAN101). `compare` itself is absent from the
#: unhonourable table on purpose: it compares the field's VALUE, which every
#: control has.
_BOUNDED_CONTROLS = frozenset({"RangedNumber", "Slider", "Range", "DateTime", "DateTimeRange"})

#: Which of a control's declared bounds each comparison operator duplicates.
#: `eq` / `neq` duplicate neither and are silent.
_DUPLICATED_BOUND: dict[str, str] = {"gt": "min", "gte": "min", "lt": "max", "lte": "max"}


def _check_field_rules(node: Node, kind: Obj, path: str, findings: list[Finding]) -> None:
    """FUARAN100 (Warning) — a rule slot the field's control cannot honour, so the
    constraint is carried and never applied (dead intent).

    FUARAN101 (Warning) — a compare against a LITERAL while the control already
    declares the equivalent bound: two sources for one bound, free to disagree,
    and nothing decides which wins.
    """
    fields = kind.fields.get("fields")
    if not isinstance(fields, Arr):
        return
    for i, item in enumerate(fields.items):
        if not isinstance(item, Obj):
            continue
        rule = item.fields.get("rule")
        if not isinstance(rule, Obj):
            continue
        field_id = item.fields.get("id")
        field_id_s = field_id if isinstance(field_id, str) else "?"
        control_obj = item.fields.get("kind")
        control = control_obj.tag if isinstance(control_obj, Obj) and control_obj.tag is not None else "?"
        rule_path = f"{path}.fields[{i}].rule"

        for slot, label in _RULE_SLOTS:
            if slot not in rule.fields:
                continue
            honoured = control in (_HONOURS_FORMAT if slot == "format" else _HONOURS_TEXT_BOUNDS)
            if not honoured:
                findings.append(
                    Finding(
                        "FUARAN100",
                        f"{rule_path}.{slot}",
                        f"form '{node.id}' field '{field_id_s}' declares {label} on a {control} control, "
                        "which cannot honour it — the constraint is carried and never applied (dead "
                        "intent); move the rule to a text control, or drop the slot. If a host you "
                        "target DOES honour it, this warning is expected and can be ignored",
                    )
                )

        compare = rule.fields.get("compare")
        if not isinstance(compare, Obj):
            continue
        against = compare.fields.get("against")
        # Only a LITERAL operand can duplicate a static bound — a `State` read is
        # a value that changes, which is what the rule slot is for.
        if not (isinstance(against, Obj) and against.tag == "Static"):
            continue
        if control not in _BOUNDED_CONTROLS:
            continue
        op = compare.fields.get("op")
        bound = _DUPLICATED_BOUND.get(op) if isinstance(op, str) else None
        if bound is None or bound not in (control_obj.fields if isinstance(control_obj, Obj) else {}):
            continue
        findings.append(
            Finding(
                "FUARAN101",
                f"{rule_path}.compare",
                f"form '{node.id}' field '{field_id_s}' compares against a LITERAL while its control "
                f"already declares {control}.{bound} — two sources for one bound, free to disagree, and "
                "nothing decides which wins; drop the compare and keep the control's bound, or make the "
                'operand read something that changes ({"$type":"State","key":"<sibling field id>"}), '
                "which is what the rule slot is for",
            )
        )


# ── FUARAN069 — the inert-control rule (Phase 426 write-back doctrine) ───────

_WRITABLE_BINDING_TAGS = frozenset({"State", "Local", "Filter"})


def _is_write_back_target(value: Value) -> bool:
    """Is this binding a slot the write-back default can write *to*?

    `State`, `Local` and `Filter` are. A `Filter` is writable whether or not it
    carries a `defaultValue`: the renderer writes the change to the filter store
    for any `Filter` binding (WIRE_FORMAT, Phase 426; Phase 1801). Everything else
    — `Static`, `Query`, `Computed`, `Transform`, `Selection` — is a read.

    Mirrors the reference host's `isWriteBackTarget`; the wire shape is the same
    discriminated union, so the same cases decide it.
    """
    return isinstance(value, Obj) and value.tag in _WRITABLE_BINDING_TAGS


def _inert(kind: Obj, handler: str, slot: str) -> bool:
    """No handler and no writable slot: nothing can carry the interaction.

    An omitted handler is the DECLARATIVE shape, not an error — the write-back
    default is supposed to carry it. The defect is omitting the handler *and*
    pointing the value at something unwritable, which leaves the control looking
    interactive and doing nothing.
    """
    return handler not in kind.fields and not _is_write_back_target(kind.fields.get(slot))


def _check_inert_control(node: Node, kind: Obj, path: str, findings: list[Finding]) -> None:
    """FUARAN069 (Warning) — an interactive control that cannot act.

    Reported per control kind with a short descriptor, matching the reference
    host's sites: Tabs, Disclosure, Modal, Select and Form fields.
    """

    def report(control: str) -> None:
        findings.append(
            Finding(
                "FUARAN069",
                path,
                f"{control} on '{node.id}' has no event handler and no writable value binding "
                f"— bind its value to $state.<key> or $filters.<name>, or supply the handler",
            )
        )

    tag = kind.tag
    if tag == "Tabs":
        # The tag overlay is a second way to be live: `activeTag` over a
        # populated `tabTags` carries the selection when `activeIndex` does not.
        tag_live = "onSelectTag" in kind.fields or (
            "tabTags" in kind.fields and _is_write_back_target(kind.fields.get("activeTag"))
        )
        if _inert(kind, "onSelect", "activeIndex") and not tag_live:
            report("Tabs")
    elif tag == "Disclosure":
        if _inert(kind, "onToggle", "open"):
            report("Disclosure")
    elif tag == "Modal":
        # Only a DISMISSABLE modal is defective: one that cannot be dismissed by
        # design is not inert, it is modal.
        if kind.fields.get("dismissable") is True and _inert(kind, "onDismiss", "open"):
            report("Modal")
    elif tag == "Select":
        if kind.fields.get("multiple") is True:
            if _inert(kind, "onChangeMulti", "values"):
                report("Select(multiple)")
        elif _inert(kind, "onChange", "value"):
            report("Select")
    elif tag == "Form":
        fields = kind.fields.get("fields")
        if isinstance(fields, Arr):
            for item in fields.items:
                if isinstance(item, Obj):
                    field_kind = item.fields.get("kind")
                    field_id = item.fields.get("id")
                    if isinstance(field_kind, Obj) and _inert(field_kind, "onChange", "value"):
                        report(f"FormField({field_id if isinstance(field_id, str) else '?'})")


# ── FUARAN075 — the dangling-filter-reference rule (fuaran#1800) ─────────────
#
# A node DECLARES a filter edge on a name no ``Filters`` chip in the tree
# declares. Two shapes carry such an edge: a ``Query``'s ``dependsOn`` entry
# (fuaran#421), and a ``Transform`` / ``Expr`` param whose ``from`` is a
# ``Filter`` binding (fuaran#424 / #1534).
#
# It is an ERROR rather than a warning because nothing downstream of the tree
# can notice. An undeclared chip resolves to nothing exactly as an UNSET chip
# does, and the lenient "unset filter ⇒ no constraint" prune then drops the
# dependent pipeline step — so a resolver silently returns the UNFILTERED set
# for a document whose author asked for a filter. On the ``dependsOn`` arm it is
# sharper still: that list is an invalidation SUBSCRIPTION, so an undeclared
# name subscribes a consumer to a slot nothing can ever write. Neither shape is
# a codec defect; both documents are legal wire and round-trip byte-identically,
# which is why the corpus carries each arm as a PAIR differing in one thing —
# ``nodes/filters-param-source-{declared,undeclared}.json`` and
# ``nodes/filters-dependson-{declared,undeclared}.json``.
#
# Judged tree-wide, after the per-node walk, because "names a chip this tree
# declares" is only answerable once the whole tree has been seen: a consumer may
# precede its ``Filters`` sibling in document order.
#
# Attribution is by NEAREST ENCLOSING NODE, which is what the reference host's
# binding walk calls the edge's READER.
#
# Phase 1892 — the host-slicing re-run edge is not a filter reference. The page
# rule (Phase 862) and the window rule (Phase 1892) both have a host-slicing
# ``Query`` name the grid's own ``pageStateKey`` / ``windowStateKey`` in
# ``dependsOn``, so a ``dependsOn`` entry naming a key of the READING grid itself
# is exempt. A key belonging to any other grid is not.

_FILTER_EDGE_PARAM_TAGS = frozenset({"Transform", "Expr"})


def _envelope(node: Node) -> tuple[list[tuple[str, Node]], list[tuple[str, Node]]]:
    """The nodes ``node`` holds outside its kind, each with its path step: the envelope
    ``fallback``, which the document lists before the kind, and the ``state``
    alternatives, listed after it (WIRE_FORMAT 27.8.2). Every node of the document is
    judged (8.1), so a walk that reads a node's kind reads these as well."""
    before: list[tuple[str, Node]] = []
    after: list[tuple[str, Node]] = []
    for slot in slots(node):
        if slot.position in (Position.FALLBACK, Position.STATE_ARM):
            step = "".join(f".{part}" for part in slot.address)
            (before if slot.position is Position.FALLBACK else after).append((step, slot.node))
    return before, after


def _declared_filter_names(value: Value, out: set[str]) -> None:
    """Every chip name a ``Filters`` node in the tree declares."""
    if isinstance(value, Node):
        before, after = _envelope(value)
        for _, held in before + after:
            _declared_filter_names(held, out)
        if value.kind.tag == "Filters":
            items = value.kind.fields.get("items")
            if isinstance(items, Arr):
                for item in items.items:
                    if isinstance(item, Obj):
                        name = item.fields.get("name")
                        if isinstance(name, str):
                            out.add(name)
        _declared_filter_names(value.kind, out)
    elif isinstance(value, Arr):
        for item in value.items:
            _declared_filter_names(item, out)
    elif isinstance(value, Obj):
        for field_value in value.fields.values():
            _declared_filter_names(field_value, out)


def _grid_own_state_keys(value: Value, out: set[tuple[str, str]]) -> None:
    """Every ``(DataGrid node id, key)`` for the grid's own page and window keys."""
    if isinstance(value, Node):
        before, after = _envelope(value)
        for _, held in before + after:
            _grid_own_state_keys(held, out)
        if value.kind.tag == "DataGrid":
            for member in ("pageStateKey", "windowStateKey", "expandedStateKey"):
                key = value.kind.fields.get(member)
                if isinstance(key, str):
                    out.add((value.id, key))
        _grid_own_state_keys(value.kind, out)
    elif isinstance(value, Arr):
        for item in value.items:
            _grid_own_state_keys(item, out)
    elif isinstance(value, Obj):
        for field_value in value.fields.values():
            _grid_own_state_keys(field_value, out)


def _filter_edge_uses(value: Value, reader: str, path: str, out: list[tuple[str, str, str, bool]]) -> None:
    """Every declared filter edge as ``(reader node id, filter name, path, is a dependsOn entry)``."""
    if isinstance(value, Node):
        before, after = _envelope(value)
        for step, held in before:
            _filter_edge_uses(held, held.id, path + step, out)
        _filter_edge_uses(value.kind, value.id, f"{path}.kind", out)
        for step, held in after:
            _filter_edge_uses(held, held.id, path + step, out)
        return

    if isinstance(value, Arr):
        for i, item in enumerate(value.items):
            _filter_edge_uses(item, reader, f"{path}[{i}]", out)
        return

    if not isinstance(value, Obj):
        return

    if value.tag == "Query":
        depends_on = value.fields.get("dependsOn")
        if isinstance(depends_on, Arr):
            for i, name in enumerate(depends_on.items):
                if isinstance(name, str):
                    out.append((reader, name, f"{path}.dependsOn[{i}]", True))

    if value.tag in _FILTER_EDGE_PARAM_TAGS:
        params = value.fields.get("params")
        if isinstance(params, Arr):
            for i, param in enumerate(params.items):
                if not isinstance(param, Obj):
                    continue
                source = param.fields.get("from")
                # A param's ``Filter`` source is the DECLARED edge; a plain
                # ``Filter`` binding elsewhere is an ordinary value read (and a
                # chip's own self-read is a DECLARATION), so neither is judged.
                if isinstance(source, Obj) and source.tag == "Filter":
                    name = source.fields.get("name")
                    if isinstance(name, str):
                        out.append((reader, name, f"{path}.params[{i}].from", False))

    for key, field_value in value.fields.items():
        _filter_edge_uses(field_value, reader, f"{path}.{key}", out)


def _is_statically_hidden(node: Node) -> bool:
    vis = node.extras.get("visible")
    if vis is False or (isinstance(vis, Obj) and vis.tag == "Static" and vis.fields.get("value") is False):
        return True
    a11y = node.extras.get("accessibility")
    if isinstance(a11y, Obj):
        hid = a11y.fields.get("hidden")
        if hid is True or (isinstance(hid, Obj) and hid.tag == "Static" and hid.fields.get("value") is True):
            return True
    return False


def _check_main_landmarks(node: Node, path: str, findings: list[Finding]) -> None:
    """FUARAN199 (Error; Phase 3159 / D78) — at most one non-hidden ``Main`` box per scope, never nested."""
    scope_first_main: list[str | None] = [None]

    def walk(
        cur: Node,
        cur_path: str,
        first_main_ref: list[str | None],
        hidden_depth: int,
        active_main_id: str | None,
    ) -> None:
        self_hidden = _is_statically_hidden(cur)
        effectively_hidden = hidden_depth > 0 or self_hidden
        is_non_hidden_main = not effectively_hidden and cur.kind.tag == "Box" and cur.kind.fields.get("role") == "Main"
        if is_non_hidden_main:
            if active_main_id is not None:
                findings.append(
                    Finding(
                        "FUARAN199",
                        f"{cur_path}.kind.role",
                        f"node '{cur.id}' declares BoxRole.Main which is nested inside ancestor main landmark "
                        f"'{active_main_id}' — a document/mount scope may contain at most one statically non-hidden "
                        "main landmark and it must not nest inside another main landmark (Phase 3159)",
                    )
                )
            elif first_main_ref[0] is not None:
                findings.append(
                    Finding(
                        "FUARAN199",
                        f"{cur_path}.kind.role",
                        f"node '{cur.id}' declares BoxRole.Main which duplicates main landmark "
                        f"'{first_main_ref[0]}' — a document/mount scope may contain at most one statically non-hidden "
                        "main landmark and it must not nest inside another main landmark (Phase 3159)",
                    )
                )
            else:
                first_main_ref[0] = cur.id

        next_hidden = hidden_depth + (1 if self_hidden else 0)
        next_active_main = cur.id if is_non_hidden_main else active_main_id
        for slot in sorted(slots(cur), key=_document_order):
            child_path = cur_path + "".join(
                f"[{step}]" if isinstance(step, int) else f".{step}" for step in slot.address
            )
            if cur.kind.tag == "Mount" and slot.address[:2] == ("kind", "inputs"):
                # Mount (§4o) is a separate document/mount scope for its SlotArg inputs.
                walk(slot.node, child_path, [None], 0, None)
            else:
                walk(slot.node, child_path, first_main_ref, next_hidden, next_active_main)

    walk(node, path, scope_first_main, 0, None)


def _check_embed(node: Node, kind: Obj, path: str, findings: list[Finding]) -> None:
    """FUARAN200–FUARAN202 (Phase 3179 / D80) — Embed source shape, inline permissions, and safe srcDoc."""
    has_src = "src" in kind.fields and kind.fields["src"] is not None
    raw_doc = kind.fields.get("srcDoc")
    has_doc = raw_doc is not None
    if has_src == has_doc:
        findings.append(
            Finding(
                "FUARAN200",
                path,
                f"Embed '{node.id}' must specify either src or srcDoc, never both and never neither (D80).",
            )
        )
    if has_doc:
        perms = kind.fields.get("permissions")
        if isinstance(perms, Arr) and len(perms.items) > 0:
            findings.append(
                Finding(
                    "FUARAN201",
                    f"{path}.permissions",
                    f"Inline-document Embed '{node.id}' must leave permissions empty; srcDoc iframes always "
                    'render with sandbox="" (D80).',
                )
            )
        if isinstance(raw_doc, str):
            reason = find_src_doc_unsafe_reason(raw_doc)
            if reason is not None:
                findings.append(
                    Finding(
                        "FUARAN202",
                        f"{path}.srcDoc",
                        f"Inline-document Embed '{node.id}' srcDoc is unsafe: {reason} (D80).",
                    )
                )


def _check_box_theme_scope(node: Node, kind: Obj, path: str, findings: list[Finding]) -> None:
    """FUARAN203 (Phase 3179 / D80) — Box.themeScope key grammar (`^--fuaran-[a-z0-9-]+$`) and safe values."""
    scope = kind.fields.get("themeScope")
    if not isinstance(scope, Obj):
        return
    for key in sorted(scope.fields):
        val = scope.fields[key]
        if not is_fuaran_custom_property_name(key):
            findings.append(
                Finding(
                    "FUARAN203",
                    f"{path}.themeScope.{key}",
                    f"Box '{node.id}' themeScope key '{key}' must match '^--fuaran-[a-z0-9-]+$' (D80).",
                )
            )
        elif not isinstance(val, str) or not is_safe_theme_scope_value(val):
            findings.append(
                Finding(
                    "FUARAN203",
                    f"{path}.themeScope.{key}",
                    f"Box '{node.id}' themeScope entry '{key}' carries an empty or unsafe CSS value (D80).",
                )
            )


def _check_box_key_bindings(node: Node, kind: Obj, path: str, findings: list[Finding]) -> None:
    """FUARAN204 (Phase 3180 / D81) — no duplicate BoxKey entries across Box.keyBindings."""
    raw = kind.fields.get("keyBindings")
    if not isinstance(raw, Arr):
        return
    seen: dict[str, int] = {}
    for idx, item in enumerate(raw.items):
        if not isinstance(item, Obj):
            continue
        key = item.fields.get("key")
        if not isinstance(key, str):
            continue
        if key in seen:
            findings.append(
                Finding(
                    "FUARAN204",
                    f"{path}.keyBindings[{idx}].key",
                    f"Box '{node.id}' declares duplicate keyBinding for '{key}' "
                    f"(first declared at index {seen[key]}) (D81).",
                )
            )
        else:
            seen[key] = idx


def _is_finite_num(value: object) -> TypeGuard[int | float]:
    return not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(float(value))


def _check_sliders(node_id: str, kind: Obj, path: str, member: str, findings: list[Finding]) -> None:
    """FUARAN205 / FUARAN206 (Phase 3180 / D81) — Slider bounds & static-value range check."""
    items = kind.fields.get(member)
    if not isinstance(items, Arr):
        return
    for idx, item in enumerate(items.items):
        if not isinstance(item, Obj):
            continue
        fk = item.fields.get("kind")
        if not isinstance(fk, Obj) or fk.tag != "Slider":
            continue
        item_path = f"{path}.{member}[{idx}].kind"
        label = item.fields.get("id") if member == "fields" else item.fields.get("name")
        item_name = label if isinstance(label, str) else f"[{idx}]"
        mn = fk.fields.get("min")
        mx = fk.fields.get("max")
        bounds_ok = _is_finite_num(mn) and _is_finite_num(mx) and float(mn) < float(mx)
        if not bounds_ok:
            findings.append(
                Finding(
                    "FUARAN205",
                    item_path,
                    f"node '{node_id}' slider '{item_name}' declares invalid bounds min={mn!r}, max={mx!r} "
                    "(expected finite min < max) (D81).",
                )
            )
        if "step" in fk.fields:
            step = fk.fields.get("step")
            if not _is_finite_num(step) or float(step) <= 0.0:
                findings.append(
                    Finding(
                        "FUARAN205",
                        f"{item_path}.step",
                        f"node '{node_id}' slider '{item_name}' declares non-positive or non-finite "
                        f"step={step!r} (D81).",
                    )
                )
        val = fk.fields.get("value")
        if bounds_ok and isinstance(val, Obj) and val.tag == "Static":
            raw = val.fields.get("value")
            if _is_finite_num(raw) and (float(raw) < float(cast(float, mn)) or float(raw) > float(cast(float, mx))):
                findings.append(
                    Finding(
                        "FUARAN206",
                        f"{item_path}.value",
                        f"node '{node_id}' slider '{item_name}' static value {raw} lies outside [{mn}, {mx}] "
                        "and will clamp at render (D81).",
                    )
                )


def _check_tree_grid(node: Node, kind: Obj, path: str, findings: list[Finding]) -> None:
    """FUARAN226 (Phase 3340 / D117) — DataGrid hierarchical treegrid field invariants."""

    def emit(field: str, problem: str) -> None:
        findings.append(
            Finding(
                "FUARAN226",
                f"{path}.{field}",
                f"grid '{node.id}' declares invalid treegrid {field}: {problem} (Phase 3340, D117)",
            )
        )

    if "parentKeyField" in kind.fields and kind.fields["parentKeyField"] is not None:
        pk = kind.fields.get("parentKeyField")
        rk = kind.fields.get("rowKeyField")
        if not isinstance(pk, str) or pk.strip() == "":
            emit("parentKeyField", "parentKeyField must be a non-empty, non-whitespace field name")
        elif not isinstance(rk, str) or rk.strip() == "":
            emit("parentKeyField", "parentKeyField requires a non-empty rowKeyField")
        elif pk == rk:
            emit("parentKeyField", f"parentKeyField ('{pk}') must differ from rowKeyField")

    if "expandedStateKey" in kind.fields and kind.fields["expandedStateKey"] is not None:
        ek = kind.fields.get("expandedStateKey")
        if not isinstance(ek, str) or ek.strip() == "":
            emit("expandedStateKey", "expandedStateKey must be a non-empty, non-whitespace State key")
        elif ek.startswith("host."):
            emit("expandedStateKey", f"expandedStateKey ('{ek}') must not start with the reserved 'host.' prefix")


def _check_button_menu(node: Node, kind: Obj, path: str, findings: list[Finding]) -> None:
    """FUARAN227 (Phase 3341 / D118) — Button action menu invariants."""

    def emit(subpath: str, problem: str) -> None:
        findings.append(
            Finding(
                "FUARAN227",
                subpath,
                f"button '{node.id}' declares invalid action menu: {problem} (Phase 3341, D118)",
            )
        )

    has_onclick = "onClick" in kind.fields and kind.fields["onClick"] is not None
    raw_menu = kind.fields.get("menu")
    menu_items = raw_menu.items if isinstance(raw_menu, Arr) else []

    if not has_onclick and len(menu_items) == 0:
        emit(path, "button must declare either onClick or at least one menu item")

    if len(menu_items) > MAX_BUTTON_MENU_ITEMS:
        emit(
            f"{path}.menu",
            f"menu length {len(menu_items)} exceeds the maximum of {MAX_BUTTON_MENU_ITEMS} items (WIRE_FORMAT §21.13)",
        )

    for i, item in enumerate(menu_items):
        if not isinstance(item, Obj):
            continue
        item_label = item.fields.get("label")
        if isinstance(item_label, str) and item_label.strip() == "":
            emit(f"{path}.menu[{i}].label", f"menu[{i}].label must be a non-empty, non-whitespace string")
        elif isinstance(item_label, Obj) and item_label.tag == "Literal":
            txt = item_label.fields.get("text")
            if isinstance(txt, str) and txt.strip() == "":
                emit(f"{path}.menu[{i}].label", f"menu[{i}].label must be a non-empty, non-whitespace string")

        item_icon = item.fields.get("icon")
        if isinstance(item_icon, str) and item_icon.strip() == "":
            emit(f"{path}.menu[{i}].icon", f"menu[{i}].icon must be a non-empty, non-whitespace icon identifier")


def _check_split_panel(node: Node, kind: Obj, path: str, findings: list[Finding]) -> None:
    """FUARAN228 (Phase 3342 / D119) — interactive SplitPanel field invariants."""

    def emit(field: str, problem: str) -> None:
        findings.append(
            Finding(
                "FUARAN228",
                f"{path}.{field}",
                f"splitPanel '{node.id}' declares invalid {field}: {problem} (Phase 3342, D119)",
            )
        )

    for key_field in ("weightStateKey", "collapsedStateKey"):
        raw = kind.fields.get(key_field)
        if isinstance(raw, str):
            if raw.strip() == "":
                emit(key_field, f"{key_field} must be a non-empty state key")
            elif raw.startswith("host."):
                emit(key_field, f"{key_field} ('{raw}') must not start with the reserved 'host.' prefix")

    min_ok = True
    raw_min = kind.fields.get("minWeight")
    if raw_min is not None:
        if (
            not isinstance(raw_min, (int, float))
            or isinstance(raw_min, bool)
            or not math.isfinite(float(raw_min))
            or float(raw_min) < 0.05
            or float(raw_min) > 0.95
        ):
            emit("minWeight", "minWeight must be a finite number in [0.05, 0.95]")
            min_ok = False

    max_ok = True
    raw_max = kind.fields.get("maxWeight")
    if raw_max is not None:
        if (
            not isinstance(raw_max, (int, float))
            or isinstance(raw_max, bool)
            or not math.isfinite(float(raw_max))
            or float(raw_max) < 0.05
            or float(raw_max) > 0.95
        ):
            emit("maxWeight", "maxWeight must be a finite number in [0.05, 0.95]")
            max_ok = False

    if min_ok and max_ok:
        eff_min = float(raw_min) if isinstance(raw_min, (int, float)) and not isinstance(raw_min, bool) else 0.05
        eff_max = float(raw_max) if isinstance(raw_max, (int, float)) and not isinstance(raw_max, bool) else 0.95
        if eff_min > eff_max:
            emit("maxWeight", f"minWeight ({eff_min}) must not exceed maxWeight ({eff_max})")


def _check_filter_edges(node: Node, findings: list[Finding]) -> None:
    """FUARAN075 (Error) — a declared filter edge grounded in no chip."""
    declared: set[str] = set()
    _declared_filter_names(node, declared)

    grid_own: set[tuple[str, str]] = set()
    _grid_own_state_keys(node, grid_own)

    uses: list[tuple[str, str, str, bool]] = []
    _filter_edge_uses(node, node.id, "$", uses)

    for reader, name, path, depends_on in uses:
        if name not in declared and not (depends_on and (reader, name) in grid_own):
            findings.append(
                Finding(
                    "FUARAN075",
                    path,
                    f"'{reader}' declares a filter edge on '{name}' (dependsOn / Transform param "
                    f"source) but no Filters chip declares that name",
                )
            )
