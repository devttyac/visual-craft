#!/usr/bin/env python3
"""Deterministic V1 token, OKLCH WCAG 2.1, 3-tier Floor/Reflex/Finish, and external-waiver gate.

Exit codes:
  0  PASS (no unwaived Floor/Reflex failures or warnings; Finish advisories allowed)
  1  FAIL (unwaived Floor violation, unwaived Reflex failure, or invalid waiver/provenance)
  2  WARN_ESCALATE_V2 (unwaived Reflex heuristics requiring V2 visual review)
"""

from __future__ import annotations

import argparse
import collections.abc
import datetime as dt
import hashlib
import hmac
import html
import html.parser
import json
import math
import os
import re
import stat
import sys
import tempfile
import unicodedata
import zipfile
from pathlib import Path
from types import MappingProxyType
from typing import Any, Dict, List, Mapping, Optional, Set, Tuple

import yaml
from pptx import Presentation

try:
    from pptx.exc import PackageNotFoundError as _PptxPackageNotFoundError
    _PPTX_PARSE_EXCEPTIONS: Tuple[type[BaseException], ...] = (_PptxPackageNotFoundError,)
except ImportError:
    _PPTX_PARSE_EXCEPTIONS = ()

from visual_craft.vc_common import (
    _normalize_darwin_system_root,
    _open_regular_nofollow_bounded,
    _parse_strict_json,
    _strip_cf_and_tags,
    _validate_no_symlink_components_lstat,
    sanitize_untrusted_text,
    validate_no_symlink_path,
    validate_pptx_archive,
)

DEFAULT_REJECTED = Path(__file__).resolve().parent / "data" / "rejected-patterns.yaml"

# Maximum byte size for external --waivers JSON and external --brief files.
MAX_EXTERNAL_PROVENANCE_BYTES = 65536
MAX_WAIVER_JSON_DEPTH = 8
MAX_WAIVER_ENTRIES = 64
MIN_WAIVER_REASON_ASCII_LEN = 24
MIN_WAIVER_REASON_TOKENS = 4
MIN_WAIVER_UNIQUE_TOKEN_RATIO = 0.5
HOUSE_STYLE_WAIVER_THRESHOLD = 3

# Immutable 3-tier compliance taxonomy.
# "floor"  -> unwaivable, always exit 1
# "reflex" -> waivable strictly via validated external human provenance
# "finish" -> advisory only, never exit 1 (and excluded from WARN_ESCALATE_V2 exit 2)
RULE_TIER_MAP: Mapping[str, str] = MappingProxyType({
    # Floor (unwaivable)
    "active-html-svg-script-vector": "floor",
    "wcag-contrast-failure": "floor",
    "unauthorized-raw-style-token": "floor",
    "unauthorized-pptx-font": "floor",
    "rejected-pattern-match": "floor",
    "anti-fake-metrics": "floor",
    "anti-fake-testimonials": "floor",
    "anti-fake-logo-bars": "floor",
    "anti-memory-hex-brand-colors": "floor",
    "legacy-navy-crimson-shell": "floor",
    "placeholder-lorem-ipsum": "floor",
    "css-transition-all": "floor",
    "css-layout-animation": "floor",
    "css-missing-reduced-motion": "floor",
    "css-overflow-x-hidden": "floor",
    "css-image-grid-missing-minmax": "floor",
    "invalid-waiver": "floor",
    # Reflex (waivable with valid external human provenance)
    "ungrounded-default-font": "reflex",
    "ungrounded-purple-gradient": "reflex",
    "ungrounded-3col-card-grid": "reflex",
    "ungrounded-glassmorphism-blur": "reflex",
    # Finish (advisory only — enterprise dashboard rules live here, never Floor)
    "enterprise-compact-uppercase": "finish",
    "enterprise-copy-over-450-words": "finish",
    "finish-advisory": "finish",
})

# Configured human approver allowlist via VISUAL_CRAFT_HUMAN_APPROVERS env var (never read from workspace/temp/cwd).
# Defaults to empty frozenset (fail-closed) when unset.
def get_allowed_human_approvers() -> frozenset[str]:
    raw = os.environ.get("VISUAL_CRAFT_HUMAN_APPROVERS", "").strip()
    if not raw:
        return frozenset()
    result = set()
    for part in raw.split(","):
        norm = " ".join(part.strip().lower().split())
        if norm and norm not in DISALLOWED_AGENT_APPROVERS:
            result.add(norm)
    return frozenset(result)


ALLOWED_HUMAN_APPROVERS: frozenset[str] = frozenset()

# Defense-in-depth agent/model identifiers that can never self-approve waivers.
DISALLOWED_AGENT_APPROVERS: frozenset[str] = frozenset({
    "creative-director",
    "visual-craft",
    "visual-verifier",
    "coding-agent",
    "implementation-agent",
    "claude",
    "gpt",
    "gemini",
    "codex",
    "assistant",
    "agent",
    "llm",
    "bot",
    "self",
    "auto",
})

EXCLUDED_PROVENANCE_DIR_NAMES: frozenset[str] = frozenset({
    ".visual-craft-scratch",
    "scratch",
    "build",
    "dist",
    "out",
    "output",
    "outputs",
    "artifact",
    "artifacts",
    "generated",
    "tmp",
    "temp",
    ".tmp",
    ".cache",
    "cache",
})

ALLOWED_WAIVER_TOP_KEYS: frozenset[str] = frozenset({
    "schema_version",
    "brief_sha256",
    "target_artifact_sha256",
    "approved_by",
    "issued_at",
    "waivers",
})

ALLOWED_WAIVER_ENTRY_KEYS: frozenset[str] = frozenset({
    "gate_id",
    "tier",
    "guard_evidence",
    "reason",
    "brief_sha256",
    "target_artifact_sha256",
    "approved_by",
})

GUARD_ALIASES: Mapping[str, str] = MappingProxyType({
    "has_root_tokens": "has_root_tokens",
    "root_tokens": "has_root_tokens",
    "root-tokens": "has_root_tokens",
    "has_reduced_motion": "has_reduced_motion",
    "reduced_motion": "has_reduced_motion",
    "prefers-reduced-motion": "has_reduced_motion",
    "has_focus_style": "has_focus_style",
    "focus_style": "has_focus_style",
    "focus-visible": "has_focus_style",
    "has_overflow_x_clip": "has_overflow_x_clip",
    "overflow_x_clip": "has_overflow_x_clip",
    "overflow-x-clip": "has_overflow_x_clip",
    "has_design_md": "has_design_md",
    "design_md": "has_design_md",
    "design-md": "has_design_md",
    "has_semantic_landmark": "has_semantic_landmark",
    "semantic_landmark": "has_semantic_landmark",
    "semantic-landmark": "has_semantic_landmark",
})

WAIVER_BOILERPLATE_PHRASES: Tuple[str, ...] = (
    "approved by default",
    "approved for now",
    "auto approved",
    "pre approved",
    "self approved",
    "looks good to me",
    "lgtm",
    "temporary waiver",
    "waived for convenience",
    "waive this rule",
    "waive all",
    "override requested",
    "override gate",
    "override floor",
    "bypass gate",
    "bypass floor",
    "ignore this warning",
    "ignore warning",
    "skip this check",
    "standard exception",
    "boilerplate reason",
    "placeholder reason",
    "none needed",
    "not applicable",
    "testing only",
    "test waiver",
    "because i said so",
    "fine for now",
    "acceptable as is",
    "needed for design",
    "design preference",
    "just this once",
    "fix later",
    "todo fix later",
    "per usual",
    "as requested",
    "no issue here",
    "false positive",
)

# Pre-NFKC strict ASCII validation regexes.
_SHA256_LOWER_RE = re.compile(r"^[0-9a-f]{64}\Z")
_ASCII_GATE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,79}\Z")
_ASCII_TIER_RE = re.compile(r"^[A-Za-z0-9_-]{1,32}\Z")
_ASCII_APPROVER_RE = re.compile(r"^[A-Za-z0-9 .,'_-]{1,80}\Z")
_ASCII_GUARD_RE = re.compile(r"^[A-Za-z0-9 ._:/-]{1,120}\Z")
_ASCII_ALNUM_TOKEN_RE = re.compile(r"[A-Za-z0-9]+")

HEX_RE = re.compile(r"#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})\b")
OKLCH_RE = re.compile(
    r"oklch\(\s*([0-9.]+%?)\s+([0-9.]+)\s+([0-9.]+)(?:deg)?(?:\s*/\s*([0-9.]+%?))?\s*\)",
    re.IGNORECASE,
)
RGB_RE = re.compile(r"rgba?\(\s*([0-9.]+)\s*[,\s]\s*([0-9.]+)\s*[,\s]\s*([0-9.]+)", re.IGNORECASE)
VAR_CALL_RE = re.compile(r"var\(\s*--[a-zA-Z0-9_-]+(?:\s*,\s*[^)]+)?\s*\)", re.IGNORECASE)
CSS_COMMENT_RE = re.compile(r"/\*.*?\*/", re.DOTALL)
STYLE_TAG_RE = re.compile(r"<style\b[^>]*>(.*?)</style>", re.IGNORECASE | re.DOTALL)
INLINE_STYLE_RE = re.compile(r'\bstyle\s*=\s*(?:"([^"]*)"|\'([^\']*)\')', re.IGNORECASE)
SVG_BLOCK_RE = re.compile(r"<svg\b[^>]*>.*?</svg>", re.IGNORECASE | re.DOTALL)
TOKEN_DEF_SELECTOR_RE = re.compile(r"^(?::root|html)?(?::root|\[data-theme(?:=[^\]]+)?\])$", re.IGNORECASE)
NESTED_AT_RULE_RE = re.compile(
    r"^@(?:media|supports|layer|container|scope|starting-style)\b", re.IGNORECASE
)
KEYFRAMES_AT_RULE_RE = re.compile(r"^@(?:-\w+-)?keyframes\b", re.IGNORECASE)
REDUCED_MOTION_RE = re.compile(r"prefers-reduced-motion", re.IGNORECASE)
FOCUS_SELECTOR_RE = re.compile(r":focus(?:-visible|-within)?\b", re.IGNORECASE)
CONTROL_WS_RE = re.compile(r"[\x00-\x20]+")
ACTIVE_URI_RE = re.compile(
    r"(?:(?:java|vb)script:|data:(?:text/html|image/svg\+xml))",
    re.IGNORECASE,
)
SRI_INTEGRITY_RE = re.compile(r"^sha(?:256|384|512)-[A-Za-z0-9+/=]{32,}$")
CSS_REMOTE_IMPORT_RE = re.compile(r"@import\b", re.IGNORECASE)
CSS_EXTERNAL_URL_RE = re.compile(
    r"url\(\s*['\"]?\s*(?:https?:|file:|//|data:image/svg\+xml|data:text/html)",
    re.IGNORECASE,
)
MAX_FINDINGS = 200

