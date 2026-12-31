"""Deterministic GFM markdown → HTML renderer (Phase 292), stdlib only.

A faithful port of the F# reference renderer
(``Fuaran.UI.Renderer.Markdown.toHtml`` in ``Fuaran.UI.Renderer.Core``): the
output is byte-identical to the F# and TypeScript hosts, verified against the
shared corpus at ``../wire-format-fixtures/markdown/corpus.json``.

Targets the GFM spec (github.github.com/gfm) at the common-case bar. The three
buckets (see ``../fuaran-dotnet/docs/MARKDOWN.md``):

* IN  — CommonMark core + GFM tables / strikethrough / task lists / bare-URL
        autolinks.
* OUT — raw/inline HTML is escaped (no passthrough); math + Mermaid live as a
        ``Custom`` node / client-only pass (they would break byte-parity).
* DEFERRED — emoji / footnotes / heading anchors / sub-sup / definition lists /
        the full named-entity table render escaped-literal until added.

Escapes by construction (no raw-HTML passthrough; URLs through the scheme
floor); the result still passes through ``sanitize_markdown_html`` as defence in
depth.

**Destination policy (WIRE_FORMAT §14.1).** The scheme floor answers "is this
URL safe to have"; it does not answer "is this destination one the composition
declared". :func:`to_html_with_egress` consults an
:class:`~fuaran_ui.renderer.egress.EgressPolicy` for every link
(``EgressClass.HYPERLINK``) and image (``EgressClass.MEDIA``) destination, and a
refused one renders the inert ``about:blank#fuaran-egress-refused`` href plus a
``data-fuaran-egress-refused`` marker naming the class and the host — never the
path or the query, since the query string of a refused exfiltration attempt is
the payload itself.

:func:`to_html` SURVIVES AS THE PERMISSIVE CASE — ``to_html_with_egress`` under
``PERMISSIVE_EGRESS``, byte-for-byte. The corpus is a cross-host byte-parity
contract, so flipping the pure function's default would rewrite existing
fixtures in five hosts in one act, and a mass churn is exactly where a real
divergence hides; keeping it named also makes an unpolicied markdown render
greppable, which is the property the refusal shape exists to give.

THE SCHEME FLOOR'S OWN ANSWER IS UNCHANGED. A URL the floor rejects
(``javascript:``, an unknown scheme, a protocol-relative reference) still
renders the bare ``about:blank`` it has rendered since Phase 292, with **no**
marker — see :func:`_markdown_destination`.
"""

from __future__ import annotations

from bisect import bisect_left
from collections import defaultdict
from collections.abc import Mapping, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from typing import Literal

from ..limits import MAX_MARKDOWN_DEPTH
from .egress import (
    EGRESS_REFUSAL_URL,
    PERMISSIVE_EGRESS,
    Allowed,
    EgressClass,
    EgressPolicy,
    UnsafeUrl,
    check_destination,
    egress_refusal_marker,
)
from .sanitize import sanitize_markdown_html

# ── Fable/host-parity primitives ─────────────────────────────────────────────
# Explicit whitespace / digit classes (NOT str.isspace / str.isdigit) so F#,
# TS, and Python classify identically — their Unicode sets differ at the edges,
# which would be a parity hazard. This fixed ASCII set is the cross-host contract.


@dataclass(frozen=True)
class Citation:
    """Phase 2591 (WIRE_FORMAT §3.6.32): one figure a text cites, its label already a string."""

    name: str
    reference: str
    label: str | None = None


def _is_ws(c: str) -> bool:
    # space (32) + tab/LF/VT/FF/CR (9-13) — the cross-host whitespace set.
    n = ord(c)
    return c == " " or (9 <= n <= 13)


def _is_digit(c: str) -> bool:
    return "0" <= c <= "9"


def _is_ascii_punct(c: str) -> bool:
    return ("!" <= c <= "/") or (":" <= c <= "@") or ("[" <= c <= "`") or ("{" <= c <= "~")


# Match the F# escape set exactly: & < > " (and NOT ').
def _escape_html(s: str) -> str:
    if not s:
        return ""
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


# ── Entity decoding (common subset; the rest is DEFERRED) ────────────────────

_NAMED_ENTITIES = {
    "amp": "&",
    "lt": "<",
    "gt": ">",
    "quot": '"',
    "apos": "'",
    "nbsp": " ",
    "copy": "©",
    "reg": "®",
    "trade": "™",
    "hellip": "…",
    "mdash": "—",
    "ndash": "–",
    "lsquo": "‘",
    "rsquo": "’",
    "ldquo": "“",
    "rdquo": "”",
    "deg": "°",
    "plusmn": "±",
    "times": "×",
    "divide": "÷",
    "frac12": "½",
    "frac14": "¼",
    "frac34": "¾",
    "sup2": "²",
    "sup3": "³",
    "middot": "·",
    "bull": "•",
    "dagger": "†",
    "euro": "€",
    "pound": "£",
    "cent": "¢",
    "yen": "¥",
    "sect": "§",
    "para": "¶",
}


def _try_decode_entity(text: str, i: int) -> tuple[str, int] | None:
    """Decode an entity at ``text[i]`` (``&``). Returns ``(chars, next)`` or None."""
    semi = text.find(";", i, i + 36)
    if semi < 0 or semi == i + 1:
        return None
    body = text[i + 1 : semi]
    if body.startswith("#"):
        is_hex = len(body) > 1 and body[1] in "xX"
        digits = body[2:] if is_hex else body[1:]
        if digits == "":
            return None
        try:
            code = int(digits, 16 if is_hex else 10)
        except ValueError:
            return None
        cp = 0xFFFD if code == 0 or code > 0x10FFFF else code
        return (chr(cp), semi + 1)
    s = _NAMED_ENTITIES.get(body)
    return (s, semi + 1) if s is not None else None


# ── Inline AST ───────────────────────────────────────────────────────────────
# Tagged tuples: ("text", s) ("raw", s) ("emph", [..]) ("strong", [..])
# ("strike", [..]) ("soft",) ("hard",)


def _norm_label(s: str) -> str:
    """Trim, collapse internal whitespace, lowercase (CommonMark label match)."""
    out: list[str] = []
    in_ws = False
    for ch in s.strip():
        if _is_ws(ch):
            in_ws = True
        else:
            if in_ws:
                out.append(" ")
            in_ws = False
            out.append(ch.lower())
    return "".join(out)


@dataclass
class _InlineIndex:
    """O(N) pre-indexed punctuation & bracket tables for inline scanning."""

    bt_end: dict[int, int]
    runs_by_len: dict[int, list[int]]
    bracket_match: dict[int, int]
    gt_pos: list[int] | None
    dq_pos: list[int] | None
    sq_pos: list[int] | None
    next_non_ws: list[int] | None
    bare_stop: dict[int, tuple[int, bool]]


def _collect_char_positions(text: str, ch: str) -> list[int]:
    out: list[int] = []
    pos = text.find(ch)
    while pos >= 0:
        out.append(pos)
        pos = text.find(ch, pos + 1)
    return out


def _next_pos(positions: list[int], start: int) -> int:
    idx = bisect_left(positions, start)
    return positions[idx] if idx < len(positions) else -1


def _code_span_end_idx(bt_end: dict[int, int], runs_by_len: dict[int, list[int]], i: int) -> int:
    open_end = bt_end.get(i, -1)
    if open_end < 0:
        return -1
    open_len = open_end - i
    positions = runs_by_len.get(open_len)
    if not positions:
        return -1
    idx = bisect_left(positions, open_end)
    return bt_end[positions[idx]] if idx < len(positions) else -1


