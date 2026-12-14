"""Shared emission-grammar predicates for string-typed CSS, theme-scope, and srcDoc slots (D80)."""

from __future__ import annotations

import re

_ASCII_WHITESPACE_ONLY = re.compile(r"^\s*$")
_FUARAN_CUSTOM_PROP_RE = re.compile(r"^--fuaran-[a-z0-9-]+$")
_TAG_SPAN_RE = re.compile(r"<[^>]*>")
_EVENT_HANDLER_ATTR_RE = re.compile(r"(?:^|[\s/])on[a-zA-Z]+\s*=", re.IGNORECASE)
_SCRIPT_PROTOCOL_RE = re.compile(r"(?i)(javascript|vbscript)\s*:")
_SCRIPT_OPEN_RE = re.compile(r"(?i)<script(?=[\s/>]|$)")

_CSS_FORBIDDEN_CHARS = frozenset(";{}" + chr(92))
_CSS_FORBIDDEN_FUNCTIONS = ("url(", "expression(", "image-set(", "src(", "cross-fade(")

CSS_REFUSAL_VALUE = ""
CSS_REFUSAL_ATTRIBUTE = "data-fuaran-css-refused"


def _ascii_lower(text: str) -> str:
    return "".join(chr(ord(c) + 32) if "A" <= c <= "Z" else c for c in text)


def _has_balanced_brackets(value: str) -> bool:
    stack: list[str] = []
    for ch in value:
        if ch == "(":
            stack.append(")")
        elif ch == "[":
            stack.append("]")
        elif ch == "{":
            stack.append("}")
        elif ch in (")", "]", "}"):
            if not stack or stack.pop() != ch:
                return False
    return not stack


def is_safe_css_value(value: str) -> bool:
    """Is this string safe to concatenate into an HTML style attribute CSS declaration?"""
    if not value:
        return True
    for ch in value:
        if ch < " " or ch == "\x7f" or ch in _CSS_FORBIDDEN_CHARS:
            return False
    if "/*" in value:
        return False
    if not _has_balanced_brackets(value):
        return False
    squashed = _ascii_lower("".join(ch for ch in value if not ch.isspace()))
    return not any(fn in squashed for fn in _CSS_FORBIDDEN_FUNCTIONS)


def is_safe_style_content_value(value: str) -> bool:
    """Strict CSS value guard for raw `<style>` element bodies (`is_safe_css_value` without `<`/`>`)."""
    return is_safe_css_value(value) and "<" not in value and ">" not in value


def is_fuaran_custom_property_name(name: str) -> bool:
    """True when `name` matches `^--fuaran-[a-z0-9-]+$` (container themeScope token key grammar)."""
    return bool(_FUARAN_CUSTOM_PROP_RE.fullmatch(name))


def is_safe_theme_scope_value(value: str) -> bool:
    """True when `value` is non-whitespace and passes `is_safe_style_content_value`."""
    return not _ASCII_WHITESPACE_ONLY.match(value) and is_safe_style_content_value(value)


def find_src_doc_unsafe_reason(html: str) -> str | None:
    """Scan `Embed.srcDoc` HTML for `<script`, inline `on*=` attributes, or tag-interior script protocols."""
    if _SCRIPT_OPEN_RE.search(html):
        return "inline HTML must not contain <script> elements"
    for tag_match in _TAG_SPAN_RE.finditer(html):
        tag_text = tag_match.group(0)
        if _EVENT_HANDLER_ATTR_RE.search(tag_text):
            return "inline HTML must not contain inline on* event-handler attributes"
        if _SCRIPT_PROTOCOL_RE.search(tag_text):
            return "inline HTML must not contain javascript:/vbscript: protocol URIs"
    return None