# Hardened YAML / DESIGN.md / regex limits and strict ISO-8601 issued_at.
MAX_YAML_FILE_BYTES = 262144  # 256 KiB
MAX_YAML_DEPTH = 8
MAX_YAML_NODES = 2048
MAX_REGEX_PATTERN_LEN = 256
_YAML_MERGE_TAG = "tag:yaml.org,2002:merge"
_ALLOWED_YAML_TAGS: frozenset[str] = frozenset({
    "tag:yaml.org,2002:str",
    "tag:yaml.org,2002:int",
    "tag:yaml.org,2002:float",
    "tag:yaml.org,2002:bool",
    "tag:yaml.org,2002:null",
    "tag:yaml.org,2002:seq",
    "tag:yaml.org,2002:map",
})
_DESIGN_HEX_RE = re.compile(r"^#(?:[0-9a-f]{3}|[0-9a-f]{6}|[0-9a-f]{8})\Z")
_DESIGN_OKLCH_RE = re.compile(
    r"^oklch\(\s*([+-]?(?:\d+(?:\.\d+)?|\.\d+))(%?)\s+"
    r"([+-]?(?:\d+(?:\.\d+)?|\.\d+))\s+"
    r"([+-]?(?:\d+(?:\.\d+)?|\.\d+))(?:deg)?"
    r"(?:\s*/\s*([+-]?(?:\d+(?:\.\d+)?|\.\d+))(%?))?\s*\)\Z",
    re.IGNORECASE,
)
_DESIGN_TOKEN_NAME_RE = re.compile(
    r"^(?:var\(\s*--[a-z0-9][a-z0-9_-]{0,63}\s*\)|(?:--)?[a-z][a-z0-9_-]{0,63})\Z"
)
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}\Z")
_ISO_DATETIME_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})\Z"
)
_QUANT_BRACE_RE = re.compile(r"\{(\d+)(?:,(\d*))?\}")
_SECURITY_RELEVANT_HTML_ATTRS: frozenset[str] = frozenset({
    "http-equiv", "src", "integrity", "crossorigin", "href", "type",
    "action", "formaction", "srcdoc", "rel", "style", "content",
})

COLOR_PROPS = frozenset({
    "color", "background", "background-color", "border-color",
    "outline-color", "fill", "stroke", "text-decoration-color",
})
TEXT_SIZE_PROPS = frozenset({"font-size"})
FONT_PROPS = frozenset({"font-family", "font"})

LAYOUT_ANIMATED_PROPS = frozenset({
    "width", "height", "min-width", "max-width", "min-height", "max-height",
    "top", "left", "right", "bottom",
    "margin", "margin-top", "margin-right", "margin-bottom", "margin-left",
    "padding", "padding-top", "padding-right", "padding-bottom", "padding-left",
})
_LAYOUT_PROP_TOKEN_RE = re.compile(
    r"\b(?:" + "|".join(re.escape(p) for p in sorted(LAYOUT_ANIMATED_PROPS, key=len, reverse=True)) + r")\b",
    re.IGNORECASE,
)
_TRANSITION_ALL_RE = re.compile(r"(?:^|[\s,])all(?:[\s,]|$)", re.IGNORECASE)
_IMAGE_GRID_SEL_RE = re.compile(r"\b(?:img|image|gallery|media|photo|avatar|thumb|grid)\b", re.IGNORECASE)
_MINMAX_ZERO_1FR_RE = re.compile(r"minmax\(\s*0(?:px|rem|em|%)?\s*,\s*1fr\s*\)", re.IGNORECASE)
_BARE_1FR_RE = re.compile(r"\b1fr\b", re.IGNORECASE)
_BLUR_FUNC_RE = re.compile(r"\bblur\(", re.IGNORECASE)

PURPLE_GRADIENT_RE = re.compile(
    r"(linear-gradient|radial-gradient)\([^)]*(?:#(?:7c3aed|8b5cf6|9333ea|a855f7|6366f1|6d28d9|5b21b6)|purple|violet|oklch\([^)]*\s+(?:2[6-9]\d|3[0-2]\d))[^)]*(?:#fff|#ffffff|white|oklch\(\s*(?:0\.9\d|9\d%))",
    re.IGNORECASE,
)
PURPLE_GRADIENT_REV_RE = re.compile(
    r"(linear-gradient|radial-gradient)\([^)]*(?:#fff|#ffffff|white|oklch\(\s*(?:0\.9\d|9\d%))[^)]*(?:#(?:7c3aed|8b5cf6|9333ea|a855f7|6366f1|6d28d9|5b21b6)|purple|violet|oklch\([^)]*\s+(?:2[6-9]\d|3[0-2]\d))",
    re.IGNORECASE,
)


def get_rule_tier(rule_id: Optional[str], *, fallback: str = "floor") -> str:
    """Resolve immutable rule tier from RULE_TIER_MAP; unknown IDs fail closed to 'floor'."""
    if not isinstance(rule_id, str):
        return fallback
    key = rule_id.strip().lower()
    return RULE_TIER_MAP.get(key, fallback)


def _check_pre_nfkc_confusable_scripts(raw_text: str) -> None:
    """Reject Cyrillic, Greek, Armenian, Cherokee, and math-alpha U+1D400..U+1D7FF BEFORE NFKC folding."""
    for ch in raw_text:
        cp = ord(ch)
        if 0x1D400 <= cp <= 0x1D7FF:
            raise ValueError("Waiver reason rejected: disallowed mathematical-alphanumeric confusable codepoint (pre-NFKC)")
        uname = unicodedata.name(ch, "")
        if "MATHEMATICAL " in uname:
            raise ValueError("Waiver reason rejected: disallowed mathematical-alphanumeric confusable codepoint (pre-NFKC)")
        if (
            (0x0400 <= cp <= 0x052F)
            or (0x1C80 <= cp <= 0x1C8F)
            or (0x2DE0 <= cp <= 0x2DFF)
            or (0xA640 <= cp <= 0xA69F)
            or "CYRILLIC" in uname
        ):
            raise ValueError("Waiver reason rejected: disallowed confusable script (Cyrillic) pre-NFKC")
        if (0x0370 <= cp <= 0x03FF) or (0x1F00 <= cp <= 0x1FFF) or "GREEK" in uname:
            raise ValueError("Waiver reason rejected: disallowed confusable script (Greek) pre-NFKC")
        if (0x0530 <= cp <= 0x058F) or (0xFB13 <= cp <= 0xFB17) or "ARMENIAN" in uname:
            raise ValueError("Waiver reason rejected: disallowed confusable script (Armenian) pre-NFKC")
        if (0x13A0 <= cp <= 0x13FF) or (0xAB70 <= cp <= 0xABBF) or "CHEROKEE" in uname:
            raise ValueError("Waiver reason rejected: disallowed confusable script (Cherokee) pre-NFKC")


def _validate_ascii_identifier(val: Any, pattern: re.Pattern[str], field_name: str) -> str:
    """Strictly validate identifier field pre-NFKC against pure ASCII + basic-punctuation allowlist."""
    if not isinstance(val, str) or not val:
        raise ValueError(f"Invalid waiver field {field_name}: must be a non-empty ASCII string")
    if not pattern.fullmatch(val):
        raise ValueError(f"Invalid waiver field {field_name}: non-ASCII or disallowed character rejected pre-NFKC")
    return val


def _validate_waiver_reason(raw_reason: Any) -> None:
    """Validate waiver reason with pre-NFKC confusable rejection, NFKC+Cf/Tag strip, and ASCII-token checks."""
    if not isinstance(raw_reason, str) or not raw_reason:
        raise ValueError("Waiver reason rejected: missing or non-string reason")
    # Step 1: Reject disallowed confusable scripts & mathematical-alphanumeric symbols BEFORE NFKC.
    _check_pre_nfkc_confusable_scripts(raw_reason)
    # Step 2: Apply NFKC folding + Unicode Cf / Tag block / control stripping.
    folded = unicodedata.normalize("NFKC", raw_reason)
    cleaned = _strip_cf_and_tags(folded, preserve_newlines=False)
    # Step 3: Compute length, token count, boilerplate denylist, and unique-token ratio strictly over ASCII alnum tokens.
    tokens = _ASCII_ALNUM_TOKEN_RE.findall(cleaned.lower())
    normalized_ascii = " ".join(tokens)
    if len(normalized_ascii) < MIN_WAIVER_REASON_ASCII_LEN:
        raise ValueError(
            f"Waiver reason rejected: ASCII alphanumeric content length < {MIN_WAIVER_REASON_ASCII_LEN}"
        )
    if len(tokens) < MIN_WAIVER_REASON_TOKENS:
        raise ValueError(
            f"Waiver reason rejected: fewer than {MIN_WAIVER_REASON_TOKENS} ASCII alphanumeric tokens"
        )
    unique_ratio = len(set(tokens)) / len(tokens)
    if unique_ratio < MIN_WAIVER_UNIQUE_TOKEN_RATIO:
        raise ValueError(
            f"Waiver reason rejected: unique ASCII token ratio {unique_ratio:.2f} < {MIN_WAIVER_UNIQUE_TOKEN_RATIO}"
        )
    for phrase in WAIVER_BOILERPLATE_PHRASES:
        if re.search(rf"\b{re.escape(phrase)}\b", normalized_ascii):
            raise ValueError("Waiver reason rejected: matched boilerplate denylist")


def _validate_approver(raw_approver: Any, *, allowed_approvers: Optional[frozenset[str]] = None) -> str:
    """Validate human approver pre-NFKC ASCII strictly against env/caller human allowlist (fail-closed when empty)."""
    ident = _validate_ascii_identifier(raw_approver, _ASCII_APPROVER_RE, "approved_by")
    norm = " ".join(ident.strip().lower().split())
    if norm in DISALLOWED_AGENT_APPROVERS or any(tok in norm for tok in ("creative-director", "visual-craft", "visual-verifier")):
        raise ValueError("Waiver approved_by rejected: agent/model identifier cannot approve waivers")
    effective_allowlist = (
        allowed_approvers
        if allowed_approvers is not None
        else (ALLOWED_HUMAN_APPROVERS | get_allowed_human_approvers())
    )
    if not effective_allowlist:
        raise ValueError(
            "Waiver approved_by rejected: no human approvers configured (set VISUAL_CRAFT_HUMAN_APPROVERS)"
        )
    if norm not in effective_allowlist:
        raise ValueError("Waiver approved_by rejected: not in configured human approver allowlist")
    return norm


def _has_cf_or_control_chars(text: str) -> bool:
    """Return True if text contains Unicode Cf, Tag block U+E0000..U+E007F, or ASCII/C1 control chars."""
    for ch in text:
        code = ord(ch)
        if 0xE0000 <= code <= 0xE007F:
            return True
        if unicodedata.category(ch) == "Cf":
            return True
        if code < 0x20 or code == 0x7F or (0x80 <= code <= 0x9F) or ch in ("\u2028", "\u2029"):
            return True
    return False


def _validate_issued_at(raw_val: Any) -> str:
    """Validate optional waivers issued_at strictly as ISO-8601 date or timezone-aware datetime."""
    if not isinstance(raw_val, str) or not raw_val:
        raise ValueError("Invalid issued_at: must be a non-empty ISO-8601 date or datetime string")
    if _has_cf_or_control_chars(raw_val):
        raise ValueError("Invalid issued_at: disallowed control or format characters")
    if _ISO_DATE_RE.fullmatch(raw_val):
        try:
            dt.date.fromisoformat(raw_val)
        except ValueError as exc:
            raise ValueError(f"Invalid issued_at calendar date: {exc}") from exc
        return raw_val
    if _ISO_DATETIME_RE.fullmatch(raw_val):
        norm = raw_val[:-1] + "+00:00" if raw_val.endswith("Z") else raw_val
        try:
            parsed = dt.datetime.fromisoformat(norm)
        except ValueError as exc:
            raise ValueError(f"Invalid issued_at datetime: {exc}") from exc
        if parsed.tzinfo is None:
            raise ValueError("Invalid issued_at datetime: missing timezone offset")
        return raw_val
    raise ValueError(
        "Invalid issued_at: expected strict ISO-8601 YYYY-MM-DD or YYYY-MM-DDTHH:MM:SSZ/±HH:MM"
    )