def _build_inline_index(text: str) -> _InlineIndex:
    n = len(text)
    bt_end: dict[int, int] = {}
    runs_by_len: dict[int, list[int]] = {}
    if "`" in text:
        k = text.find("`")
        while k >= 0:
            m = k + 1
            while m < n and text[m] == "`":
                m += 1
            bt_end[k] = m
            runs_by_len.setdefault(m - k, []).append(k)
            k = text.find("`", m)

    bracket_match: dict[int, int] = {}
    if "[" in text and "]" in text:
        open_stack: list[int] = []
        i = 0
        while i < n:
            c = text[i]
            if c == "\\" and i + 1 < n:
                i += 2
            elif c == "`":
                ce = _code_span_end_idx(bt_end, runs_by_len, i)
                i = ce if ce >= 0 else i + 1
            elif c == "[":
                open_stack.append(i)
                i += 1
            elif c == "]":
                if open_stack:
                    bracket_match[open_stack.pop()] = i
                i += 1
            else:
                i += 1

    nnw: list[int] | None = None
    bare_stop: dict[int, tuple[int, bool]] = {}
    if bracket_match and "(" in text:
        start_after_paren = [close + 2 for close in bracket_match.values() if close + 1 < n and text[close + 1] == "("]
        if start_after_paren:
            nnw = [n] * (n + 1)
            cur = n
            for k in range(n - 1, -1, -1):
                if text[k] not in " \t\n":
                    cur = k
                nnw[k] = cur
            url_starts = {nnw[s] for s in start_after_paren if nnw[s] < n and text[nnw[s]] != "<"}
            if url_starts:
                depth = 0
                buckets: defaultdict[int, list[int]] = defaultdict(list)
                p = 0
                while p < n:
                    c = text[p]
                    if p in url_starts:
                        buckets[depth].append(p)
                    if c in " \t\n":
                        if buckets:
                            for u_list in buckets.values():
                                for u0 in u_list:
                                    bare_stop[u0] = (p, True)
                            buckets.clear()
                        depth = 0
                        p += 1
                    elif c == "\\":
                        if p + 1 < n and _is_ascii_punct(text[p + 1]):
                            p += 2
                        else:
                            p += 1
                    elif c == "(":
                        depth += 1
                        p += 1
                    elif c == ")":
                        closing = buckets.pop(depth, None)
                        if closing:
                            for u0 in closing:
                                bare_stop[u0] = (p, False)
                        if depth > 0:
                            depth -= 1
                        p += 1
                    else:
                        p += 1
                for u_list in buckets.values():
                    for u0 in u_list:
                        bare_stop[u0] = (n, False)

    return _InlineIndex(
        bt_end=bt_end,
        runs_by_len=runs_by_len,
        bracket_match=bracket_match,
        gt_pos=None,
        dq_pos=None,
        sq_pos=None,
        next_non_ws=nnw,
        bare_stop=bare_stop,
    )


def _find_char(idx: _InlineIndex, text: str, ch: str, start: int) -> int:
    if ch == ">":
        if idx.gt_pos is None:
            idx.gt_pos = _collect_char_positions(text, ">")
        return _next_pos(idx.gt_pos, start)
    if ch == '"':
        if idx.dq_pos is None:
            idx.dq_pos = _collect_char_positions(text, '"')
        return _next_pos(idx.dq_pos, start)
    if idx.sq_pos is None:
        idx.sq_pos = _collect_char_positions(text, "'")
    return _next_pos(idx.sq_pos, start)


def _scan_code_span(idx: _InlineIndex, text: str, i: int) -> tuple[tuple, int] | None:
    open_end = idx.bt_end.get(i, -1)
    if open_end < 0:
        return None
    open_len = open_end - i
    close_end = _code_span_end_idx(idx.bt_end, idx.runs_by_len, i)
    if close_end < 0:
        return None
    raw = text[open_end : close_end - open_len]
    collapsed = raw.replace("\r\n", " ").replace("\n", " ").replace("\r", " ")
    if len(collapsed) >= 2 and collapsed[0] == " " and collapsed[-1] == " " and collapsed.strip() != "":
        collapsed = collapsed[1:-1]
    return (("raw", "<code>" + _escape_html(collapsed) + "</code>"), close_end)


def _is_scheme_char(c: str) -> bool:
    return ("a" <= c <= "z") or ("A" <= c <= "Z") or ("0" <= c <= "9") or c in "+.-"


# ── Destination policy at the link / image seam ──────────────────────────────


def _markdown_destination(policy: EgressPolicy, cls: EgressClass, url: str) -> tuple[str, list[tuple[str, str]]]:
    """The ``href`` / ``src`` a markdown destination emits under ``policy``,
    plus the refusal markers to splice in as trailing attributes.

    Three verdict groups, and the middle one is a deliberate decision rather
    than an oversight:

    * ALLOWED — the normalised URL, no marker. Identical to what
      ``sanitize_url_or_blank`` returned before this seam existed, so a
      permissive render is byte-for-byte what it always was.
    * UNSAFE (the SCHEME FLOOR refused) — the bare ``about:blank``, no marker.
      The floor's answer is a different fact from a policy refusal: it says
      "this URL is not safe to render at all", it has said it in that exact
      spelling in every conformant host since Phase 292, and it is pinned by the
      shared ``sanitization/`` corpus. Re-spelling it here would churn that
      corpus inside a change about EGRESS — mixing two decisions into one set of
      bytes, which is where a genuine divergence hides.
    * REFUSED BY POLICY — the inert ``about:blank#fuaran-egress-refused`` plus a
      marker naming the class and, where there is one, the host. Never the path
      or the query.
    """
    verdict = check_destination(policy, cls, url)
    if isinstance(verdict, Allowed):
        return (verdict.url, [])
    if isinstance(verdict, UnsafeUrl):
        return ("about:blank", [])
    marker = egress_refusal_marker(verdict)
    return (EGRESS_REFUSAL_URL, [marker] if marker is not None else [])


def _egress_attrs(markers: list[tuple[str, str]]) -> str:
    """Render refusal markers as trailing HTML attributes.

    Emitted LAST on the element so an adopting host's diff against the
    pre-policy bytes is a pure suffix — every attribute that was there is still
    where it was.
    """
    return "".join(" " + k + '="' + _escape_html(v) + '"' for k, v in markers)


def _scan_autolink(idx: _InlineIndex, policy: EgressPolicy, text: str, i: int) -> tuple[tuple, int] | None:
    close = _find_char(idx, text, ">", i + 1)
    if close < 0:
        return None
    body = text[i + 1 : close]
    if body == "" or " " in body or "<" in body:
        return None
    colon = body.find(":")
    looks_uri = (
        2 <= colon <= 32
        and all(_is_scheme_char(ch) for ch in body[:colon])
        and (("a" <= body[0] <= "z") or ("A" <= body[0] <= "Z"))
    )
    looks_email = not looks_uri and "@" in body and ":" not in body and body.find("@") > 0
    if looks_uri:
        safe, markers = _markdown_destination(policy, EgressClass.HYPERLINK, body)
        return (
            (
                "raw",
                '<a href="' + _escape_html(safe) + '"' + _egress_attrs(markers) + ">" + _escape_html(body) + "</a>",
            ),
            close + 1,
        )
    if looks_email:
        # An email autolink has no URL of its own — the `mailto:` is the
        # renderer's, so the policy is asked about the destination the renderer
        # is about to emit. On acceptance the ORIGINAL bytes are emitted rather
        # than the normalised form, so a permissive render is unchanged to the
        # byte.
        verdict = check_destination(policy, EgressClass.HYPERLINK, "mailto:" + body)
        if isinstance(verdict, Allowed):
            return (("raw", '<a href="mailto:' + _escape_html(body) + '">' + _escape_html(body) + "</a>"), close + 1)
        marker = egress_refusal_marker(verdict)
        markers = [marker] if marker is not None else []
        return (
            (
                "raw",
                '<a href="'
                + _escape_html(EGRESS_REFUSAL_URL)
                + '"'
                + _egress_attrs(markers)
                + ">"
                + _escape_html(body)
                + "</a>",
            ),
            close + 1,
        )
    return None


def _scan_inline_destination(idx: _InlineIndex, text: str, start: int) -> tuple[str, str | None, int] | None:
    n = len(text)
    if start >= n:
        return None
    i = idx.next_non_ws[start] if idx.next_non_ws is not None else start
    if idx.next_non_ws is None:
        while i < n and text[i] in " \n\t":
            i += 1
    url = ""
    url_start = -1
    stop_idx = -1
    ok = True
    if i < n and text[i] == "<":
        close = _find_char(idx, text, ">", i + 1)
        if close < 0:
            ok = False
        else:
            url = text[i + 1 : close]
            i = close + 1
    else:
        stop_info = idx.bare_stop.get(i)
        if stop_info is None:
            return None
        stop_idx, _hit_ws = stop_info
        url_start = i
        i = stop_idx
    title: str | None = None
    if ok:
        j = idx.next_non_ws[i] if idx.next_non_ws is not None else i
        if idx.next_non_ws is None:
            while j < n and text[j] in " \t\n":
                j += 1
        if j < n and text[j] in "\"'":
            q = text[j]
            t_close = _find_char(idx, text, q, j + 1)
            if t_close >= 0:
                title = text[j + 1 : t_close]
                after_title = t_close + 1
                i = idx.next_non_ws[after_title] if idx.next_non_ws is not None else after_title
                if idx.next_non_ws is None:
                    while i < n and text[i] in " \t\n":
                        i += 1
    if not ok:
        return None
    if i < n and text[i] == ")":
        if url_start >= 0:
            # Decode backslash escapes only on accepted destinations.
            parts: list[str] = []
            k = url_start
            while k < stop_idx:
                c = text[k]
                if c == "\\" and k + 1 < n and _is_ascii_punct(text[k + 1]):
                    parts.append(text[k + 1])
                    k += 2
                else:
                    parts.append(c)
                    k += 1
            url = "".join(parts)
        return (url, title, i + 1)
    return None


def _match_bracket(idx: _InlineIndex, _text: str, open0: int) -> int:
    return idx.bracket_match.get(open0, -1)


def _render_inlines(nodes: list) -> str:
    out: list[str] = []
    stack: list[tuple[str, list | str]] = [("seq", nodes)]
    while stack:
        kind, payload = stack.pop()
        if kind == "lit":
            assert isinstance(payload, str)
            out.append(payload)
            continue
        assert isinstance(payload, list)
        # Push remaining items in reverse onto stack so order is preserved iteratively.
        for item in reversed(payload):
            tag = item[0]
            if tag == "text":
                stack.append(("lit", _escape_html(item[1])))
            elif tag == "raw":
                stack.append(("lit", item[1]))
            elif tag == "emph":
                stack.append(("lit", "</em>"))
                stack.append(("seq", item[1]))
                stack.append(("lit", "<em>"))
            elif tag == "strong":
                stack.append(("lit", "</strong>"))
                stack.append(("seq", item[1]))
                stack.append(("lit", "<strong>"))
            elif tag == "strike":
                stack.append(("lit", "</del>"))
                stack.append(("seq", item[1]))
                stack.append(("lit", "<del>"))
            elif tag == "soft":
                stack.append(("lit", "\n"))
            elif tag == "hard":
                stack.append(("lit", "<br />\n"))
    return "".join(out)


def _plain_text(nodes: list) -> str:
    out: list[str] = []
    stack: list[list] = [nodes]
    while stack:
        seq = stack.pop()
        for item in reversed(seq):
            tag = item[0]
            if tag == "text":
                stack.append([("_lit", item[1])])
            elif tag == "_lit":
                out.append(item[1])
            elif tag in ("emph", "strong", "strike"):
                stack.append(item[1])
            elif tag in ("soft", "hard"):
                out.append(" ")
    return "".join(out)


def _scan_bare_autolink(policy: EgressPolicy, text: str, i: int) -> tuple[tuple, int] | None:
    n = len(text)

    def starts(p: str) -> bool:
        return text[i : i + len(p)] == p

    if starts("https://"):
        pass
    elif starts("http://"):
        pass
    elif starts("www."):
        pass
    else:
        return None
    j = i
    while j < n and not _is_ws(text[j]) and text[j] != "<":
        j += 1
    while j > i and text[j - 1] in ".,;:!?)\"'":
        j -= 1
    if j <= i + 4:
        return None
    raw = text[i:j]
    href = "http://" + raw if raw.startswith("www.") else raw
    safe, markers = _markdown_destination(policy, EgressClass.HYPERLINK, href)
    return (
        ("raw", '<a href="' + _escape_html(safe) + '"' + _egress_attrs(markers) + ">" + _escape_html(raw) + "</a>"),
        j,
    )


def _cited_span(citation: Citation, title_attr: str, inner: str) -> str:
    """The span a cited figure draws, in the line of text. The reference stylesheet hides the
    label visually, so it reaches a screen reader without being printed in the sentence."""
    label = '<span class="fuaran-cited-label">' + _escape_html(citation.label) + " </span>" if citation.label else ""
    return (
        '<span class="fuaran-cited" data-fact="'
        + _escape_html(citation.reference)
        + '"'
        + title_attr
        + ">"
        + label
        + inner
        + "</span>"
    )


def _lookup_ref(refs: dict, max_ref_len: int, text: str, start: int, end: int) -> tuple | None:
    """CommonMark ref-label match bounded by max_ref_len so unmatched deep brackets run in O(1)."""
    if not refs:
        return None
    while start < end and _is_ws(text[start]):
        start += 1
    while end > start and _is_ws(text[end - 1]):
        end -= 1
    out: list[str] = []
    in_ws = False
    k = start
    while k < end:
        ch = text[k]
        if _is_ws(ch):
            in_ws = True
        else:
            if in_ws:
                out.append(" ")
                if len(out) > max_ref_len:
                    return None
                in_ws = False
            out.append(ch.lower())
            if len(out) > max_ref_len:
                return None
        k += 1
    return refs.get("".join(out))


def _tokenize(policy: EgressPolicy, citations: Sequence[Citation], refs: dict, text: str, depth: int = 0) -> list:
    idx = _build_inline_index(text)
    max_ref_len = max((len(k) for k in refs), default=0)
    toks: list = []
    n = len(text)
    i = 0
    pending: list[str] = []

    def flush() -> None:
        if pending:
            toks.append(("node", ("text", "".join(pending))))
            pending.clear()

    def prev_char() -> str:
        return " " if i == 0 else text[i - 1]

    def make_image(label_text: str, url: str, title_opt: str | None) -> None:
        flush()
        alt = _plain_text(_parse_inlines(policy, citations, refs, label_text, depth + 1))
        safe, markers = _markdown_destination(policy, EgressClass.MEDIA, url)
        title_attr = (' title="' + _escape_html(title_opt) + '"') if title_opt is not None else ""
        toks.append(
            (
                "node",
                (
                    "raw",
                    '<img src="'
                    + _escape_html(safe)
                    + '" alt="'
                    + _escape_html(alt)
                    + '"'
                    + title_attr
                    + _egress_attrs(markers)
                    + " />",
                ),
            )
        )

    def make_link(label_text: str, url: str, title_opt: str | None) -> None:
        flush()
        inner = _render_inlines(_parse_inlines(policy, citations, refs, label_text, depth + 1))
        title_attr = (' title="' + _escape_html(title_opt) + '"') if title_opt is not None else ""
        citation = next((c for c in citations if "cite:" + c.name == url), None)
        if citation is not None:
            toks.append(("node", ("raw", _cited_span(citation, title_attr, inner))))
            return
        safe, markers = _markdown_destination(policy, EgressClass.HYPERLINK, url)
        toks.append(
            (
                "node",
                (
                    "raw",
                    '<a href="' + _escape_html(safe) + '"' + title_attr + _egress_attrs(markers) + ">" + inner + "</a>",
                ),
            )
        )

    while i < n:
        c = text[i]
        if c == "\\" and i + 1 < n and text[i + 1] == "\n":
            flush()
            toks.append(("node", ("hard",)))
            i += 2
        elif c == "\\" and i + 1 < n and _is_ascii_punct(text[i + 1]):
            pending.append(text[i + 1])
            i += 2
        elif c == "`":
            cs = _scan_code_span(idx, text, i)
            if cs:
                flush()
                toks.append(("node", cs[0]))
                i = cs[1]
            else:
                pending.append(c)
                i += 1
        elif c == "&":
            ent = _try_decode_entity(text, i)
            if ent:
                pending.append(ent[0])
                i = ent[1]
            else:
                pending.append(c)
                i += 1
        elif c == "<" and depth < MAX_MARKDOWN_DEPTH:
            al = _scan_autolink(idx, policy, text, i)
            if al:
                flush()
                toks.append(("node", al[0]))
                i = al[1]
            else:
                pending.append(c)
                i += 1
        elif c == "!" and i + 1 < n and text[i + 1] == "[" and depth < MAX_MARKDOWN_DEPTH:
            close = _match_bracket(idx, text, i + 1)
            if close == -1:
                pending.append(c)
                i += 1
            else:
                label_start = i + 2
                if close + 1 < n and text[close + 1] == "(":
                    dest = _scan_inline_destination(idx, text, close + 2)
                    if dest:
                        make_image(text[label_start:close], dest[0], dest[1])
                        i = dest[2]
                    else:
                        pending.append(c)
                        i += 1
                elif not refs:
                    pending.append(c)
                    i += 1
                else:
                    ref_start, ref_end, consumed_to = label_start, close, close + 1
                    if close + 1 < n and text[close + 1] == "[":
                        r2 = _match_bracket(idx, text, close + 1)
                        if r2 > 0:
                            inner = text[close + 2 : r2]
                            if inner.strip() != "":
                                ref_start, ref_end = close + 2, r2
                            consumed_to = r2 + 1
                    found = _lookup_ref(refs, max_ref_len, text, ref_start, ref_end)
                    if found is not None:
                        make_image(text[label_start:close], found[0], found[1])
                        i = consumed_to
                    else:
                        pending.append(c)
                        i += 1
        elif c == "[" and depth < MAX_MARKDOWN_DEPTH:
            close = _match_bracket(idx, text, i)
            if close == -1:
                pending.append(c)
                i += 1
            else:
                label_start = i + 1
                if close + 1 < n and text[close + 1] == "(":
                    dest = _scan_inline_destination(idx, text, close + 2)
                    if dest:
                        make_link(text[label_start:close], dest[0], dest[1])
                        i = dest[2]
                    else:
                        pending.append(c)
                        i += 1
                elif not refs:
                    pending.append(c)
                    i += 1
                else:
                    ref_start, ref_end, consumed_to = label_start, close, close + 1
                    if close + 1 < n and text[close + 1] == "[":
                        r2 = _match_bracket(idx, text, close + 1)
                        if r2 > 0:
                            inner = text[close + 2 : r2]
                            if inner.strip() != "":
                                ref_start, ref_end = close + 2, r2
                            consumed_to = r2 + 1
                    found = _lookup_ref(refs, max_ref_len, text, ref_start, ref_end)
                    if found is not None:
                        make_link(text[label_start:close], found[0], found[1])
                        i = consumed_to
                    else:
                        pending.append(c)
                        i += 1
        elif c in "*_~":
            j = i
            while j < n and text[j] == c:
                j += 1
            run_len = j - i
            before = prev_char()
            after = text[j] if j < n else " "
            before_ws = _is_ws(before)
            after_ws = _is_ws(after)
            before_punct = _is_ascii_punct(before)
            after_punct = _is_ascii_punct(after)
            left_flank = (not after_ws) and ((not after_punct) or before_ws or before_punct)
            right_flank = (not before_ws) and ((not before_punct) or after_ws or after_punct)
            if c == "_":
                can_open = left_flank and ((not right_flank) or before_punct)
                can_close = right_flank and ((not left_flank) or after_punct)
            else:
                can_open = left_flank
                can_close = right_flank
            flush()
            if c == "~" and run_len != 2:
                toks.append(("node", ("text", c * run_len)))
            else:
                toks.append(
                    {
                        "kind": "delim",
                        "ch": c,
                        "count": run_len,
                        "canOpen": can_open,
                        "canClose": can_close,
                        "active": True,
                    }
                )
            i = j
        elif c == "\n":
            s = "".join(pending)
            trimmed_end = s.rstrip(" ")
            hard = len(s) - len(trimmed_end) >= 2
            pending.clear()
            pending.append(trimmed_end)
            flush()
            toks.append(("node", ("hard",) if hard else ("soft",)))
            i += 1
        elif c in "hw" and depth < MAX_MARKDOWN_DEPTH and (i == 0 or _is_ws(prev_char()) or prev_char() in "(*_~"):
            ba = _scan_bare_autolink(policy, text, i)
            if ba:
                flush()
                toks.append(("node", ba[0]))
                i = ba[1]
            else:
                pending.append(c)
                i += 1
        else:
            pending.append(c)
            i += 1

    flush()
    # Tag node tokens uniformly as tuples for the emphasis pass.
    return [({"kind": "node", "node": t[1]} if isinstance(t, tuple) else t) for t in toks]