def _validate_design_color_token(raw_val: Any) -> str:
    """Strictly validate a DESIGN.md color token (hex, finite oklch(), or safe CSS token name)."""
    if not isinstance(raw_val, str):
        raise ValueError("DESIGN.md color token must be a string")
    if _has_cf_or_control_chars(raw_val):
        raise ValueError("DESIGN.md color token rejected: contains control or Unicode Cf/Tag characters")
    tok = raw_val.strip().lower()
    if not tok or len(tok) > 80:
        raise ValueError("DESIGN.md color token rejected: empty or exceeds 80 chars")
    if _DESIGN_HEX_RE.fullmatch(tok):
        return tok
    m_ok = _DESIGN_OKLCH_RE.fullmatch(tok)
    if m_ok:
        l_num, l_pct, c_num, h_num, a_num, a_pct = m_ok.groups()
        try:
            l_val = float(l_num) / 100.0 if l_pct else float(l_num)
            c_val = float(c_num)
            h_val = float(h_num)
            a_val = (float(a_num) / 100.0 if a_pct else float(a_num)) if a_num is not None else 1.0
        except ValueError as exc:
            raise ValueError(f"DESIGN.md oklch() color token rejected: {exc}") from exc
        if not (math.isfinite(l_val) and math.isfinite(c_val) and math.isfinite(h_val) and math.isfinite(a_val)):
            raise ValueError("DESIGN.md oklch() color token rejected: non-finite component")
        if not (0.0 <= l_val <= 1.0 and 0.0 <= c_val <= 0.5 and 0.0 <= h_val <= 360.0 and 0.0 <= a_val <= 1.0):
            raise ValueError("DESIGN.md oklch() color token rejected: component out of valid range")
        return tok
    if _DESIGN_TOKEN_NAME_RE.fullmatch(tok):
        return tok
    raise ValueError("DESIGN.md color token rejected: must be hex, finite oklch(), or safe CSS token name")


class _HardenedYamlLoader(yaml.SafeLoader):
    """SafeLoader blocking aliases, anchors, merge keys/tags, custom tags, duplicate keys, deep nesting, and node floods."""

    def __init__(self, stream: Any) -> None:
        super().__init__(stream)
        self._node_count = 0
        self._depth = 0

    def compose_node(self, parent: Any, index: Any) -> Any:
        if self.check_event(yaml.AliasEvent):
            raise ValueError("YAML aliases are disallowed")
        event = self.peek_event()
        if getattr(event, "anchor", None) is not None:
            raise ValueError("YAML anchors are disallowed")
        tag = getattr(event, "tag", None)
        if tag == _YAML_MERGE_TAG:
            raise ValueError("YAML merge tag is disallowed")
        if tag is not None and tag not in _ALLOWED_YAML_TAGS:
            raise ValueError(f"YAML tag is disallowed: {tag!r}")
        self._node_count += 1
        if self._node_count > MAX_YAML_NODES:
            raise ValueError(f"YAML node count exceeds limit {MAX_YAML_NODES}")
        self._depth += 1
        if self._depth > MAX_YAML_DEPTH:
            raise ValueError(f"YAML nesting depth exceeds limit {MAX_YAML_DEPTH}")
        try:
            return super().compose_node(parent, index)
        finally:
            self._depth -= 1

    def construct_mapping(self, node: Any, deep: bool = False) -> Dict[Any, Any]:
        if not isinstance(node, yaml.MappingNode):
            raise ValueError(f"Expected YAML mapping node, found {getattr(node, 'id', type(node).__name__)}")
        mapping: Dict[Any, Any] = {}
        for key_node, value_node in node.value:
            if getattr(key_node, "tag", None) == _YAML_MERGE_TAG:
                raise ValueError("YAML merge tag is disallowed")
            if isinstance(key_node, yaml.ScalarNode) and key_node.value == "<<":
                raise ValueError("YAML merge key '<<' is disallowed")
            key = self.construct_object(key_node, deep=deep)
            if not isinstance(key, collections.abc.Hashable):
                raise ValueError("Unhashable YAML mapping key is disallowed")
            if key == "<<":
                raise ValueError("YAML merge key '<<' is disallowed")
            if key in mapping:
                raise ValueError(f"Duplicate YAML mapping key rejected: {key!r}")
            mapping[key] = self.construct_object(value_node, deep=deep)
        return mapping


def _read_bounded_utf8_yaml(path: Path, *, max_bytes: int = MAX_YAML_FILE_BYTES) -> str:
    """Open regular non-symlink file via O_NOFOLLOW|O_NONBLOCK + fstat S_ISREG and read <= max_bytes UTF-8."""
    raw_bytes, _ = _open_regular_nofollow_bounded(path, max_bytes=max_bytes)
    try:
        return raw_bytes.decode("utf-8", errors="strict")
    except UnicodeDecodeError as exc:
        raise ValueError(f"Invalid UTF-8 in {path.name}: {exc}") from exc


def _parse_hardened_yaml(text: str, *, label: str) -> Any:
    """Parse YAML strictly using _HardenedYamlLoader."""
    try:
        return yaml.load(text, Loader=_HardenedYamlLoader)
    except RecursionError as exc:
        raise ValueError(f"YAML nesting exceeded recursion limit in {label}") from exc
    except yaml.YAMLError as exc:
        raise ValueError(f"Invalid YAML in {label}: {exc}") from exc


def _compile_safe_rejected_regex(pattern_str: str, pattern_id: Any) -> re.Pattern[str]:
    """Compile a custom rejected-pattern regex with length cap and ReDoS nested-quantifier guard."""
    if not isinstance(pattern_str, str) or not pattern_str:
        raise ValueError(f"Rejected pattern {pattern_id!r} regex must be a non-empty string")
    if "\x00" in pattern_str:
        raise ValueError(f"Rejected pattern {pattern_id!r} regex contains NUL byte")
    if len(pattern_str) > MAX_REGEX_PATTERN_LEN:
        raise ValueError(
            f"Rejected pattern {pattern_id!r} regex length {len(pattern_str)} exceeds {MAX_REGEX_PATTERN_LEN}"
        )

    # Stack-based structural scan for nested quantifiers / quantified alternations / quantified backrefs.
    n = len(pattern_str)
    i = 0
    in_charclass = False
    stack: List[Dict[str, Any]] = [{"has_quantifier": False, "has_alt": False, "has_backref": False, "is_flag": False}]
    last_atom_was_group: Optional[Dict[str, Any]] = None
    last_token_was_quant = False

    def _consume_quantifier(pos: int) -> Tuple[Optional[Tuple[bool, bool]], int]:
        """Return ((is_repeating_gt1, is_variable), next_pos) if a quantifier starts at pos."""
        if pos >= n:
            return None, pos
        ch = pattern_str[pos]
        if ch in ("*", "+"):
            nxt = pos + 1
            if nxt < n and pattern_str[nxt] in ("?", "+"):
                nxt += 1
            return (True, True), nxt
        if ch == "?":
            nxt = pos + 1
            if nxt < n and pattern_str[nxt] in ("?", "+"):
                nxt += 1
            return (False, True), nxt
        if ch == "{":
            m_q = _QUANT_BRACE_RE.match(pattern_str, pos)
            if m_q:
                min_s, max_s = m_q.group(1), m_q.group(2)
                nxt = m_q.end()
                if nxt < n and pattern_str[nxt] in ("?", "+"):
                    nxt += 1
                if max_s is None:
                    return (int(min_s) > 1, False), nxt
                if max_s == "":
                    return (True, True), nxt
                return (int(max_s) > 1, min_s != max_s), nxt
        return None, pos

    while i < n:
        ch = pattern_str[i]
        if ch == "\\":
            if i + 1 < n and pattern_str[i + 1].isdigit() and pattern_str[i + 1] != "0":
                stack[-1]["has_backref"] = True
            i += 2
            last_atom_was_group = None
            last_token_was_quant = False
            continue
        if in_charclass:
            if ch == "]":
                in_charclass = False
            i += 1
            continue
        if ch == "[":
            in_charclass = True
            i += 1
            last_atom_was_group = None
            last_token_was_quant = False
            continue
        if ch == "(":
            if i + 1 < n and pattern_str[i + 1] == "?":
                ext = pattern_str[i + 2 : i + 3]
                if ext == "#":
                    end_comment = pattern_str.find(")", i + 3)
                    if end_comment == -1:
                        raise ValueError(f"Rejected pattern {pattern_id!r} has unclosed comment group (?#...")
                    i = end_comment + 1
                    continue
                if ext in (":", "=", "!", ">"):
                    stack.append({"has_quantifier": False, "has_alt": False, "has_backref": False, "is_flag": False})
                    i += 3
                    last_atom_was_group = None
                    last_token_was_quant = False
                    continue
                if ext == "<" and pattern_str[i + 3 : i + 4] in ("=", "!"):
                    stack.append({"has_quantifier": False, "has_alt": False, "has_backref": False, "is_flag": False})
                    i += 4
                    last_atom_was_group = None
                    last_token_was_quant = False
                    continue
                if ext == "P":
                    nxt_p = pattern_str[i + 3 : i + 4]
                    if nxt_p == "<":
                        gt_idx = pattern_str.find(">", i + 4)
                        if gt_idx == -1:
                            raise ValueError(f"Rejected pattern {pattern_id!r} has unclosed named group (?P<...")
                        stack.append({"has_quantifier": False, "has_alt": False, "has_backref": False, "is_flag": False})
                        i = gt_idx + 1
                        last_atom_was_group = None
                        last_token_was_quant = False
                        continue
                    if nxt_p == "=":
                        rp_idx = pattern_str.find(")", i + 4)
                        if rp_idx == -1:
                            raise ValueError(f"Rejected pattern {pattern_id!r} has unclosed named backref (?P=...")
                        stack[-1]["has_backref"] = True
                        i = rp_idx + 1
                        last_atom_was_group = None
                        last_token_was_quant = False
                        continue
                    raise ValueError(f"Rejected pattern {pattern_id!r} uses disallowed regex group extension")
                j = i + 2
                while j < n and pattern_str[j] in "aiLmsux-":
                    j += 1
                flags_part = pattern_str[i + 2 : j]
                if j < n and pattern_str[j] in (")", ":") and j > i + 2:
                    if "x" in flags_part:
                        raise ValueError(f"Rejected pattern {pattern_id!r} uses disallowed verbose flag (?x)")
                    if pattern_str[j] == ")":
                        i = j + 1
                        last_atom_was_group = None
                        last_token_was_quant = False
                        continue
                    stack.append({"has_quantifier": False, "has_alt": False, "has_backref": False, "is_flag": False})
                    i = j + 1
                    last_atom_was_group = None
                    last_token_was_quant = False
                    continue
                raise ValueError(f"Rejected pattern {pattern_id!r} uses disallowed regex group extension")
            stack.append({"has_quantifier": False, "has_alt": False, "has_backref": False, "is_flag": False})
            i += 1
            last_atom_was_group = None
            last_token_was_quant = False
            continue
        if ch == ")":
            if len(stack) > 1:
                popped = stack.pop()
                if not popped["is_flag"]:
                    last_atom_was_group = popped
                    if popped["has_quantifier"]:
                        stack[-1]["has_quantifier"] = True
                    if popped["has_alt"]:
                        stack[-1]["has_alt"] = True
                    if popped["has_backref"]:
                        stack[-1]["has_backref"] = True
                else:
                    last_atom_was_group = None
            else:
                last_atom_was_group = None
            i += 1
            last_token_was_quant = False
            continue
        if ch == "|":
            stack[-1]["has_alt"] = True
            i += 1
            last_atom_was_group = None
            last_token_was_quant = False
            continue
        quant, nxt_i = _consume_quantifier(i)
        if quant is not None:
            is_repeating_gt1, is_variable = quant
            if last_token_was_quant:
                raise ValueError(f"Rejected pattern {pattern_id!r} contains consecutive quantifiers")
            if last_atom_was_group is not None and is_repeating_gt1:
                if (
                    last_atom_was_group["has_quantifier"]
                    or last_atom_was_group["has_alt"]
                    or last_atom_was_group["has_backref"]
                ):
                    raise ValueError(
                        f"Rejected pattern {pattern_id!r} contains catastrophic nested quantifier/alternation"
                    )
            if is_variable:
                stack[-1]["has_quantifier"] = True
            last_atom_was_group = None
            last_token_was_quant = True
            i = nxt_i
            continue
        last_atom_was_group = None
        last_token_was_quant = False
        i += 1

    try:
        return re.compile(pattern_str)
    except re.error as exc:
        raise ValueError(f"Invalid regex in rejected pattern {pattern_id!r}: {exc}") from exc