def _process_emphasis(toks: list) -> list:
    if not toks:
        return []
    # Intrusive doubly-linked array (head -> tail), plus delimiter-only links for O(N).
    n_toks = len(toks)
    inline_arr: list[tuple | None] = [None] * n_toks
    delim_arr: list[dict | None] = [None] * n_toks
    prev_arr = [i - 1 for i in range(n_toks)]
    next_arr = [i + 1 if i + 1 < n_toks else -1 for i in range(n_toks)]
    d_prev = [-1] * n_toks
    d_next = [-1] * n_toks
    head = 0
    d_head = -1
    d_tail = -1
    for i, t in enumerate(toks):
        if t.get("kind") == "node":
            inline_arr[i] = t["node"]
        else:
            delim_arr[i] = t
            if d_head < 0:
                d_head = i
            if d_tail >= 0:
                d_next[d_tail] = i
                d_prev[i] = d_tail
            d_tail = i

    def unlink(idx: int) -> None:
        nonlocal head, d_head, d_tail
        p = prev_arr[idx]
        nx = next_arr[idx]
        if p >= 0:
            next_arr[p] = nx
        else:
            head = nx
        if nx >= 0:
            prev_arr[nx] = p
        if delim_arr[idx] is not None:
            dp = d_prev[idx]
            dn = d_next[idx]
            if dp >= 0:
                d_next[dp] = dn
            else:
                d_head = dn
            if dn >= 0:
                d_prev[dn] = dp
            else:
                d_tail = dp
            d_prev[idx] = -1
            d_next[idx] = -1

    # CommonMark 18-bucket openers_bottom keyed by (ch_idx * 6 + (count % 3) * 2 + can_open_bit).
    bottoms = [-1] * 18
    ch_map = {"*": 0, "_": 1, "~": 2}
    cur = d_head
    while cur >= 0:
        cd = delim_arr[cur]
        assert cd is not None
        if not (cd["canClose"] and cd["active"] and cd["count"] > 0):
            cur = d_next[cur]
            continue
        ch_idx = ch_map[cd["ch"]]
        bucket = ch_idx * 6 + (cd["count"] % 3) * 2 + (1 if cd["canOpen"] else 0)
        bottom = bottoms[bucket]
        o_idx = d_prev[cur]
        found = -1
        while o_idx >= 0 and o_idx != bottom:
            od = delim_arr[o_idx]
            if od is not None and od["ch"] == cd["ch"] and od["canOpen"] and od["active"] and od["count"] > 0:
                if (od["canClose"] or cd["canOpen"]) and cd["ch"] != "~":
                    sum_ok = (od["count"] + cd["count"]) % 3 != 0 or (od["count"] % 3 == 0 and cd["count"] % 3 == 0)
                else:
                    sum_ok = True
                if sum_ok:
                    found = o_idx
                    break
            o_idx = d_prev[o_idx]

        if found < 0:
            bottoms[bucket] = d_prev[cur]
            if not cd["canOpen"]:
                cd["active"] = False
                inline_arr[cur] = ("text", cd["ch"] * cd["count"])
                delim_arr[cur] = None
                dp = d_prev[cur]
                dn = d_next[cur]
                if dp >= 0:
                    d_next[dp] = dn
                else:
                    d_head = dn
                if dn >= 0:
                    d_prev[dn] = dp
                else:
                    d_tail = dp
                cur = dn
            else:
                cur = d_next[cur]
            continue

        od = delim_arr[found]
        assert od is not None
        if cd["ch"] == "~":
            use_count = 2
        elif od["count"] >= 2 and cd["count"] >= 2:
            use_count = 2
        else:
            use_count = 1
        inner: list = []
        scan = next_arr[found]
        while scan >= 0 and scan != cur:
            nxt = next_arr[scan]
            in_node = inline_arr[scan]
            in_del = delim_arr[scan]
            if in_node is not None:
                inner.append(in_node)
            elif in_del is not None and in_del["count"] > 0:
                inner.append(("text", in_del["ch"] * in_del["count"]))
            unlink(scan)
            scan = nxt
        if cd["ch"] == "~":
            wrapped: tuple = ("strike", inner)
        elif use_count == 2:
            wrapped = ("strong", inner)
        else:
            wrapped = ("emph", inner)
        wrap_idx = len(inline_arr)
        before_cur = prev_arr[cur]
        inline_arr.append(wrapped)
        delim_arr.append(None)
        prev_arr.append(before_cur)
        next_arr.append(cur)
        d_prev.append(-1)
        d_next.append(-1)
        if before_cur >= 0:
            next_arr[before_cur] = wrap_idx
        else:
            head = wrap_idx
        prev_arr[cur] = wrap_idx
        od["count"] -= use_count
        cd["count"] -= use_count
        if od["count"] <= 0:
            unlink(found)
        if cd["count"] <= 0:
            next_cur = d_next[cur]
            unlink(cur)
            cur = next_cur

    result: list = []
    p = head
    while p >= 0:
        in_node = inline_arr[p]
        in_del = delim_arr[p]
        if in_node is not None:
            result.append(in_node)
        elif in_del is not None and in_del["count"] > 0:
            result.append(("text", in_del["ch"] * in_del["count"]))
        p = next_arr[p]
    return result


def _parse_inlines(policy: EgressPolicy, citations: Sequence[Citation], refs: dict, text: str, depth: int = 0) -> list:
    return _process_emphasis(_tokenize(policy, citations, refs, text, depth))


def _render_inline(policy: EgressPolicy, citations: Sequence[Citation], refs: dict, text: str) -> str:
    return _render_inlines(_parse_inlines(policy, citations, refs, text, 0))