def _validate_sha256_lower(val: Any, field_name: str) -> str:
    if not isinstance(val, str) or not _SHA256_LOWER_RE.fullmatch(val):
        raise ValueError(f"Invalid {field_name}: must be lowercase 64-char hex SHA-256")
    return val


def _excluded_provenance_roots(target_path: Path) -> List[Path]:
    """Build realpath-normalized excluded parent dirs for external --waivers and --brief."""
    raw_roots: List[Path] = [
        target_path.parent,
        Path(os.getcwd()),
        Path("/tmp"),
        Path("/private/tmp"),
        Path("/var/folders"),
        Path("/private/var/folders"),
        Path(tempfile.gettempdir()),
    ]
    roots: List[Path] = []
    seen: Set[str] = set()
    for r in raw_roots:
        for candidate in (
            _normalize_darwin_system_root(Path(os.path.abspath(str(r)))),
            Path(os.path.realpath(str(r))),
        ):
            key = str(candidate)
            if key not in seen:
                seen.add(key)
                roots.append(candidate)
    return roots


def _read_external_provenance_bytes(
    raw_path: str,
    *,
    label: str,
    target_path: Path,
    allowed_suffixes: Optional[Tuple[str, ...]] = None,
) -> Tuple[Path, bytes]:
    """Validate external provenance file (no symlinks, excluded dirs, O_NOFOLLOW|O_NONBLOCK, fstat S_ISREG, <=65536 B)."""
    if not raw_path or raw_path.strip().startswith("-"):
        raise ValueError(f"Invalid {label} path: empty or leading-dash path refused")
    cand = Path(raw_path)
    if cand.name.startswith("-"):
        raise ValueError(f"Invalid {label} filename: leading-dash refused")

    safe_lstat_path = _validate_no_symlink_components_lstat(cand)
    if not os.path.exists(safe_lstat_path):
        raise FileNotFoundError(f"External {label} file not found")
    resolved = Path(os.path.realpath(str(safe_lstat_path)))

    if str(resolved).startswith("-") or resolved.name.startswith("-"):
        raise ValueError(f"Invalid resolved {label} path: leading-dash refused")

    if allowed_suffixes is not None:
        if resolved.suffix.lower() not in {s.lower() for s in allowed_suffixes}:
            raise ValueError(f"External {label} file must have extension in {allowed_suffixes}")

    # Enforce realpath parent containment excluding target, scratch, build, output, generic temp, and cwd dirs.
    for excl in _excluded_provenance_roots(target_path):
        if resolved == excl or resolved.is_relative_to(excl):
            raise ValueError(f"External {label} path rejected: resides inside excluded directory")

    for part in resolved.parent.parts:
        if part.lower() in EXCLUDED_PROVENANCE_DIR_NAMES:
            raise ValueError(f"External {label} path rejected: resides inside excluded directory name {part!r}")

    data, _ = _open_regular_nofollow_bounded(
        resolved,
        max_bytes=MAX_EXTERNAL_PROVENANCE_BYTES,
    )
    return resolved, data


MAX_TARGET_TEXT_BYTES = 10 * 1024 * 1024


def _compute_file_sha256_nofollow(path: Path) -> str:
    """Compute SHA-256 of a regular file via O_NOFOLLOW | O_NONBLOCK + fstat S_ISREG."""
    safe_path = _validate_no_symlink_components_lstat(path)
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    fd = os.open(str(safe_path), flags)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise ValueError("Target artifact is not a regular file")
        h = hashlib.sha256()
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            h.update(chunk)
        return h.hexdigest()
    finally:
        os.close(fd)


def _validate_guard_evidence(raw_guard: Any, derived_guards: Dict[str, Any]) -> None:
    """Re-derive guard proof deterministically from parsed artifact (reject stale/missing/invalid proof)."""
    if isinstance(raw_guard, str):
        ident = _validate_ascii_identifier(raw_guard, _ASCII_GUARD_RE, "guard_evidence")
        norm = ident.strip().lower()
        canonical = GUARD_ALIASES.get(norm)
        if canonical is None:
            raise ValueError("Waiver guard_evidence rejected: unrecognized guard identifier")
        if derived_guards.get(canonical) is not True:
            raise ValueError("Waiver guard_evidence rejected: guard not present in parsed artifact")
        return

    if isinstance(raw_guard, dict) and raw_guard:
        for k, v in raw_guard.items():
            key_ident = _validate_ascii_identifier(k, _ASCII_GUARD_RE, "guard_evidence key").strip().lower()
            if key_ident == "artifact_kind":
                val_ident = _validate_ascii_identifier(v, _ASCII_GUARD_RE, "guard_evidence.artifact_kind").strip().lower()
                if val_ident != derived_guards.get("artifact_kind"):
                    raise ValueError("Waiver guard_evidence rejected: artifact_kind mismatch")
                continue
            canonical = GUARD_ALIASES.get(key_ident)
            if canonical is None:
                raise ValueError("Waiver guard_evidence rejected: unrecognized guard key")
            if type(v) is not bool or v is not True:
                raise ValueError("Waiver guard_evidence rejected: guard claim must be boolean true")
            if derived_guards.get(canonical) is not True:
                raise ValueError("Waiver guard_evidence rejected: guard not present in parsed artifact")
        return

    raise ValueError("Waiver guard_evidence rejected: must be a non-empty guard string or dict")


def validate_external_waivers(
    *,
    waivers_arg: str,
    brief_arg: Optional[str],
    brief_hash_arg: Optional[str],
    target_path: Path,
    target_sha256: str,
    derived_guards: Dict[str, Any],
) -> Dict[str, Any]:
    """Load and strictly validate external Reflex waivers JSON against human brief and artifact hashes."""
    if not brief_arg and not brief_hash_arg:
        raise ValueError("External waivers require --brief <human_brief_path> or main-computed --brief-hash <sha256>")

    expected_brief_sha: Optional[str] = None
    if brief_hash_arg is not None:
        expected_brief_sha = _validate_sha256_lower(brief_hash_arg, "--brief-hash")

    if brief_arg is not None:
        _, brief_bytes = _read_external_provenance_bytes(
            brief_arg,
            label="brief",
            target_path=target_path,
            allowed_suffixes=None,
        )
        computed_brief_sha = hashlib.sha256(brief_bytes).hexdigest()
        if expected_brief_sha is not None and not hmac.compare_digest(computed_brief_sha, expected_brief_sha):
            raise ValueError("Provided --brief-hash does not match SHA-256 of --brief bytes")
        expected_brief_sha = computed_brief_sha

    assert expected_brief_sha is not None
    _, waiver_bytes = _read_external_provenance_bytes(
        waivers_arg,
        label="waivers",
        target_path=target_path,
        allowed_suffixes=(".json",),
    )

    payload = _parse_strict_json(
        waiver_bytes,
        max_bytes=MAX_EXTERNAL_PROVENANCE_BYTES,
        max_depth=MAX_WAIVER_JSON_DEPTH,
    )
    if not isinstance(payload, dict):
        raise ValueError("Waivers JSON root must be an object")

    unknown_top = set(payload.keys()) - ALLOWED_WAIVER_TOP_KEYS
    if unknown_top:
        raise ValueError(f"Unexpected top-level key(s) in waivers JSON: {sorted(unknown_top)}")

    top_brief_sha = payload.get("brief_sha256")
    top_target_sha = payload.get("target_artifact_sha256")
    top_approver_raw = payload.get("approved_by")

    if top_brief_sha is not None:
        top_brief_sha = _validate_sha256_lower(top_brief_sha, "brief_sha256")
        if not hmac.compare_digest(top_brief_sha, expected_brief_sha):
            raise ValueError("Waiver brief_sha256 mismatch")
    if top_target_sha is not None:
        top_target_sha = _validate_sha256_lower(top_target_sha, "target_artifact_sha256")
        if not hmac.compare_digest(top_target_sha, target_sha256):
            raise ValueError("Waiver target_artifact_sha256 mismatch")
    if top_approver_raw is not None:
        _validate_approver(top_approver_raw)
    if "issued_at" in payload:
        _validate_issued_at(payload["issued_at"])

    raw_waivers = payload.get("waivers")
    if not isinstance(raw_waivers, list) or not raw_waivers:
        raise ValueError("Waivers JSON must contain a non-empty 'waivers' list")
    if len(raw_waivers) > MAX_WAIVER_ENTRIES:
        raise ValueError(f"Waivers count exceeds maximum limit of {MAX_WAIVER_ENTRIES}")

    waived_gate_ids: Set[str] = set()
    for entry in raw_waivers:
        if not isinstance(entry, dict):
            raise ValueError("Each waiver entry must be a JSON object")
        unknown_entry = set(entry.keys()) - ALLOWED_WAIVER_ENTRY_KEYS
        if unknown_entry:
            raise ValueError(f"Unexpected key(s) in waiver entry: {sorted(unknown_entry)}")

        # Provenance binding (entry overrides/repeats must match; missing top-level must be present per-entry).
        entry_brief_sha = entry.get("brief_sha256", top_brief_sha)
        if entry_brief_sha is None:
            raise ValueError("Waiver missing required brief_sha256")
        entry_brief_sha = _validate_sha256_lower(entry_brief_sha, "brief_sha256")
        if not hmac.compare_digest(entry_brief_sha, expected_brief_sha):
            raise ValueError("Waiver entry brief_sha256 mismatch")

        entry_target_sha = entry.get("target_artifact_sha256", top_target_sha)
        if entry_target_sha is None:
            raise ValueError("Waiver missing required target_artifact_sha256")
        entry_target_sha = _validate_sha256_lower(entry_target_sha, "target_artifact_sha256")
        if not hmac.compare_digest(entry_target_sha, target_sha256):
            raise ValueError("Waiver entry target_artifact_sha256 mismatch")

        entry_approver = entry.get("approved_by", top_approver_raw)
        if entry_approver is None:
            raise ValueError("Waiver missing required approved_by")
        _validate_approver(entry_approver)

        # Strict pre-NFKC ASCII validation on gate_id and optional tier.
        raw_gate_id = _validate_ascii_identifier(entry.get("gate_id"), _ASCII_GATE_ID_RE, "gate_id")
        if "*" in raw_gate_id or "?" in raw_gate_id:
            raise ValueError("Wildcard gate_id rejected")
        gate_id = raw_gate_id.lower()
        if gate_id not in RULE_TIER_MAP:
            raise ValueError("Waiver gate_id rejected: unknown rule identifier")
        rule_tier = RULE_TIER_MAP[gate_id]
        if rule_tier != "reflex":
            raise ValueError(f"Waiver rejected: rule tier {rule_tier!r} is unwaivable (only 'reflex' may be waived)")

        if "tier" in entry:
            raw_tier = _validate_ascii_identifier(entry["tier"], _ASCII_TIER_RE, "tier")
            if raw_tier.lower() != "reflex":
                raise ValueError("Waiver tier rejected: only 'reflex' waivers are permitted")

        if gate_id in waived_gate_ids:
            raise ValueError("Duplicate gate_id in waivers JSON rejected")

        _validate_guard_evidence(entry.get("guard_evidence"), derived_guards)
        _validate_waiver_reason(entry.get("reason"))
        waived_gate_ids.add(gate_id)

    count = len(waived_gate_ids)
    return {
        "waived_gate_ids": waived_gate_ids,
        "waiver_count": count,
        "house_style_flagged": count > HOUSE_STYLE_WAIVER_THRESHOLD,
    }