# ── Block parsing ─────────────────────────────────────────────────────────────


def _leading_indent(s: str) -> int:
    n = 0
    i = 0
    while i < len(s):
        if s[i] == " ":
            n += 1
            i += 1
        elif s[i] == "\t":
            n += 4 - (n % 4)
            i += 1
        else:
            break
    return n


def _is_blank(s: str) -> bool:
    return s.strip() == ""


def _is_thematic_break(line: str) -> bool:
    t = line.strip().replace(" ", "").replace("\t", "")
    return len(t) >= 3 and (all(c == "-" for c in t) or all(c == "*" for c in t) or all(c == "_" for c in t))


def _try_atx_heading(line: str) -> tuple[int, str] | None:
    if _leading_indent(line) >= 4:
        return None
    t = line.lstrip(" ")
    lvl = 0
    while lvl < len(t) and lvl < 7 and t[lvl] == "#":
        lvl += 1
    if lvl == 0 or lvl > 6:
        return None
    if lvl < len(t) and t[lvl] not in " \t":
        return None
    body = t[lvl:].strip()
    stripped = body.rstrip("#").rstrip(" \t")
    final = "" if body != "" and all(c == "#" for c in body) else stripped
    return (lvl, final)


def _parse_align_row(line: str) -> list[str] | None:
    trimmed = line.strip()
    if "-" not in trimmed:
        return None
    body = trimmed.strip("|")
    cells = [s.strip() for s in body.split("|")]
    if len(cells) == 0:
        return None
    aligns: list[str] = []
    for core in cells:
        if core == "":
            return None
        left = core.startswith(":")
        right = core.endswith(":")
        dashes = core.strip(":")
        if dashes == "" or not all(c == "-" for c in dashes):
            return None
        aligns.append("center" if (left and right) else "left" if left else "right" if right else "none")
    return aligns


def _split_table_row(line: str) -> list[str]:
    t = line.strip()
    body = t[1:] if t.startswith("|") else t
    body2 = body[:-1] if (body.endswith("|") and not body.endswith("\\|")) else body
    cells: list[str] = []
    buf: list[str] = []
    i = 0
    while i < len(body2):
        c = body2[i]
        if c == "\\" and i + 1 < len(body2) and body2[i + 1] == "|":
            buf.append("|")
            i += 2
        elif c == "|":
            cells.append("".join(buf).strip())
            buf = []
            i += 1
        else:
            buf.append(c)
            i += 1
    cells.append("".join(buf).strip())
    return cells


def _extract_ref_defs(lines: list[str]) -> tuple[dict, list[str]]:
    refs: dict = {}
    kept: list[str] = []
    for line in lines:
        t = line.strip()
        handled = False
        if t.startswith("[") and _leading_indent(line) < 4:
            close = t.find("]")
            if close > 1 and close + 1 < len(t) and t[close + 1] == ":":
                label = t[1:close]
                rest = t[close + 2 :].strip()
                if rest != "" and "]" not in label:
                    space_idx = _index_of_any(rest, " \t")
                    if space_idx < 0:
                        url, title_part = rest, ""
                    else:
                        url, title_part = rest[:space_idx], rest[space_idx:].strip()
                    url_clean = url[1:-1] if url.startswith("<") and url.endswith(">") else url
                    title = None
                    if len(title_part) >= 2 and title_part[0] in "\"'":
                        q = title_part[0]
                        tc = title_part.find(q, 1)
                        if tc > 0:
                            title = title_part[1:tc]
                    refs[_norm_label(label)] = (url_clean, title)
                    handled = True
        if not handled:
            kept.append(line)
    return refs, kept


def _index_of_any(s: str, chars: str) -> int:
    for i, ch in enumerate(s):
        if ch in chars:
            return i
    return -1


def _is_list_marker(s: str) -> bool:
    if s == "":
        return False
    if s[0] in "-*+" and len(s) >= 2 and s[1] in " \t":
        return True
    k = 0
    while k < len(s) and k < 9 and _is_digit(s[k]):
        k += 1
    return k > 0 and k + 1 < len(s) and s[k] in ".)" and s[k + 1] in " \t"


# Block tuples:
#  ("heading", level, text) ("paragraph", text) ("hr",)
#  ("fenced", lang, content) ("indented", content) ("blockquote", [blocks])
#  ("bullet", tight, [items]) ("ordered", start, tight, [items])
#  ("table", headers, aligns, rows)
# A list item is {"task": None|bool, "blocks": [blocks]}.


def _parse_blocks(lines: list[str], depth: int = 0) -> list:
    blocks: list = []
    n = len(lines)
    i = 0
    while i < n:
        line = lines[i]
        if _is_blank(line):
            i += 1
            continue
        if _is_thematic_break(line) and _try_atx_heading(line) is None:
            blocks.append(("hr",))
            i += 1
            continue
        atx = _try_atx_heading(line)
        if atx is not None:
            blocks.append(("heading", atx[0], atx[1]))
            i += 1
            continue
        indent = _leading_indent(line)
        trimmed_start = line.lstrip(" \t")
        if trimmed_start.startswith("```") or trimmed_start.startswith("~~~"):
            fence = "```" if trimmed_start.startswith("```") else "~~~"
            info = trimmed_start[3:].strip()
            lang = "" if info == "" else _split_ws(info)[0]
            content: list[str] = []
            j = i + 1
            closed = False
            while j < n and not closed:
                ln = lines[j]
                if ln.lstrip(" \t").startswith(fence) and ln.strip().rstrip(fence[0]) == "":
                    closed = True
                    j += 1
                else:
                    content.append(ln)
                    j += 1
            blocks.append(("fenced", lang, "\n".join(content)))
            i = j
        elif indent >= 4:
            content = []
            j = i
            while j < n and (_leading_indent(lines[j]) >= 4 or _is_blank(lines[j])):
                ln = lines[j]
                content.append("" if _is_blank(ln) else ln[min(4, len(ln)) :])
                j += 1
            while content and content[-1] == "":
                content.pop()
            blocks.append(("indented", "\n".join(content)))
            i = j
        elif trimmed_start.startswith(">") and depth < MAX_MARKDOWN_DEPTH:
            inner: list[str] = []
            j = i
            while j < n and lines[j].lstrip(" \t").startswith(">"):
                ln = lines[j].lstrip(" \t")[1:]
                inner.append(ln[1:] if ln.startswith(" ") else ln)
                j += 1
            blocks.append(("blockquote", _parse_blocks(inner, depth + 1)))
            i = j
        elif (
            "|" in line
            and i + 1 < n
            and (align_row := _parse_align_row(lines[i + 1])) is not None
            and len(align_row) == len(_split_table_row(line))
        ):
            headers = _split_table_row(line)
            aligns = align_row
            rows: list[list[str]] = []
            j = i + 2
            while j < n and not _is_blank(lines[j]) and "|" in lines[j]:
                rows.append(_split_table_row(lines[j]))
                j += 1
            blocks.append(("table", headers, aligns, rows))
            i = j
        elif _is_list_marker(trimmed_start) and depth < MAX_MARKDOWN_DEPTH:
            list_block, nxt = _parse_list(lines, i, depth)
            blocks.append(list_block)
            i = nxt
        else:
            para: list[str] = []
            j = i
            stop = False
            setext = 0
            while j < n and not stop:
                ln = lines[j]
                if _is_blank(ln):
                    stop = True
                elif (
                    j > i
                    and _leading_indent(ln) < 4
                    and ln.strip() != ""
                    and (all(c == "=" for c in ln.strip()) or all(c == "-" for c in ln.strip()))
                ):
                    setext = 1 if ln.strip()[0] == "=" else 2
                    stop = True
                    j += 1
                elif j > i and (
                    _is_thematic_break(ln)
                    or _try_atx_heading(ln) is not None
                    or (depth < MAX_MARKDOWN_DEPTH and ln.lstrip(" ").startswith(">"))
                    or (depth < MAX_MARKDOWN_DEPTH and _is_list_marker(ln.lstrip(" \t")))
                ):
                    stop = True
                else:
                    para.append(ln.lstrip(" \t"))
                    j += 1
            text = "\n".join(para).rstrip(" \t\n")
            if setext > 0 and text != "":
                blocks.append(("heading", setext, text))
            elif text != "":
                blocks.append(("paragraph", text))
            i = j
    return blocks


def _split_ws(s: str) -> list[str]:
    """Split on the first run of space/tab (mirrors F# Split([' ','\\t'])[0] usage)."""
    idx = _index_of_any(s, " \t")
    return [s] if idx < 0 else [s[:idx], s[idx + 1 :]]


def _parse_list(lines: list[str], start: int, depth: int):
    n = len(lines)
    first = lines[start].lstrip(" \t")
    ordered = _is_digit(first[0])
    start_num = 1
    if ordered:
        k = 0
        while k < len(first) and _is_digit(first[k]):
            k += 1
        try:
            start_num = int(first[:k])
        except ValueError:
            start_num = 1

    def marker_width(s: str) -> int:
        if not ordered:
            return 2
        k = 0
        while k < len(s) and _is_digit(s[k]):
            k += 1
        return k + 2

    items: list = []
    i = start
    tight = True
    saw_blank_between = False
    go = True
    while go and i < n:
        raw = lines[i]
        trimmed = raw.lstrip(" \t")
        base_indent = _leading_indent(raw)
        if _is_blank(raw):
            saw_blank_between = True
            i += 1
        elif _is_list_marker(trimmed) and (ordered == _is_digit(trimmed[0])) and base_indent < 4:
            if saw_blank_between and items:
                tight = False
            saw_blank_between = False
            content_offset = base_indent + marker_width(trimmed)
            mw = marker_width(trimmed)
            after_marker = trimmed[mw:] if len(trimmed) > mw else ""
            if after_marker.startswith("[ ]"):
                task: bool | None = False
                first_content = after_marker[3:].lstrip(" ")
            elif after_marker.startswith("[x]") or after_marker.startswith("[X]"):
                task = True
                first_content = after_marker[3:].lstrip(" ")
            else:
                task = None
                first_content = after_marker
            item_lines: list[str] = [first_content]
            i += 1
            in_item = True
            while in_item and i < n:
                ln = lines[i]
                if _is_blank(ln):
                    item_lines.append("")
                    i += 1
                elif _leading_indent(ln) >= content_offset:
                    item_lines.append(ln[min(content_offset, len(ln)) :])
                    i += 1
                elif _is_list_marker(ln.lstrip(" \t")) and _leading_indent(ln) < 4:
                    in_item = False
                elif _leading_indent(ln) > 0 and not _is_list_marker(ln.lstrip(" \t")):
                    item_lines.append(ln.strip())
                    i += 1
                else:
                    in_item = False
            while item_lines and item_lines[-1] == "":
                item_lines.pop()
                saw_blank_between = True
            if any(ln == "" for ln in item_lines):
                tight = False
            items.append({"task": task, "blocks": _parse_blocks(item_lines, depth + 1)})
        else:
            go = False

    block = ("ordered", start_num, tight, items) if ordered else ("bullet", tight, items)
    return block, i


# ── Block rendering ────────────────────────────────────────────────────────


def _align_attr(a: str) -> str:
    if a == "left":
        return ' align="left"'
    if a == "center":
        return ' align="center"'
    if a == "right":
        return ' align="right"'
    return ""


def _render_blocks(policy: EgressPolicy, citations: Sequence[Citation], refs: dict, blocks: list) -> str:
    return "".join(_render_block(policy, citations, refs, b) for b in blocks)


def _render_block(policy: EgressPolicy, citations: Sequence[Citation], refs: dict, b: tuple) -> str:
    tag = b[0]
    if tag == "hr":
        return "<hr />\n"
    if tag == "heading":
        lvl = b[1]
        return "<h" + str(lvl) + ">" + _render_inline(policy, citations, refs, b[2]) + "</h" + str(lvl) + ">\n"
    if tag == "paragraph":
        return "<p>" + _render_inline(policy, citations, refs, b[1]) + "</p>\n"
    if tag == "fenced":
        lang, content = b[1], b[2]
        cls = "" if lang == "" else ' class="language-' + _escape_html(lang) + '"'
        return "<pre><code" + cls + ">" + _escape_html(content) + "\n</code></pre>\n"
    if tag == "indented":
        return "<pre><code>" + _escape_html(b[1]) + "\n</code></pre>\n"
    if tag == "blockquote":
        return "<blockquote>\n" + _render_blocks(policy, citations, refs, b[1]) + "</blockquote>\n"
    if tag == "table":
        headers, aligns, rows = b[1], b[2], b[3]
        out: list[str] = ['<table class="fuaran-table"><thead><tr>']
        for idx, h in enumerate(headers):
            a = aligns[idx] if idx < len(aligns) else "none"
            out.append(
                '<th class="fuaran-table-header"'
                + _align_attr(a)
                + ">"
                + _render_inline(policy, citations, refs, h)
                + "</th>"
            )
        out.append("</tr></thead><tbody>")
        for row in rows:
            out.append('<tr class="fuaran-table-row">')
            for idx in range(len(headers)):
                cell = row[idx] if idx < len(row) else ""
                a = aligns[idx] if idx < len(aligns) else "none"
                out.append(
                    '<td class="fuaran-table-cell"'
                    + _align_attr(a)
                    + ">"
                    + _render_inline(policy, citations, refs, cell)
                    + "</td>"
                )
            out.append("</tr>")
        out.append("</tbody></table>\n")
        return "".join(out)
    if tag == "bullet":
        return "<ul>\n" + _render_items(policy, citations, refs, b[1], b[2]) + "</ul>\n"
    if tag == "ordered":
        start_num, tight, items = b[1], b[2], b[3]
        start_attr = "" if start_num == 1 else ' start="' + str(start_num) + '"'
        return "<ol" + start_attr + ">\n" + _render_items(policy, citations, refs, tight, items) + "</ol>\n"
    return ""


def _render_items(policy: EgressPolicy, citations: Sequence[Citation], refs: dict, tight: bool, items: list) -> str:
    out: list[str] = []
    for item in items:
        task = item["task"]
        if task is None:
            checkbox = ""
        elif task is False:
            checkbox = '<input class="fuaran-task-checkbox" disabled="" type="checkbox" /> '
        else:
            checkbox = '<input class="fuaran-task-checkbox" checked="" disabled="" type="checkbox" /> '
        li_class = ' class="fuaran-task-item"' if task is not None else ""
        if tight:
            inner_parts: list[str] = []
            for blk in item["blocks"]:
                if blk[0] == "paragraph":
                    inner_parts.append(_render_inline(policy, citations, refs, blk[1]))
                else:
                    inner_parts.append("\n" + _render_block(policy, citations, refs, blk))
            out.append("<li" + li_class + ">" + checkbox + "".join(inner_parts) + "</li>\n")
        else:
            out.append(
                "<li"
                + li_class
                + ">\n"
                + checkbox
                + _render_blocks(policy, citations, refs, item["blocks"])
                + "</li>\n"
            )
    return "".join(out)


# ── Streaming-tail stabilisation (WIRE_FORMAT §14.2, Phase 3349) ──────────────

MarkdownStreamingPolicy = Literal["Off", "Always"] | AbstractSet[str]


def is_markdown_streaming(policy: MarkdownStreamingPolicy, node_id: str) -> bool:
    """Whether ``node_id`` is currently open for streaming-tail stabilisation."""
    if policy == "Off":
        return False
    if policy == "Always":
        return True
    return node_id in policy


def mark_markdown_streaming(policy: MarkdownStreamingPolicy, node_id: str) -> MarkdownStreamingPolicy:
    """Mark ``node_id`` as having an open text stream (e.g. on ``AppendText``)."""
    if policy == "Always":
        return "Always"
    if policy == "Off":
        return frozenset({node_id})
    return frozenset(policy) | {node_id}


def close_markdown_stream(policy: MarkdownStreamingPolicy, node_id: str) -> MarkdownStreamingPolicy:
    """Close the text stream for ``node_id`` so subsequent renders settle verbatim."""
    if policy == "Off":
        return "Off"
    if policy == "Always":
        return "Always"
    remaining = frozenset(policy) - {node_id}
    return "Off" if not remaining else remaining


def track_streaming_op(policy: MarkdownStreamingPolicy, op: object) -> MarkdownStreamingPolicy:
    """Activate streaming-tail stabilisation for every node targeted by an in-flight
    ``AppendText`` op (including nested inside a ``Batch``). Supports decoded
    ``Obj`` ops (``.tag`` / ``.fields``) as well as dict-shaped wire ops.
    """
    current = policy
    tag = getattr(op, "tag", None)
    fields = getattr(op, "fields", None)
    if isinstance(tag, str) and isinstance(fields, Mapping):
        if tag == "AppendText":
            target = fields.get("target")
            if isinstance(target, str):
                return mark_markdown_streaming(current, target)
        elif tag == "Batch":
            ops_val = fields.get("ops")
            items = getattr(ops_val, "items", ops_val)
            if isinstance(items, Sequence) and not isinstance(items, (str, bytes)):
                for child in items:
                    current = track_streaming_op(current, child)
        return current
    if isinstance(op, Mapping):
        op_type = op.get("$type") or op.get("kind")
        if op_type == "AppendText":
            target = op.get("target")
            if isinstance(target, str):
                return mark_markdown_streaming(current, target)
        elif op_type == "Batch":
            ops_list = op.get("ops")
            if isinstance(ops_list, Sequence) and not isinstance(ops_list, (str, bytes)):
                for child in ops_list:
                    current = track_streaming_op(current, child)
    return current