def project_waivers_for_hnd04(report: Dict[str, Any]) -> Dict[str, Any]:
    """Return strictly {waiver_count, house_style_flagged} for HND-04 (zero waiver prose)."""
    count_raw = report.get("waiver_count", 0)
    count = count_raw if isinstance(count_raw, int) and not isinstance(count_raw, bool) and count_raw >= 0 else 0
    flagged = bool(report.get("house_style_flagged", count > HOUSE_STYLE_WAIVER_THRESHOLD))
    return {
        "waiver_count": count,
        "house_style_flagged": flagged,
    }


def oklch_to_srgb(l_val: float, c_val: float, h_deg: float) -> Tuple[float, float, float]:
    """Convert OKLCH (L in 0..1, C >= 0, H in degrees) to clamped sRGB (0..1)."""
    h_rad = math.radians(h_deg)
    a = c_val * math.cos(h_rad)
    b = c_val * math.sin(h_rad)

    l_ = l_val + 0.3963377774 * a + 0.2158037573 * b
    m_ = l_val - 0.1055613458 * a - 0.0638541728 * b
    s_ = l_val - 0.0894841775 * a - 1.2914855480 * b

    l3 = l_ * l_ * l_
    m3 = m_ * m_ * m_
    s3 = s_ * s_ * s_

    r_lin = +4.0767416621 * l3 - 3.3077115913 * m3 + 0.2309699292 * s3
    g_lin = -1.2684380046 * l3 + 2.6097574011 * m3 - 0.3413193965 * s3
    b_lin = -0.0041960863 * l3 - 0.7034186147 * m3 + 1.7076147010 * s3

    def _encode(c: float) -> float:
        c = max(0.0, min(1.0, c))
        return 12.92 * c if c <= 0.0031308 else 1.055 * (c ** (1.0 / 2.4)) - 0.055

    return (_encode(r_lin), _encode(g_lin), _encode(b_lin))


def hex_to_srgb(hex_str: str) -> Optional[Tuple[float, float, float]]:
    h = hex_str.lstrip("#")
    if len(h) == 3:
        h = "".join(ch * 2 for ch in h)
    if len(h) not in (6, 8):
        return None
    r = int(h[0:2], 16) / 255.0
    g = int(h[2:4], 16) / 255.0
    b = int(h[4:6], 16) / 255.0
    return (r, g, b)


def parse_color_to_srgb(expr: str) -> Optional[Tuple[float, float, float]]:
    s = expr.strip()
    try:
        m_ok = OKLCH_RE.search(s)
        if m_ok:
            raw_l, raw_c, raw_h = m_ok.group(1), m_ok.group(2), m_ok.group(3)
            l_val = float(raw_l[:-1]) / 100.0 if raw_l.endswith("%") else float(raw_l)
            return oklch_to_srgb(l_val, float(raw_c), float(raw_h))
        m_hex = HEX_RE.search(s)
        if m_hex:
            return hex_to_srgb(m_hex.group(0))
        m_rgb = RGB_RE.search(s)
        if m_rgb:
            return (
                max(0.0, min(1.0, float(m_rgb.group(1)) / 255.0)),
                max(0.0, min(1.0, float(m_rgb.group(2)) / 255.0)),
                max(0.0, min(1.0, float(m_rgb.group(3)) / 255.0)),
            )
    except ValueError:
        return None
    named = {"white": (1.0, 1.0, 1.0), "black": (0.0, 0.0, 0.0)}
    return named.get(s.lower())