@dataclass
class _StreamEmphEntry:
    ch: str
    count: int
    orig_count: int
    can_close: bool
    pos: int


@dataclass(frozen=True)
class _StreamBracketEntry:
    is_image: bool
    open_pos: int
    label_start: int


def _stream_line_indent(s: str, line_start: int, content_end: int) -> tuple[int, int]:
    indent = 0
    k = line_start
    while k < content_end and (s[k] == " " or s[k] == "\t"):
        indent += 4 if s[k] == "\t" else 1
        k += 1
    return indent, k


def _stream_trim_end_ws(s: str, start: int, end_idx: int) -> int:
    k = end_idx
    while k > start and (s[k - 1] == " " or s[k - 1] == "\t"):
        k -= 1
    return k


def _stream_try_fence_opener(s: str, first_non_ws: int, trimmed_end: int) -> tuple[str, int] | None:
    if first_non_ws >= trimmed_end:
        return None
    c = s[first_non_ws]
    if c != "`" and c != "~":
        return None
    j = first_non_ws
    while j < trimmed_end and s[j] == c:
        j += 1
    run_len = j - first_non_ws
    if run_len < 3:
        return None
    if c == "`":
        for k in range(j, trimmed_end):
            if s[k] == "`":
                return None
    return c, run_len


def _stream_is_fence_closer(s: str, first_non_ws: int, trimmed_end: int, fence_char: str, fence_len: int) -> bool:
    if trimmed_end - first_non_ws < fence_len:
        return False
    for k in range(first_non_ws, trimmed_end):
        if s[k] != fence_char:
            return False
    return True


def _stream_is_partial_fence_closer(
    s: str, first_non_ws: int, trimmed_end: int, fence_char: str, fence_len: int
) -> bool:
    count = trimmed_end - first_non_ws
    if count < 1 or count >= fence_len:
        return False
    for k in range(first_non_ws, trimmed_end):
        if s[k] != fence_char:
            return False
    return True


def _stream_is_complete_atx_heading(s: str, first_non_ws: int, trimmed_end: int) -> bool:
    j = first_non_ws
    while j < trimmed_end and s[j] == "#":
        j += 1
    lvl = j - first_non_ws
    return 1 <= lvl <= 6 and (j == trimmed_end or s[j] == " " or s[j] == "\t")


def _stream_is_complete_thematic_break(s: str, first_non_ws: int, trimmed_end: int) -> bool:
    if first_non_ws >= trimmed_end:
        return False
    c = s[first_non_ws]
    if c not in ("-", "*", "_"):
        return False
    count = 0
    for k in range(first_non_ws, trimmed_end):
        ch = s[k]
        if ch == c:
            count += 1
        elif ch != " " and ch != "\t":
            return False
    return count >= 3


def _stream_is_ambiguous_trailing_block_opener(s: str, first_non_ws: int, trimmed_end: int) -> bool:
    t_len = trimmed_end - first_non_ws
    if t_len <= 0:
        return False
    first = s[first_non_ws]
    if first == "#":
        if t_len > 6:
            return False
        for k in range(first_non_ws, trimmed_end):
            if s[k] != "#":
                return False
        return True
    if t_len == 1 and first in ("-", "*", "+", ">"):
        return True
    if t_len == 2 and ((first == "-" and s[first_non_ws + 1] == "-") or (first == "*" and s[first_non_ws + 1] == "*")):
        return True
    if _is_digit(first):
        last = s[trimmed_end - 1]
        if 2 <= t_len <= 10 and last in (".", ")"):
            for k in range(first_non_ws, trimmed_end - 1):
                if not _is_digit(s[k]):
                    return False
            return True
        return False
    if first == "`" or first == "~":
        if t_len == 1 or (t_len == 2 and s[first_non_ws + 1] == first):
            return True
        return _stream_try_fence_opener(s, first_non_ws, trimmed_end) is not None
    return False


def _stabilise_inline_tail(tail: str) -> str:
    n = len(tail)
    open_code_ticks = 0
    code_span_start = 0
    code_span_content_start = 0
    emph_stack: list[_StreamEmphEntry] = []
    bracket_stack: list[_StreamBracketEntry] = []
    unclosed_link: tuple[bool, int, int, int] | None = None
    trailing_bare_opener_start = -1
    trailing_lone_backslash = False
    i = 0

    while i < n:
        c = tail[i]
        if open_code_ticks > 0:
            if c == "`":
                j = i
                while j < n and tail[j] == "`":
                    j += 1
                run_len = j - i
                i = j
                if run_len == open_code_ticks:
                    open_code_ticks = 0
            else:
                i += 1
        elif c == "\\":
            if i + 1 < n and _is_ascii_punct(tail[i + 1]):
                i += 2
            elif i + 1 == n:
                trailing_lone_backslash = True
                i += 1
            else:
                i += 1
        elif c == "`":
            j = i
            while j < n and tail[j] == "`":
                j += 1
            open_code_ticks = j - i
            code_span_start = i
            code_span_content_start = j
            i = j
        elif c == "!" and i + 1 < n and tail[i + 1] == "[":
            bracket_stack.append(_StreamBracketEntry(True, i, i + 2))
            i += 2
        elif c == "[":
            bracket_stack.append(_StreamBracketEntry(False, i, i + 1))
            i += 1
        elif c == "]":
            if bracket_stack:
                b = bracket_stack.pop()
                if i + 1 < n and tail[i + 1] == "(":
                    j = i + 2
                    paren_depth = 1
                    while j < n and paren_depth > 0:
                        dc = tail[j]
                        if dc == "\\" and j + 1 < n and _is_ascii_punct(tail[j + 1]):
                            j += 2
                        elif dc == "(":
                            paren_depth += 1
                            j += 1
                        elif dc == ")":
                            paren_depth -= 1
                            j += 1
                        else:
                            j += 1
                    if paren_depth == 0:
                        while emph_stack and emph_stack[-1].pos >= b.open_pos:
                            emph_stack.pop()
                        i = j
                    else:
                        unclosed_link = (b.is_image, b.open_pos, b.label_start, i)
                        i = n
                else:
                    i += 1
            else:
                i += 1
        elif c == "*" or c == "_" or c == "~":
            run_start = i
            j = i
            while j < n and tail[j] == c:
                j += 1
            run_end = j
            orig_run_len = run_end - run_start
            before = tail[run_start - 1] if run_start > 0 else " "
            after = tail[run_end] if run_end < n else " "
            before_ws = _is_ws(before)
            after_ws = _is_ws(after)
            before_punct = _is_ascii_punct(before)
            after_punct = _is_ascii_punct(after)
            left_flank = (not after_ws) and ((not after_punct) or before_ws or before_punct)
            right_flank = (not before_ws) and ((not before_punct) or after_ws or after_punct)
            if c == "_":
                can_open = left_flank and ((not right_flank) or before_punct)
                can_close = right_flank and ((not left_flank) or after_punct)
            else:
                can_open = left_flank
                can_close = right_flank

            if c == "~":
                if orig_run_len == 2:
                    matched = False
                    if can_close:
                        for k in range(len(emph_stack) - 1, -1, -1):
                            if emph_stack[k].ch == "~":
                                del emph_stack[k:]
                                matched = True
                                break
                    if not matched:
                        if can_open:
                            emph_stack.append(_StreamEmphEntry("~", 2, 2, can_close, run_start))
                        elif run_end == n and (before_ws or before_punct):
                            trailing_bare_opener_start = run_start
                elif orig_run_len == 1 and run_end == n:
                    if right_flank:
                        for k in range(len(emph_stack) - 1, -1, -1):
                            if emph_stack[k].ch == "~":
                                del emph_stack[k + 1 :]
                                emph_stack[k].count = 1
                                break
                    elif before_ws or before_punct:
                        trailing_bare_opener_start = run_start
            else:
                rem = orig_run_len
                if can_close:
                    while rem > 0:
                        found = -1
                        for k in range(len(emph_stack) - 1, -1, -1):
                            opener = emph_stack[k]
                            if opener.ch == c:
                                if opener.can_close or can_open:
                                    sum_ok = (opener.orig_count + orig_run_len) % 3 != 0 or (
                                        opener.orig_count % 3 == 0 and orig_run_len % 3 == 0
                                    )
                                else:
                                    sum_ok = True
                                if sum_ok:
                                    found = k
                                    break
                        if found >= 0:
                            del emph_stack[found + 1 :]
                            opener = emph_stack[found]
                            use_count = min(rem, opener.count)
                            opener.count -= use_count
                            rem -= use_count
                            if opener.count == 0:
                                emph_stack.pop()
                        else:
                            break
                if rem > 0:
                    if can_open:
                        emph_stack.append(_StreamEmphEntry(c, rem, orig_run_len, can_close, run_start))
                    elif run_end == n and (not can_close) and (before_ws or before_punct) and rem <= 3:
                        trailing_bare_opener_start = run_start
            i = run_end
        else:
            i += 1

    if unclosed_link is not None:
        is_image, open_pos, label_start, close_bracket_pos = unclosed_link
        if is_image:
            while emph_stack and emph_stack[-1].pos >= open_pos:
                emph_stack.pop()
            base_tail = tail[:open_pos]
        else:
            for entry in emph_stack:
                if entry.pos > open_pos:
                    entry.pos -= 1
            base_tail = tail[:open_pos] + tail[label_start:close_bracket_pos]
    else:
        base_tail = tail

    closed_code_span = False
    if open_code_ticks > 0:
        if code_span_content_start == len(base_tail):
            base_tail = base_tail[:code_span_start]
        else:
            pad = " " if base_tail and base_tail[-1] == "`" else ""
            base_tail = base_tail + pad + ("`" * open_code_ticks)
            closed_code_span = True
    elif trailing_bare_opener_start >= 0:
        base_tail = base_tail[:trailing_bare_opener_start]

    if not emph_stack:
        return base_tail
    if closed_code_span:
        closers = "".join(e.ch * e.count for e in reversed(emph_stack))
        return base_tail + closers

    ws_start = len(base_tail)
    while ws_start > 0 and _is_ws(base_tail[ws_start - 1]):
        ws_start -= 1
    cut_end = ws_start
    keep_ws = True

    if trailing_lone_backslash and cut_end == len(base_tail) and cut_end > 0:
        cut_end -= 1
        keep_ws = False

    while emph_stack and emph_stack[-1].pos + emph_stack[-1].orig_count >= cut_end:
        popped = emph_stack.pop()
        cut_end = popped.pos
        keep_ws = False
        while cut_end > 0 and _is_ws(base_tail[cut_end - 1]):
            cut_end -= 1

    if not emph_stack:
        return base_tail[:cut_end] + base_tail[ws_start:] if keep_ws else base_tail[:cut_end]

    closers = "".join(e.ch * e.count for e in reversed(emph_stack))
    trailing_ws = base_tail[ws_start:] if keep_ws and ws_start < len(base_tail) else ""
    return base_tail[:cut_end] + closers + trailing_ws