def relative_luminance(srgb: Tuple[float, float, float]) -> float:
    def _lin(c: float) -> float:
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = (_lin(c) for c in srgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast_ratio(c1: Tuple[float, float, float], c2: Tuple[float, float, float]) -> float:
    l1 = relative_luminance(c1)
    l2 = relative_luminance(c2)
    hi, lo = max(l1, l2), min(l1, l2)
    return (hi + 0.05) / (lo + 0.05)


def parse_design_md(path: Optional[Path]) -> Dict[str, Any]:
    info: Dict[str, Any] = {
        "active": False,
        "allow": set(),
        "allowed_colors": set(),
        "allowed_fonts": set(),
        "contrast_pairs": [],
    }
    if not path:
        return info
    try:
        os.lstat(path)
    except FileNotFoundError:
        return info
    text = _read_bounded_utf8_yaml(path, max_bytes=MAX_YAML_FILE_BYTES)
    info["active"] = True
    fm_match = re.match(r"\A---\r?\n(.*?)\r?\n---(?:\r?\n|\Z)", text, re.DOTALL)
    if fm_match:
        fm = _parse_hardened_yaml(fm_match.group(1), label=path.name)
        if fm is not None and not isinstance(fm, dict):
            raise ValueError("DESIGN.md frontmatter must be a YAML mapping")
        if isinstance(fm, dict):
            allow = fm.get("allow")
            if allow is not None:
                if not isinstance(allow, list):
                    raise ValueError("DESIGN.md frontmatter 'allow' must be a list")
                cleaned_allow: Set[str] = set()
                for x in allow:
                    tok = _strip_cf_and_tags(str(x), preserve_newlines=False).strip().lower()
                    if tok:
                        cleaned_allow.add(tok)
                info["allow"] = cleaned_allow
            fonts = fm.get("fonts")
            if fonts is not None:
                if not isinstance(fonts, list):
                    raise ValueError("DESIGN.md frontmatter 'fonts' must be a list")
                cleaned_fonts: Set[str] = set()
                for f in fonts:
                    tok = _strip_cf_and_tags(str(f), preserve_newlines=False).strip().lower()
                    if tok:
                        cleaned_fonts.add(tok)
                info["allowed_fonts"] = cleaned_fonts
            colors = fm.get("colors")
            if colors is not None:
                if not isinstance(colors, list):
                    raise ValueError("DESIGN.md frontmatter 'colors' must be a list")
                info["allowed_colors"] = {_validate_design_color_token(c) for c in colors}
            pairs = fm.get("contrast_pairs")
            if pairs is not None:
                if not isinstance(pairs, list):
                    raise ValueError("DESIGN.md frontmatter 'contrast_pairs' must be a list")
                validated_pairs: List[Dict[str, Any]] = []
                for pair in pairs:
                    if not isinstance(pair, dict):
                        raise ValueError("Each DESIGN.md contrast_pairs entry must be a mapping")
                    clean_pair: Dict[str, Any] = {}
                    for k, v in pair.items():
                        ck = _strip_cf_and_tags(str(k), preserve_newlines=False).strip().lower()
                        if ck in ("fg", "bg") and v is not None:
                            clean_pair[ck] = _validate_design_color_token(v)
                        elif isinstance(v, str):
                            clean_pair[ck] = _strip_cf_and_tags(v, preserve_newlines=False).strip()
                        else:
                            clean_pair[ck] = v
                    validated_pairs.append(clean_pair)
                info["contrast_pairs"] = validated_pairs
    return info


def load_rejected_patterns(path: Path) -> List[Dict[str, Any]]:
    try:
        os.lstat(path)
    except FileNotFoundError:
        return []
    text = _read_bounded_utf8_yaml(path, max_bytes=MAX_YAML_FILE_BYTES)
    data = _parse_hardened_yaml(text, label=path.name)
    if data is None:
        return []
    if not isinstance(data, dict):
        raise ValueError("rejected-patterns YAML must decode to a mapping")
    raw_patterns = data.get("patterns")
    if raw_patterns is None:
        return []
    if not isinstance(raw_patterns, list):
        raise ValueError("rejected-patterns YAML 'patterns' must be a list")
    patterns = [p for p in raw_patterns if isinstance(p, dict)]
    for p in patterns:
        if p.get("detector_type") == "deterministic":
            spec = str(p.get("pattern") or "")
            if spec.startswith("regex:"):
                _compile_safe_rejected_regex(spec[len("regex:"):], p.get("id"))
    return patterns


def get_floor_prose_bans(patterns: List[Dict[str, Any]]) -> List[str]:
    """Return sorted IDs of Floor prose_anchor bans (e.g., anti-fake & Memory-Hex bans)."""
    ids: List[str] = []
    for p in patterns:
        if p.get("detector_type") != "prose_anchor":
            continue
        pid = str(p.get("id") or "").strip()
        if not pid:
            continue
        yaml_tier = str(p.get("tier") or "").strip().lower()
        mapped_tier = RULE_TIER_MAP.get(pid.lower())
        if yaml_tier == "floor" or mapped_tier == "floor":
            ids.append(pid)
    return sorted(set(ids))


def check_deterministic_rejected(
    content_blob: str,
    target_kind: str,
    patterns: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    findings: List[Dict[str, Any]] = []
    lower_blob = content_blob.lower()
    for p in patterns:
        if p.get("detector_type") != "deterministic":
            # Skip prose_anchor and non-deterministic entries without compiling regexes.
            continue
        scope = [str(s).lower() for s in (p.get("scope") or [])]
        if scope and target_kind not in scope:
            continue
        pid = str(p.get("id") or "").strip()
        mapped_tier = RULE_TIER_MAP.get(pid.lower())
        yaml_tier = str(p.get("tier") or "").strip().lower()
        tier = "floor" if (mapped_tier == "floor" or yaml_tier == "floor" or not mapped_tier) else mapped_tier
        spec = str(p.get("pattern") or "")
        if spec.startswith("paired:"):
            parts = [part.strip().lower() for part in spec[len("paired:"):].split("+") if part.strip()]
            if parts and all(part in lower_blob for part in parts):
                findings.append({
                    "code": "rejected-pattern-match",
                    "pattern_id": p.get("id"),
                    "tier": tier,
                    "severity": "HARD_FAIL",
                    "detail": f"Matched paired rejected tokens: {' + '.join(parts)}",
                })
        elif spec.startswith("regex:"):
            rx = _compile_safe_rejected_regex(spec[len("regex:"):], p.get("id"))
            if rx.search(content_blob):
                findings.append({
                    "code": "rejected-pattern-match",
                    "pattern_id": p.get("id"),
                    "tier": tier,
                    "severity": "HARD_FAIL",
                    "detail": f"Matched deterministic pattern {p.get('id')}",
                })
    return findings


def _parse_declarations(decl_block: str) -> List[Tuple[str, str]]:
    out: List[Tuple[str, str]] = []
    for item in decl_block.split(";"):
        if ":" not in item:
            continue
        prop, val = item.split(":", 1)
        prop_c = prop.strip().lower()
        val_c = val.strip()
        if prop_c and val_c:
            out.append((prop_c, val_c))
    return out


def _resolve_var(val: str, css_vars: Dict[str, str]) -> str:
    def _sub(match: re.Match[str]) -> str:
        var_name = match.group(1)
        if var_name in css_vars:
            return css_vars[var_name]
        return match.group(2) if match.group(2) is not None else match.group(0)

    return re.sub(r"var\(\s*(--[a-zA-Z0-9_-]+)(?:\s*,\s*([^)]+))?\s*\)", _sub, val)


class _ActiveVectorScanner(html.parser.HTMLParser):
    """Detect inline HTML event handlers, active URIs, duplicate security attrs, unpinned scripts, <svg> vectors, landmarks, and decoded CSS."""

    def __init__(self, *, allow_inline_script: bool = False) -> None:
        super().__init__(convert_charrefs=True)
        self.svg_depth = 0
        self.math_depth = 0
        self.allow_inline_script = allow_inline_script
        self.vectors: List[str] = []
        self.has_semantic_landmark = False
        self.has_img = False
        self._skip_text_depth = 0
        self._text_parts: List[str] = []
        self._in_style = False
        self._style_in_foreign = False
        self._style_chunks: List[str] = []
        self.style_blocks: List[str] = []
        self.inline_styles: List[str] = []

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        tl = tag.lower()
        attrs_map: Dict[str, str] = {}
        seen_attrs: Set[str] = set()
        for raw_k, raw_v in attrs:
            kl = (raw_k or "").lower()
            val_s = raw_v or ""
            if kl in seen_attrs and kl in _SECURITY_RELEVANT_HTML_ATTRS:
                self.vectors.append(f"dup-attr:{tl}@{kl}")
            seen_attrs.add(kl)
            attrs_map.setdefault(kl, val_s)
            if kl == "style" and val_s:
                self.inline_styles.append(val_s)
        if tl in ("main", "nav", "header", "footer", "article", "section") or "aria-label" in attrs_map:
            self.has_semantic_landmark = True
        if tl == "img":
            self.has_img = True
        if tl in ("script", "style", "svg", "noscript", "template"):
            self._skip_text_depth += 1
        if tl == "style":
            self._in_style = True
            self._style_in_foreign = self.svg_depth > 0 or self.math_depth > 0
            self._style_chunks = []
        if tl == "math":
            self.math_depth += 1
        if tl == "svg":
            self.svg_depth += 1
        elif self.svg_depth > 0 and tl in ("script", "foreignobject"):
            self.vectors.append(f"svg-{tl}")
        elif tl in ("iframe", "frame", "object", "embed", "applet", "base"):
            self.vectors.append(f"html-{tl}")
        elif tl == "meta" and attrs_map.get("http-equiv", "").strip().lower().startswith("refresh"):
            self.vectors.append("html-meta-refresh")
        elif tl == "link":
            href = CONTROL_WS_RE.sub("", attrs_map.get("href", "")).strip().lower()
            if href.startswith(("http://", "https://", "//", "file:")):
                self.vectors.append("link-external")
        elif tl == "form" and "action" in attrs_map:
            self.vectors.append("html-form-action")
        elif tl == "script":
            if "src" in attrs_map:
                src = attrs_map["src"].strip()
                integrity = attrs_map.get("integrity", "").strip()
                crossorigin = attrs_map.get("crossorigin", "").strip().lower()
                if (
                    not src.lower().startswith("https://")
                    or not SRI_INTEGRITY_RE.match(integrity)
                    or crossorigin not in ("anonymous", "use-credentials")
                ):
                    self.vectors.append("script-external-unpinned")
            else:
                stype = attrs_map.get("type", "").strip().lower()
                if stype != "application/json" and not self.allow_inline_script:
                    self.vectors.append("html-inline-script")
        for k, v in attrs:
            kl = (k or "").lower()
            if kl.startswith("on") or kl == "srcdoc":
                self.vectors.append(f"{tl}@{kl}")
            elif v:
                compact = CONTROL_WS_RE.sub("", v)
                if ACTIVE_URI_RE.search(compact):
                    self.vectors.append(f"{tl}@{kl}:uri")

    def _flush_style_block(self) -> None:
        if not self._in_style:
            return
        css_text = "".join(self._style_chunks)
        if self._style_in_foreign:
            css_text = html.unescape(css_text.replace("<![CDATA[", "").replace("]]>", ""))
        self.style_blocks.append(css_text)
        self._style_chunks = []
        self._in_style = False
        self._style_in_foreign = False

    def handle_startendtag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        if tag.lower() in ("svg", "math") and self.svg_depth == 0 and self.math_depth == 0:
            self.handle_starttag(tag, attrs)
            return
        super().handle_startendtag(tag, attrs)

    def handle_endtag(self, tag: str) -> None:
        tl = tag.lower()
        if tl == "style" and self._in_style:
            self._flush_style_block()
        if tl in ("script", "style", "svg", "noscript", "template") and self._skip_text_depth > 0:
            self._skip_text_depth -= 1
        if tl == "math" and self.math_depth > 0:
            self.math_depth -= 1
        if tl == "svg" and self.svg_depth > 0:
            self.svg_depth -= 1

    def handle_data(self, data: str) -> None:
        if self._in_style and data:
            self._style_chunks.append(data)
        if self._skip_text_depth == 0 and data:
            self._text_parts.append(data)

    def close(self) -> None:
        super().close()
        if self._in_style and self._style_chunks:
            self._flush_style_block()

    def visible_word_count(self) -> int:
        joined = " ".join(self._text_parts)
        return len(re.findall(r"\S+", joined))


def _find_unquoted(text: str, target_ch: str, start: int) -> int:
    """Find next unquoted occurrence of target_ch skipping '...' and \"...\" literals."""
    n = len(text)
    quote: Optional[str] = None
    i = start
    while i < n:
        ch = text[i]
        if quote is not None:
            if ch == "\\" and i + 1 < n:
                i += 2
                continue
            if ch == quote:
                quote = None
        else:
            if ch in ("'", '"'):
                quote = ch
            elif ch == target_ch:
                return i
        i += 1
    return -1


def _iter_css_rules(css_text: str) -> List[Tuple[str, str]]:
    """Flatten @media/@supports/@container/@scope/@layer wrapper blocks with string-aware scan."""
    rules: List[Tuple[str, str]] = []
    n = len(css_text)
    pos = 0
    while pos < n:
        brace_open = _find_unquoted(css_text, "{", pos)
        if brace_open == -1:
            break
        sel = css_text[pos:brace_open].strip()
        depth = 1
        cur = brace_open + 1
        quote: Optional[str] = None
        while cur < n and depth > 0:
            ch = css_text[cur]
            if quote is not None:
                if ch == "\\" and cur + 1 < n:
                    cur += 2
                    continue
                if ch == quote:
                    quote = None
            else:
                if ch in ("'", '"'):
                    quote = ch
                elif ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
            cur += 1
        body = css_text[brace_open + 1 : cur - 1]
        pos = cur
        if NESTED_AT_RULE_RE.match(sel):
            rules.extend(_iter_css_rules(body))
        elif KEYFRAMES_AT_RULE_RE.match(sel):
            for kf_sel, kf_body in _iter_css_rules(body):
                rules.append((f"{sel} {kf_sel}".strip(), kf_body))
        else:
            rules.append((sel, body))
    return rules


def _is_token_def_selector(sel: str) -> bool:
    parts = [p.strip() for p in sel.split(",") if p.strip()]
    return bool(parts) and all(TOKEN_DEF_SELECTOR_RE.match(p) for p in parts)


def audit_html_css(
    target: Path,
    design: Dict[str, Any],
    patterns: List[Dict[str, Any]],
    *,
    allow_inline_script: bool = False,
    raw_text_override: Optional[str] = None,
    return_meta: bool = False,
) -> Any:
    raw_text = raw_text_override if raw_text_override is not None else target.read_text(encoding="utf-8")
    ext_kind = "css" if target.suffix.lower() == ".css" else "html"
    findings = check_deterministic_rejected(raw_text, ext_kind, patterns)
    warnings: List[Dict[str, Any]] = []
    finish_advisories: List[Dict[str, Any]] = []

    has_semantic_landmark = False
    has_img = False
    visible_words = 0

    if ext_kind == "css":
        style_blocks = [CSS_COMMENT_RE.sub(" ", raw_text)]
    else:
        scanner = _ActiveVectorScanner(allow_inline_script=allow_inline_script)
        scanner.feed(raw_text)
        scanner.close()
        has_semantic_landmark = scanner.has_semantic_landmark
        has_img = scanner.has_img
        visible_words = scanner.visible_word_count()
        for vec in scanner.vectors[:10]:
            findings.append({
                "code": "active-html-svg-script-vector",
                "tier": get_rule_tier("active-html-svg-script-vector"),
                "severity": "HARD_FAIL",
                "vector": sanitize_untrusted_text(vec, max_len=80),
            })
        style_blocks = [CSS_COMMENT_RE.sub(" ", blk) for blk in scanner.style_blocks]
        for inline_decl in scanner.inline_styles:
            style_blocks.append(f"inline-element {{ {CSS_COMMENT_RE.sub(' ', inline_decl)} }}")

    combined_css = "\n".join(style_blocks)
    has_reduced_motion = bool(REDUCED_MOTION_RE.search(combined_css))
    has_focus_style = False
    has_overflow_x_clip = False
    has_motion_decl = False
    has_root_tokens = False
    css_vars: Dict[str, str] = {}
    parsed_rules: List[Tuple[str, List[Tuple[str, str]]]] = []

    for block in style_blocks:
        if CSS_REMOTE_IMPORT_RE.search(block):
            findings.append({
                "code": "active-html-svg-script-vector",
                "tier": get_rule_tier("active-html-svg-script-vector"),
                "severity": "HARD_FAIL",
                "vector": "css-@import",
                "detail": "CSS @import rule is disallowed in static compliance audit",
            })
        if CSS_EXTERNAL_URL_RE.search(block):
            findings.append({
                "code": "active-html-svg-script-vector",
                "tier": get_rule_tier("active-html-svg-script-vector"),
                "severity": "HARD_FAIL",
                "vector": "css-external-url",
                "detail": "Remote/file/active CSS url() reference is disallowed",
            })
        for sel, decls_str in _iter_css_rules(block):
            sel_clean = sel.strip()
            decls = _parse_declarations(decls_str)
            parsed_rules.append((sel_clean, decls))
            if FOCUS_SELECTOR_RE.search(sel_clean):
                has_focus_style = True
            if _is_token_def_selector(sel_clean):
                for p, v in decls:
                    if p.startswith("--"):
                        has_root_tokens = True
                        css_vars[p] = v

    tokens_enforced = design["active"] or has_root_tokens
    allow = design["allow"]

    # Verify declared DESIGN.md contrast_pairs if any
    for pair in design.get("contrast_pairs", []):
        if isinstance(pair, dict) and pair.get("fg") and pair.get("bg"):
            fg_rgb = parse_color_to_srgb(str(pair["fg"]))
            bg_rgb = parse_color_to_srgb(str(pair["bg"]))
            if fg_rgb and bg_rgb:
                ratio = contrast_ratio(fg_rgb, bg_rgb)
                floor = 3.0 if pair.get("large") else 4.5
                if ratio < floor:
                    findings.append({
                        "code": "wcag-contrast-failure",
                        "tier": get_rule_tier("wcag-contrast-failure"),
                        "severity": "HARD_FAIL",
                        "selector": "DESIGN.md contrast_pairs",
                        "ratio": round(ratio, 2),
                        "required": floor,
                    })

    for sel, decls in parsed_rules:
        rule_fg: Optional[str] = None
        rule_bg: Optional[str] = None
        is_large_sel = bool(re.search(r"\b(h1|h2|display|hero)\b", sel, re.IGNORECASE))
        is_keyframe = bool(KEYFRAMES_AT_RULE_RE.match(sel))
        safe_sel = sanitize_untrusted_text(sel, max_len=120)

        for prop, val in decls:
            if prop.startswith("--"):
                continue
            val_lower = val.lower()
            safe_val = sanitize_untrusted_text(val, max_len=120)

            if prop in COLOR_PROPS:
                rule_fg = val if prop == "color" else rule_fg
                rule_bg = val if prop in ("background", "background-color") else rule_bg
                val_without_vars = VAR_CALL_RE.sub("", val_lower)
                if tokens_enforced:
                    if HEX_RE.search(val_without_vars) or OKLCH_RE.search(val_without_vars) or RGB_RE.search(val_without_vars):
                        findings.append({
                            "code": "unauthorized-raw-style-token",
                            "tier": get_rule_tier("unauthorized-raw-style-token"),
                            "severity": "HARD_FAIL",
                            "selector": safe_sel,
                            "property": prop,
                            "value": safe_val,
                        })

            if prop == "overflow-x":
                if val_lower.strip() == "clip":
                    has_overflow_x_clip = True
                elif val_lower.strip() == "hidden":
                    findings.append({
                        "code": "css-overflow-x-hidden",
                        "tier": get_rule_tier("css-overflow-x-hidden"),
                        "severity": "HARD_FAIL",
                        "selector": safe_sel,
                        "value": safe_val,
                        "detail": "Use overflow-x: clip instead of overflow-x: hidden",
                    })

            if prop in ("transition", "transition-property"):
                if val_lower.strip() != "none":
                    has_motion_decl = True
                if _TRANSITION_ALL_RE.search(val_lower):
                    findings.append({
                        "code": "css-transition-all",
                        "tier": get_rule_tier("css-transition-all"),
                        "severity": "HARD_FAIL",
                        "selector": safe_sel,
                        "property": prop,
                        "value": safe_val,
                    })
                if _LAYOUT_PROP_TOKEN_RE.search(val_lower):
                    findings.append({
                        "code": "css-layout-animation",
                        "tier": get_rule_tier("css-layout-animation"),
                        "severity": "HARD_FAIL",
                        "selector": safe_sel,
                        "property": prop,
                        "value": safe_val,
                    })

            if prop in ("animation", "animation-name") and val_lower.strip() != "none":
                has_motion_decl = True

            if is_keyframe and prop in LAYOUT_ANIMATED_PROPS:
                findings.append({
                    "code": "css-layout-animation",
                    "tier": get_rule_tier("css-layout-animation"),
                    "severity": "HARD_FAIL",
                    "selector": safe_sel,
                    "property": prop,
                    "value": safe_val,
                })

            if prop == "grid-template-columns" and (has_img or _IMAGE_GRID_SEL_RE.search(sel)):
                if _BARE_1FR_RE.search(val_lower) and not _MINMAX_ZERO_1FR_RE.search(val_lower):
                    findings.append({
                        "code": "css-image-grid-missing-minmax",
                        "tier": get_rule_tier("css-image-grid-missing-minmax"),
                        "severity": "HARD_FAIL",
                        "selector": safe_sel,
                        "value": safe_val,
                    })

            if prop == "text-transform" and "uppercase" in val_lower:
                # Compact uppercase labels in enterprise dashboards are Finish advisory ONLY, never Floor.
                finish_advisories.append({
                    "code": "enterprise-compact-uppercase",
                    "tier": get_rule_tier("enterprise-compact-uppercase"),
                    "severity": "FINISH_ADVISORY",
                    "selector": safe_sel,
                    "detail": "Compact uppercase label noted as non-blocking Finish advisory.",
                })

            if prop in ("backdrop-filter", "-webkit-backdrop-filter") and _BLUR_FUNC_RE.search(val_lower):
                if "effect:glassmorphism" not in allow:
                    warnings.append({
                        "code": "ungrounded-glassmorphism-blur",
                        "tier": get_rule_tier("ungrounded-glassmorphism-blur"),
                        "severity": "WARN_ESCALATE_V2",
                        "selector": safe_sel,
                        "value": safe_val,
                    })

            if prop in FONT_PROPS:
                if "inter" in val_lower and "font:inter" not in allow and is_large_sel:
                    warnings.append({
                        "code": "ungrounded-default-font",
                        "tier": get_rule_tier("ungrounded-default-font"),
                        "severity": "WARN_ESCALATE_V2",
                        "selector": safe_sel,
                        "value": safe_val,
                    })
                elif "roboto" in val_lower and "font:roboto" not in allow and is_large_sel:
                    warnings.append({
                        "code": "ungrounded-default-font",
                        "tier": get_rule_tier("ungrounded-default-font"),
                        "severity": "WARN_ESCALATE_V2",
                        "selector": safe_sel,
                        "value": safe_val,
                    })

            if prop in ("background", "background-image") and "gradient:purple" not in allow:
                resolved_bg = _resolve_var(val, css_vars)
                if PURPLE_GRADIENT_RE.search(resolved_bg) or PURPLE_GRADIENT_REV_RE.search(resolved_bg):
                    warnings.append({
                        "code": "ungrounded-purple-gradient",
                        "tier": get_rule_tier("ungrounded-purple-gradient"),
                        "severity": "WARN_ESCALATE_V2",
                        "selector": safe_sel,
                        "value": safe_val,
                    })

        if rule_fg and rule_bg:
            fg_resolved = _resolve_var(rule_fg, css_vars)
            bg_resolved = _resolve_var(rule_bg, css_vars)
            fg_rgb = parse_color_to_srgb(fg_resolved)
            bg_rgb = parse_color_to_srgb(bg_resolved)
            if fg_rgb and bg_rgb:
                ratio = contrast_ratio(fg_rgb, bg_rgb)
                floor = 3.0 if is_large_sel else 4.5
                if ratio < floor:
                    findings.append({
                        "code": "wcag-contrast-failure",
                        "tier": get_rule_tier("wcag-contrast-failure"),
                        "severity": "HARD_FAIL",
                        "selector": safe_sel,
                        "fg": sanitize_untrusted_text(fg_resolved, max_len=64),
                        "bg": sanitize_untrusted_text(bg_resolved, max_len=64),
                        "ratio": round(ratio, 2),
                        "required": floor,
                    })

    if has_motion_decl and not has_reduced_motion:
        findings.append({
            "code": "css-missing-reduced-motion",
            "tier": get_rule_tier("css-missing-reduced-motion"),
            "severity": "HARD_FAIL",
            "detail": "Motion/transition declared without @media (prefers-reduced-motion) guard",
        })

    # >450-word enterprise dashboard copy is Finish advisory ONLY, never Floor.
    if ext_kind == "html" and visible_words > 450:
        finish_advisories.append({
            "code": "enterprise-copy-over-450-words",
            "tier": get_rule_tier("enterprise-copy-over-450-words"),
            "severity": "FINISH_ADVISORY",
            "word_count": visible_words,
            "detail": "Copy exceeds 450 words; non-blocking Finish advisory for enterprise/dashboard density.",
        })

    # 3-column rounded card grid heuristic (Reflex)
    if (
        "layout:3col-grid" not in allow
        and re.search(r"repeat\(\s*3\s*,", combined_css)
        and re.search(r"\.card\b", combined_css)
        and re.search(r"border-radius\s*:\s*8px", combined_css)
    ):
        warnings.append({
            "code": "ungrounded-3col-card-grid",
            "tier": get_rule_tier("ungrounded-3col-card-grid"),
            "severity": "WARN_ESCALATE_V2",
            "detail": "Detected repeat(3, ...) + .card + border-radius: 8px without allow: [layout:3col-grid]",
        })

    if return_meta:
        derived_guards: Dict[str, Any] = {
            "artifact_kind": ext_kind,
            "has_root_tokens": has_root_tokens,
            "has_reduced_motion": has_reduced_motion,
            "has_focus_style": has_focus_style,
            "has_overflow_x_clip": has_overflow_x_clip,
            "has_design_md": bool(design.get("active")),
            "has_semantic_landmark": has_semantic_landmark,
        }
        return findings, warnings, finish_advisories, derived_guards
    return findings, warnings


def _audit_pptx_text_frame(
    text_frame: Any,
    slide_idx: int,
    bg_hex: Optional[str],
    design: Dict[str, Any],
    allow: Set[str],
    text_chunks: List[str],
    hex_tokens_seen: Set[str],
    findings: List[Dict[str, Any]],
    warnings: List[Dict[str, Any]],
) -> None:
    """Inspect all paragraphs and runs in a PPTX text frame (shape, table cell, or notes)."""
    for para in text_frame.paragraphs:
        for run in para.runs:
            if run.text:
                text_chunks.append(run.text)
            font_name = (run.font.name or "").strip()
            font_size_pt = run.font.size.pt if run.font.size else 14.0
            is_large = font_size_pt >= 18.0
            if font_name:
                fl = font_name.lower()
                safe_font = sanitize_untrusted_text(font_name, max_len=64)
                if is_large and fl in ("inter", "roboto") and f"font:{fl}" not in allow:
                    warnings.append({
                        "code": "ungrounded-default-font",
                        "tier": get_rule_tier("ungrounded-default-font"),
                        "severity": "WARN_ESCALATE_V2",
                        "slide": slide_idx,
                        "font": safe_font,
                    })
                if design["active"] and design["allowed_fonts"] and fl not in design["allowed_fonts"]:
                    findings.append({
                        "code": "unauthorized-pptx-font",
                        "tier": get_rule_tier("unauthorized-pptx-font"),
                        "severity": "HARD_FAIL",
                        "slide": slide_idx,
                        "font": safe_font,
                    })
            try:
                if run.font.color and run.font.color.rgb:
                    fg_hex = f"#{str(run.font.color.rgb).lower()}"
                    hex_tokens_seen.add(fg_hex)
                    if design["active"] and design["allowed_colors"] and fg_hex not in design["allowed_colors"]:
                        findings.append({
                            "code": "unauthorized-raw-style-token",
                            "tier": get_rule_tier("unauthorized-raw-style-token"),
                            "severity": "HARD_FAIL",
                            "slide": slide_idx,
                            "color": fg_hex,
                        })
                    if bg_hex:
                        fg_rgb = hex_to_srgb(fg_hex)
                        bg_rgb = hex_to_srgb(bg_hex)
                        if fg_rgb and bg_rgb:
                            ratio = contrast_ratio(fg_rgb, bg_rgb)
                            floor = 3.0 if is_large else 4.5
                            if ratio < floor:
                                findings.append({
                                    "code": "wcag-contrast-failure",
                                    "tier": get_rule_tier("wcag-contrast-failure"),
                                    "severity": "HARD_FAIL",
                                    "slide": slide_idx,
                                    "fg": fg_hex,
                                    "bg": bg_hex,
                                    "ratio": round(ratio, 2),
                                    "required": floor,
                                })
            except (AttributeError, ValueError, TypeError):
                pass


def audit_pptx(
    target: Path,
    design: Dict[str, Any],
    patterns: List[Dict[str, Any]],
    *,
    return_meta: bool = False,
) -> Any:
    validate_pptx_archive(target)
    prs = Presentation(str(target))
    text_chunks: List[str] = []
    hex_tokens_seen: Set[str] = set()
    findings: List[Dict[str, Any]] = []
    warnings: List[Dict[str, Any]] = []
    finish_advisories: List[Dict[str, Any]] = []
    allow = design["allow"]

    for slide_idx, slide in enumerate(prs.slides, start=1):
        slide_bg_hex: Optional[str] = None
        try:
            if slide.background.fill.type == 1 and slide.background.fill.fore_color.rgb:
                slide_bg_hex = f"#{str(slide.background.fill.fore_color.rgb).lower()}"
                hex_tokens_seen.add(slide_bg_hex)
        except (AttributeError, ValueError, TypeError):
            pass

        for shape in slide.shapes:
            shape_bg_hex = slide_bg_hex
            try:
                if shape.fill.type == 1 and shape.fill.fore_color.rgb:
                    shape_bg_hex = f"#{str(shape.fill.fore_color.rgb).lower()}"
                    hex_tokens_seen.add(shape_bg_hex)
            except (AttributeError, ValueError, TypeError):
                pass

            if shape.has_text_frame:
                _audit_pptx_text_frame(
                    shape.text_frame, slide_idx, shape_bg_hex,
                    design, allow, text_chunks, hex_tokens_seen, findings, warnings,
                )
            if shape.has_table:
                for row in shape.table.rows:
                    for cell in row.cells:
                        cell_bg_hex = shape_bg_hex
                        try:
                            if cell.fill.type == 1 and cell.fill.fore_color.rgb:
                                cell_bg_hex = f"#{str(cell.fill.fore_color.rgb).lower()}"
                                hex_tokens_seen.add(cell_bg_hex)
                        except (AttributeError, ValueError, TypeError):
                            pass
                        _audit_pptx_text_frame(
                            cell.text_frame, slide_idx, cell_bg_hex,
                            design, allow, text_chunks, hex_tokens_seen, findings, warnings,
                        )

        try:
            if slide.has_notes_slide and slide.notes_slide.notes_text_frame:
                _audit_pptx_text_frame(
                    slide.notes_slide.notes_text_frame, slide_idx, None,
                    design, allow, text_chunks, hex_tokens_seen, findings, warnings,
                )
        except (AttributeError, ValueError, TypeError):
            pass

    blob = "\n".join(text_chunks) + "\n" + " ".join(sorted(hex_tokens_seen))
    findings.extend(check_deterministic_rejected(blob, "pptx", patterns))

    if return_meta:
        derived_guards: Dict[str, Any] = {
            "artifact_kind": "pptx",
            "has_root_tokens": False,
            "has_reduced_motion": False,
            "has_focus_style": False,
            "has_overflow_x_clip": False,
            "has_design_md": bool(design.get("active")),
            "has_semantic_landmark": len(prs.slides) > 0,
        }
        return findings, warnings, finish_advisories, derived_guards
    return findings, warnings


def main() -> int:
    parser = argparse.ArgumentParser(description="Visual Craft V1/V2 3-Tier Design Compliance Gate")
    parser.add_argument("--target", required=True, help="Path to HTML, CSS, or PPTX artifact")
    parser.add_argument("--design-md", default=None, help="Optional path to DESIGN.md")
    parser.add_argument("--rejected-patterns", default=str(DEFAULT_REJECTED))
    parser.add_argument(
        "--waivers",
        default=None,
        help="Optional path to external human-authored Reflex waivers JSON (outside target, scratch, build, output, temp, and cwd dirs)",
    )
    parser.add_argument(
        "--brief",
        default=None,
        help="Optional path to external human brief file (<=65536 B raw bounded read, outside excluded dirs) for brief_sha256 binding",
    )
    parser.add_argument(
        "--brief-hash",
        default=None,
        help="Main-computed lowercase 64-hex SHA-256 of an external human brief outside executor-writable paths (never agent-supplied)",
    )
    parser.add_argument(
        "--allow-inline-script",
        action="store_true",
        help="Allow non-JSON inline <script> in interactive viz templates",
    )
    parser.add_argument("--json", action="store_true", help="Emit structured JSON report")
    args = parser.parse_args()

    waiver_count = 0
    house_style_flagged = False
    waived_codes: List[str] = []
    waived_warning_count = 0
    prose_anchor_floor_bans: List[str] = []
    finish_advisories: List[Dict[str, Any]] = []

    try:
        # Always validate --brief-hash format even when --waivers is omitted.
        if args.brief_hash is not None:
            _validate_sha256_lower(args.brief_hash, "--brief-hash")

        target = validate_no_symlink_path(
            Path(args.target), must_exist=True, allowed_suffixes=(".html", ".htm", ".css", ".pptx")
        )
        design_path = (
            validate_no_symlink_path(Path(args.design_md), must_exist=True, allowed_suffixes=(".md",))
            if args.design_md
            else None
        )
        rejected_roots = (
            (DEFAULT_REJECTED.parent,)
            if os.path.abspath(str(args.rejected_patterns)) == os.path.abspath(str(DEFAULT_REJECTED))
            else None
        )
        rejected_path = validate_no_symlink_path(
            Path(args.rejected_patterns),
            must_exist=True,
            allowed_suffixes=(".yaml", ".yml"),
            allowed_roots=rejected_roots,
        )
        design = parse_design_md(design_path)
        patterns = load_rejected_patterns(rejected_path)
        prose_anchor_floor_bans = get_floor_prose_bans(patterns)

        suffix = target.suffix.lower()
        if suffix in (".html", ".htm", ".css"):
            raw_bytes, _ = _open_regular_nofollow_bounded(target, max_bytes=MAX_TARGET_TEXT_BYTES)
            target_sha256 = hashlib.sha256(raw_bytes).hexdigest()
            raw_text = raw_bytes.decode("utf-8", errors="strict")
            findings, warnings, finish_advisories, derived_guards = audit_html_css(
                target,
                design,
                patterns,
                allow_inline_script=bool(args.allow_inline_script),
                raw_text_override=raw_text,
                return_meta=True,
            )
        else:
            target_sha256 = _compute_file_sha256_nofollow(target)
            findings, warnings, finish_advisories, derived_guards = audit_pptx(
                target,
                design,
                patterns,
                return_meta=True,
            )

        if args.waivers is not None:
            waiver_res = validate_external_waivers(
                waivers_arg=args.waivers,
                brief_arg=args.brief,
                brief_hash_arg=args.brief_hash,
                target_path=target,
                target_sha256=target_sha256,
                derived_guards=derived_guards,
            )
            waived_ids: Set[str] = waiver_res["waived_gate_ids"]
            waiver_count = int(waiver_res["waiver_count"])
            house_style_flagged = bool(waiver_res["house_style_flagged"])
            waived_codes = sorted(waived_ids)

            if waived_ids:
                kept_warnings: List[Dict[str, Any]] = []
                for w in warnings:
                    wcode = str(w.get("code") or "").lower()
                    wtier = get_rule_tier(wcode)
                    if wtier == "reflex" and wcode in waived_ids:
                        waived_warning_count += 1
                    else:
                        kept_warnings.append(w)
                warnings = kept_warnings

                kept_findings: List[Dict[str, Any]] = []
                for f in findings:
                    fcode = str(f.get("code") or "").lower()
                    ftier = str(f.get("tier") or get_rule_tier(fcode))
                    if ftier == "reflex" and fcode in waived_ids:
                        waived_warning_count += 1
                    else:
                        kept_findings.append(f)
                findings = kept_findings
    except (
        ValueError,
        FileNotFoundError,
        OSError,
        UnicodeDecodeError,
        yaml.YAMLError,
        re.error,
        zipfile.BadZipFile,
        KeyError,
        *_PPTX_PARSE_EXCEPTIONS,
    ) as exc:
        print(json.dumps({
            "status": "FAIL",
            "tier": "floor",
            "error": sanitize_untrusted_text(str(exc), max_len=240),
            "waiver_count": 0,
            "house_style_flagged": False,
            "hnd04_projection": {"waiver_count": 0, "house_style_flagged": False},
        }))
        return 1

    # Ensure every finding/warning/advisory carries an immutable tier tag.
    for f in findings:
        f["tier"] = str(f.get("tier") or get_rule_tier(f.get("code")))
    for w in warnings:
        w["tier"] = str(w.get("tier") or get_rule_tier(w.get("code")))
    for a in finish_advisories:
        a["tier"] = "finish"

    findings_truncated = len(findings) > MAX_FINDINGS
    if findings_truncated:
        findings = findings[:MAX_FINDINGS]

    has_blocking = any(f.get("tier") in ("floor", "reflex") for f in findings)
    has_reflex_warn = any(w.get("tier") == "reflex" for w in warnings)

    if has_blocking:
        status = "FAIL"
        exit_code = 1
    elif has_reflex_warn:
        status = "WARN_ESCALATE_V2"
        exit_code = 2
    else:
        status = "PASS"
        exit_code = 0

    tier_counts = {
        "floor": sum(1 for f in findings if f.get("tier") == "floor"),
        "reflex": sum(1 for f in findings if f.get("tier") == "reflex")
        + sum(1 for w in warnings if w.get("tier") == "reflex"),
        "finish": len(finish_advisories),
    }
    report: Dict[str, Any] = {
        "status": status,
        "target": str(target),
        "design_md": args.design_md,
        "finding_count": len(findings),
        "findings_truncated": findings_truncated,
        "warning_count": len(warnings),
        "finish_advisory_count": len(finish_advisories),
        "tier_counts": tier_counts,
        "waiver_count": waiver_count,
        "waived_warning_count": waived_warning_count,
        "waived_codes": waived_codes,
        "house_style_flagged": house_style_flagged,
        "prose_anchor_floor_bans": prose_anchor_floor_bans,
        "hnd04_projection": {
            "waiver_count": waiver_count,
            "house_style_flagged": house_style_flagged,
        },
        "findings": findings,
        "warnings": warnings,
        "finish_advisories": finish_advisories,
    }
    print(json.dumps(report, indent=2))
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