def stabilise_streaming_tail(markdown: str, stream_open: bool) -> str:
    """Pure, regex-free, linear single-pass streaming-tail normaliser (WIRE_FORMAT §14.2).

    When ``stream_open`` is ``False``, returns ``markdown`` verbatim (settled identity law).
    When ``stream_open`` is ``True``, leaves all preceding closed blocks untouched, holds
    back ambiguous trailing block openers on the final incomplete line, and synthesises
    temporary closing delimiters on the active trailing block.
    """
    if not stream_open:
        return markdown
    if not markdown:
        return ""

    length = len(markdown)
    pos = 0
    active_block_start = 0
    in_fence = False
    fence_char = " "
    fence_len = 0
    last_line_start = 0
    last_line_has_newline = True
    last_line_indent = 0
    last_line_first_non_ws = 0
    last_line_trimmed_end = 0
    last_line_closed_fence = False

    while pos < length:
        line_start = pos
        line_end = pos
        while line_end < length and markdown[line_end] != "\n":
            line_end += 1
        has_newline = line_end < length
        content_end = line_end - 1 if line_end > line_start and markdown[line_end - 1] == "\r" else line_end
        indent, first_non_ws = _stream_line_indent(markdown, line_start, content_end)
        trimmed_end = _stream_trim_end_ws(markdown, first_non_ws, content_end)

        last_line_start = line_start
        last_line_has_newline = has_newline
        last_line_indent = indent
        last_line_first_non_ws = first_non_ws
        last_line_trimmed_end = trimmed_end
        last_line_closed_fence = False

        if in_fence:
            if indent < 4 and _stream_is_fence_closer(markdown, first_non_ws, trimmed_end, fence_char, fence_len):
                in_fence = False
                last_line_closed_fence = True
                active_block_start = line_end + 1 if has_newline else length
        elif first_non_ws == trimmed_end:
            if has_newline:
                active_block_start = line_end + 1
        elif indent < 4:
            opener = _stream_try_fence_opener(markdown, first_non_ws, trimmed_end)
            if opener is not None:
                if has_newline:
                    in_fence = True
                    fence_char, fence_len = opener
                    active_block_start = line_start
            elif has_newline and (
                _stream_is_complete_atx_heading(markdown, first_non_ws, trimmed_end)
                or _stream_is_complete_thematic_break(markdown, first_non_ws, trimmed_end)
            ):
                active_block_start = line_end + 1

        pos = line_end + 1 if has_newline else length

    if in_fence:
        closing_fence = fence_char * fence_len
        if (
            not last_line_has_newline
            and last_line_indent < 4
            and _stream_is_partial_fence_closer(
                markdown, last_line_first_non_ws, last_line_trimmed_end, fence_char, fence_len
            )
        ):
            return markdown[:last_line_start] + closing_fence
        return markdown + closing_fence if markdown[-1] == "\n" else markdown + "\n" + closing_fence

    hold_back_last_line = (
        not last_line_has_newline
        and not last_line_closed_fence
        and last_line_indent < 4
        and _stream_is_ambiguous_trailing_block_opener(markdown, last_line_first_non_ws, last_line_trimmed_end)
    )
    if hold_back_last_line and last_line_start == 0:
        return ""

    if hold_back_last_line:
        break_pos = last_line_start - 1
        effective_end = break_pos - 1 if break_pos > 0 and markdown[break_pos - 1] == "\r" else break_pos
    else:
        effective_end = length

    effective = markdown if effective_end == length else markdown[:effective_end]
    if active_block_start >= len(effective):
        return effective

    tail = effective[active_block_start:]
    first_nl = 0
    while first_nl < len(tail) and tail[first_nl] != "\n":
        first_nl += 1
    first_content_end = first_nl - 1 if first_nl > 0 and tail[first_nl - 1] == "\r" else first_nl
    tail_indent, _ = _stream_line_indent(tail, 0, first_content_end)
    if tail_indent >= 4:
        return effective

    stabilised = _stabilise_inline_tail(tail)
    return stabilised if active_block_start == 0 else effective[:active_block_start] + stabilised


# ── Public entry point ────────────────────────────────────────────────────────


def to_html_cited(policy: EgressPolicy, citations: Sequence[Citation], source: str) -> str:
    """Render GFM markdown ``source`` under a destination policy (§14.1), with the figures it
    cites (§3.6.32).

    Every link and image destination is checked against ``policy``: an allowed
    one emits the normalised URL exactly as before, and a refused one emits the
    inert ``about:blank#fuaran-egress-refused`` plus a trailing
    ``data-fuaran-egress-refused`` marker naming the class and the host.

    The policy is threaded as a parameter rather than held in module state —
    a module-level global would make the renderer non-reentrant, so two
    concurrent renders under different policies would decide each other's
    destinations.
    """
    if not source:
        return ""
    normalized = source.replace("\r\n", "\n").replace("\r", "\n")
    raw_lines = normalized.split("\n")
    refs, lines = _extract_ref_defs(raw_lines)
    blocks = _parse_blocks(lines)
    html = _render_blocks(policy, citations, refs, blocks)
    return sanitize_markdown_html(html)


def to_html_with_egress(policy: EgressPolicy, source: str) -> str:
    """:func:`to_html_cited` for a text that declares no citation: every link is a link."""
    return to_html_cited(policy, (), source)


def to_html(source: str) -> str:
    """Render GFM markdown ``source`` to deterministic, cross-host HTML.

    The PERMISSIVE case of :func:`to_html_with_egress`, byte-for-byte: every
    destination the scheme floor accepts is emitted as authored. This is the
    pure ``source -> html`` function the shared corpus has pinned since Phase
    292. A host rendering a DECODED (wire) tree wants
    :func:`to_html_with_egress` with its own policy — the emission cannot
    declare its own egress, so absent a host's declaration it should get none.
    """
    return to_html_with_egress(PERMISSIVE_EGRESS, source)
