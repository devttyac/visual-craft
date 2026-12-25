#!/usr/bin/env python3
"""Deterministic V1 rendered perception, web probes, redesign preservation & 8-state component audit.

Exit codes:
  0  PASS
  1  FAIL (Floor perception defect, off-slide/overlap/clipping, dropped redesign item, missing state, or error)
  2  WARN (non-blocking declared webfont load warning with zero FAIL findings)
"""

from __future__ import annotations

import argparse
import errno
import hashlib
import html.parser
import http.client
import io
import json
import math
import os
import re
import sys
import tempfile
import time
import urllib.parse
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from PIL import Image, ImageStat
from pptx import Presentation

from visual_craft.render_capture import (
    COMPONENT_STATES,
    HTML_SUFFIXES,
    MAX_RESPONSE_BYTES,
    probe_media,
    render_html_to_pngs,
    render_media_to_keyframes,
    render_pptx_to_pngs,
    render_url_to_pngs,
    stitch_reference_comparison,
)
from visual_craft.vc_common import (
    MAX_IMAGE_PIXELS,
    _open_regular_nofollow_bounded,
    _strip_css_comments_linear,
    _validate_no_symlink_components_lstat,
    create_ephemeral_scratch_dir,
    project_redesign_inventory_for_hnd04,
    sanitize_redesign_inventory,
    sanitize_untrusted_text,
    validate_loopback_target_url,
    validate_no_symlink_path,
    validate_pptx_archive,
)

IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp")
MEDIA_SUFFIXES = (".mp4", ".webm", ".gif")
MAX_IMAGE_BYTES = 15 * 1024 * 1024
MAX_GIF_BYTES = 15 * 1024 * 1024
MAX_VIDEO_BYTES = 50 * 1024 * 1024
MAX_HTML_BYTES = 2 * 1024 * 1024
MIN_IMAGE_SHORT_EDGE = 512
MIN_NONBLANK_STDDEV = 2.0
MAX_GIF_DURATION_SEC = 15.0
MAX_VIDEO_DURATION_SEC = 60.0
MIN_MEDIA_FPS = 8.0
MIN_FOCUS_LUMA_DELTA = 65
MAX_FINDINGS_PER_PROBE = 30
MAX_COPY_PARITY_SAMPLES = 10
MAX_URL_PART_LEN = 160
MAX_SELECTOR_LEN = 80
MAX_FONT_LEN = 80
MAX_SNIPPET_LEN = 160
MAX_REDESIGN_ITEMS = 256

_ALLOWED_INVISIBLE_REASONS = frozenset({"zero-rect", "visibility-hidden", "opacity-near-zero"})
_ALLOWED_FONT_STATUSES = frozenset({"error", "missing", "unloaded"})
_ALLOWED_BLOCK_KINDS = frozenset({
    "method",
    "scheme",
    "off-origin-or-invalid",
    "oversized-content-length",
    "redirect-bad-location",
    "redirect-hop-limit",
    "redirect-off-origin",
    "oversized-body",
    "fetch-error",
    "websocket",
    "main-frame-violation",
    "subframe-violation",
    "disallowed-scheme",
    "non-file-scheme",
    "file-netloc-refused",
    "control-or-backslash",
    "percent-encoded-traversal",
    "encoded-control-or-backslash",
    "dot-segment-traversal",
    "symlink-component-refused",
    "realpath-error",
    "target-symlink-refused",
    "outside-target-dir",
    "directory-refused",
    "hidden-segment-refused",
    "asset-stat-failed",
    "asset-symlink-refused",
    "disallowed-static-ext",
    "response-too-large",
    "non-regular-file",
    "file-open-failed",
})
_ALLOWED_URL_SCHEMES = frozenset({"http", "https", "file"})

_NAMED_COLORS: Dict[str, Tuple[float, float, float, float]] = {
    "transparent": (0.0, 0.0, 0.0, 0.0),
    "black": (0.0, 0.0, 0.0, 1.0),
    "white": (255.0, 255.0, 255.0, 1.0),
    "red": (255.0, 0.0, 0.0, 1.0),
    "green": (0.0, 128.0, 0.0, 1.0),
    "blue": (0.0, 0.0, 255.0, 1.0),
    "gray": (128.0, 128.0, 128.0, 1.0),
    "grey": (128.0, 128.0, 128.0, 1.0),
    "silver": (192.0, 192.0, 192.0, 1.0),
    "yellow": (255.0, 255.0, 0.0, 1.0),
    "cyan": (0.0, 255.0, 255.0, 1.0),
    "magenta": (255.0, 0.0, 255.0, 1.0),
    "navy": (0.0, 0.0, 128.0, 1.0),
    "maroon": (128.0, 0.0, 0.0, 1.0),
    "olive": (128.0, 128.0, 0.0, 1.0),
    "purple": (128.0, 0.0, 128.0, 1.0),
    "teal": (0.0, 128.0, 128.0, 1.0),
    "orange": (255.0, 165.0, 0.0, 1.0),
    "whitesmoke": (245.0, 245.0, 245.0, 1.0),
}

_RGB_RE = re.compile(
    r"^rgba?\(\s*([\d.]+)(%?)[,\s]+([\d.]+)(%?)[,\s]+([\d.]+)(%?)(?:\s*[,/]\s*([\d.]+)(%?))?\s*\)\Z",
    re.IGNORECASE,
)
_HSL_RE = re.compile(
    r"^hsla?\(\s*([-\d.]+)(?:deg)?[,\s]+([\d.]+)%[,\s]+([\d.]+)%(?:\s*[,/]\s*([\d.]+)(%?))?\s*\)\Z",
    re.IGNORECASE,
)
_HEX_ANY_RE = re.compile(r"^#([0-9a-fA-F]{3}|[0-9a-fA-F]{4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})\Z")
_OKLCH_ALPHA_RE = re.compile(r"^oklch\([^)]*/\s*([\d.]+)(%?)\s*\)\Z", re.IGNORECASE)
_NUM_UNIT_RE = re.compile(r"^\s*(-?\d+(?:\.\d+)?|\.\d+)\s*([a-z%]*)\s*\Z", re.IGNORECASE)
_ZERO_NUM = r"[+-]?(?:0+(?:\.0*)?|\.0+)"
_ANY_NUM = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)"
_SCALE_ZERO_RE = re.compile(
    rf"\b(?:scale\(\s*{_ZERO_NUM}\s*(?:,\s*{_ANY_NUM}\s*)?\)|"
    rf"scale\(\s*{_ANY_NUM}\s*,\s*{_ZERO_NUM}\s*\)|"
    rf"scale[xyz]\(\s*{_ZERO_NUM}\s*\)|"
    rf"scale3d\(\s*{_ZERO_NUM}\s*,|"
    rf"scale3d\(\s*{_ANY_NUM}\s*,\s*{_ZERO_NUM}\s*,|"
    rf"scale3d\(\s*{_ANY_NUM}\s*,\s*{_ANY_NUM}\s*,\s*{_ZERO_NUM}\s*\)|"
    rf"matrix\(\s*{_ZERO_NUM}\s*,\s*{_ZERO_NUM}\s*,\s*{_ZERO_NUM}\s*,\s*{_ZERO_NUM}\s*,)",
    re.IGNORECASE,
)
_CLIP_PATH_INSET_RE = re.compile(r"\binset\(\s*([^)]*)\)", re.IGNORECASE)
_CLIP_PATH_HIDE_RE = re.compile(
    r"(?:circle\(\s*0(?:px|%|em|rem)?\s*(?:at|\))|"
    r"ellipse\(\s*0(?:px|%|em|rem)?|polygon\(\s*0(?:px|%)?\s+0(?:px|%)?\s*(?:,\s*0(?:px|%)?\s+0(?:px|%)?)*\s*\)|"
    r"rect\(\s*0(?:px)?[\s,]+0(?:px)?[\s,]+0(?:px)?[\s,]+0(?:px)?\s*\))",
    re.IGNORECASE,
)
_LEGACY_CLIP_HIDE_RE = re.compile(
    r"^rect\(\s*(?:0|1)(?:px)?[\s,]+(?:0|1)(?:px)?[\s,]+(?:0|1)(?:px)?[\s,]+(?:0|1)(?:px)?\s*\)\Z",
    re.IGNORECASE,
)
_EVENT_HANDLER_ATTR_RE = re.compile(r"^on[a-z][a-z0-9_]{0,31}\Z", re.IGNORECASE)
_SR_ONLY_CLASS_RE = re.compile(r"^(?:sr-only|visually-hidden|screen-reader-only|screenreader-only|a11y-hidden)\Z", re.IGNORECASE)
_FONT_FACE_BLOCK_RE = re.compile(r"@font-face\s*\{([^}]*)\}", re.IGNORECASE | re.DOTALL)
_FONT_FAMILY_DECL_RE = re.compile(r"font-family\s*:\s*([^;}]+)", re.IGNORECASE)
_STYLE_TAG_RE = re.compile(r"<style\b[^>]*>(.*?)</style\s*>", re.IGNORECASE | re.DOTALL)
_CLAIM_DIGIT_RE = re.compile(r"\d")
_DANGEROUS_HREF_RE = re.compile(r"^\s*(?:javascript|vbscript|data)\s*:", re.IGNORECASE)
_HIDDEN_SKIP_TAGS = frozenset({"script", "style", "noscript", "template", "head", "title", "meta", "link"})


def _san(val: Any, max_len: int = 120) -> str:
    """Apply vc_common.sanitize_untrusted_text (NFKC, Cf/Tag strip, delimiter/angle escape, bounded cap)."""
    return sanitize_untrusted_text(val, max_len=max_len)


def _san_enum(val: Any, allowed: frozenset[str], default: str = "other") -> str:
    norm = str(val or "").strip().lower()
    return norm if norm in allowed else default


def _san_url_components(raw_url: Any, max_len: int = MAX_URL_PART_LEN) -> Dict[str, str]:
    """Split URL and sanitize scheme/netloc/path/query/fragment individually (incl. decoded form)."""
    s = str(raw_url or "")
    parsed = urllib.parse.urlsplit(s)
    scheme_norm = parsed.scheme.lower()
    safe_scheme = scheme_norm if scheme_norm in _ALLOWED_URL_SCHEMES else "other"

    def _clean_part(part: str) -> str:
        # Decode percent-encoding once before sanitizing so encoded breakouts cannot pass through.
        candidate = urllib.parse.unquote(part) if "%" in part else part
        return _san(candidate, max_len=max_len)

    return {
        "scheme": safe_scheme,
        "netloc": _clean_part(parsed.netloc),
        "path": _clean_part(parsed.path),
        "query": _clean_part(parsed.query),
        "fragment": _clean_part(parsed.fragment),
    }


def _san_detail_with_urls(val: Any, max_len: int = 200) -> str:
    """Sanitize network error / detail strings, neutralizing raw and percent-decoded URL query/fragment payloads."""
    raw = str(val or "")
    if "%" in raw:
        raw = urllib.parse.unquote(raw)
    return _san(raw, max_len=max_len)


def _sanitize_security_events_hnd03(raw_events: Any) -> Dict[str, Any]:
    if not isinstance(raw_events, dict):
        return {}
    clean: Dict[str, Any] = {}
    for k, v in raw_events.items():
        lk = _san(str(k), max_len=64)
        if lk == "blocked_samples" and isinstance(v, list):
            samples: List[Dict[str, str]] = []
            for entry in v[:20]:
                if not isinstance(entry, dict):
                    continue
                samples.append({
                    "kind": _san_enum(entry.get("kind"), _ALLOWED_BLOCK_KINDS, default="other"),
                    "detail": _san_detail_with_urls(entry.get("detail"), max_len=160),
                })
            clean["blocked_samples"] = samples
        elif isinstance(v, bool):
            clean[lk] = v
        elif isinstance(v, int):
            clean[lk] = max(0, v)
        elif isinstance(v, str):
            clean[lk] = _san_detail_with_urls(v, max_len=160)
    return clean


def _sanitize_web_probes_hnd03(raw_probes: Any) -> Dict[str, Any]:
    """Sanitize every string emitted inside web_probes before HND-03 output."""
    if not isinstance(raw_probes, dict):
        return {}
    out: Dict[str, Any] = {}

    contrast = raw_probes.get("contrast")
    if isinstance(contrast, dict):
        c_items = []
        for it in (contrast.get("items") or [])[:60]:
            if not isinstance(it, dict):
                continue
            entry: Dict[str, Any] = {
                "tag": _san(it.get("tag"), max_len=24),
                "selector": _san(it.get("selector"), max_len=MAX_SELECTOR_LEN),
                "text_preview": _san(it.get("text_preview"), max_len=80),
                "font_size_px": _safe_float(it.get("font_size_px"), 0.0),
                "font_weight": _safe_int(it.get("font_weight"), 400),
                "font_family": _san(it.get("font_family"), max_len=MAX_FONT_LEN),
                "is_large": bool(it.get("is_large")),
                "threshold": _safe_float(it.get("threshold"), 4.5),
                "contrast_ratio": _safe_float(it.get("contrast_ratio"), 0.0),
                "passes": bool(it.get("passes")),
            }
            for rgb_k in ("fg_rgb", "bg_rgb"):
                rv = it.get(rgb_k)
                if isinstance(rv, list) and len(rv) == 3:
                    entry[rgb_k] = [_safe_int(c, 0) for c in rv]
            if "rule_snippet" in it and it.get("rule_snippet") is not None:
                entry["rule_snippet"] = _san(it.get("rule_snippet"), max_len=MAX_SNIPPET_LEN)
            c_items.append(entry)
        out["contrast"] = {
            "total_checked": _safe_int(contrast.get("total_checked"), 0),
            "failing_count": _safe_int(contrast.get("failing_count"), 0),
            "min_ratio": _safe_float(contrast.get("min_ratio"), None),
            "items": c_items,
        }

    focus = raw_probes.get("focus_visible")
    if isinstance(focus, dict):
        f_items = []
        for it in (focus.get("items") or [])[:20]:
            if not isinstance(it, dict):
                continue
            f_entry: Dict[str, Any] = {
                "tag": _san(it.get("tag"), max_len=24),
                "selector": _san(it.get("selector"), max_len=MAX_SELECTOR_LEN),
                "focus_visible_matched": bool(it.get("focus_visible_matched")),
                "outline_style": _san(it.get("outline_style"), max_len=32),
                "outline_width_px": _safe_float(it.get("outline_width_px"), 0.0),
                "outline_color": _san(it.get("outline_color"), max_len=48),
                "box_shadow": _san(it.get("box_shadow"), max_len=100),
                "has_css_indicator": bool(it.get("has_css_indicator")),
                "changed_pixels": _safe_int(it.get("changed_pixels"), 0),
                "max_luma_delta": _safe_int(it.get("max_luma_delta"), 0),
                "has_pixel_diff": bool(it.get("has_pixel_diff")),
                "has_indicator": bool(it.get("has_indicator"))
                if "has_indicator" in it
                else bool(it.get("has_css_indicator") or it.get("has_pixel_diff")),
            }
            if "outline_contrast_ratio" in it and it.get("outline_contrast_ratio") is not None:
                f_entry["outline_contrast_ratio"] = _safe_float(it.get("outline_contrast_ratio"), 0.0)
            if "rule_snippet" in it and it.get("rule_snippet") is not None:
                f_entry["rule_snippet"] = _san(it.get("rule_snippet"), max_len=MAX_SNIPPET_LEN)
            f_items.append(f_entry)
        out["focus_visible"] = {
            "interactive_count": _safe_int(focus.get("interactive_count"), 0),
            "tested_count": _safe_int(focus.get("tested_count"), 0),
            "missing_indicator_count": _safe_int(focus.get("missing_indicator_count"), 0),
            "items": f_items,
        }

    occ = raw_probes.get("occlusion")
    if isinstance(occ, dict):
        out["occlusion"] = {
            "checked_count": _safe_int(occ.get("checked_count"), 0),
            "occluded_count": _safe_int(occ.get("occluded_count"), 0),
            "invisible_count": _safe_int(occ.get("invisible_count"), 0),
            "overlap_count": _safe_int(occ.get("overlap_count"), 0),
            "occluded": [
                {
                    "tag": _san(it.get("tag"), max_len=24),
                    "selector": _san(it.get("selector"), max_len=MAX_SELECTOR_LEN),
                    "occluded_by_tag": _san(it.get("occluded_by_tag"), max_len=24),
                    "occluded_by_selector": _san(it.get("occluded_by_selector"), max_len=MAX_SELECTOR_LEN),
                    "cx": _safe_int(it.get("cx"), 0),
                    "cy": _safe_int(it.get("cy"), 0),
                }
                for it in (occ.get("occluded") or [])[:MAX_FINDINGS_PER_PROBE]
                if isinstance(it, dict)
            ],
            "invisible": [
                {
                    "tag": _san(it.get("tag"), max_len=24),
                    "selector": _san(it.get("selector"), max_len=MAX_SELECTOR_LEN),
                    "reason": _san_enum(it.get("reason"), _ALLOWED_INVISIBLE_REASONS, default="other"),
                }
                for it in (occ.get("invisible") or [])[:MAX_FINDINGS_PER_PROBE]
                if isinstance(it, dict)
            ],
            "overlaps": [
                {
                    "a": _san(it.get("a"), max_len=MAX_SELECTOR_LEN),
                    "b": _san(it.get("b"), max_len=MAX_SELECTOR_LEN),
                    "overlap_w": _safe_int(it.get("overlap_w"), 0),
                    "overlap_h": _safe_int(it.get("overlap_h"), 0),
                }
                for it in (occ.get("overlaps") or [])[:MAX_FINDINGS_PER_PROBE]
                if isinstance(it, dict)
            ],
        }

    parity = raw_probes.get("copy_parity")
    if isinstance(parity, dict):
        out["copy_parity"] = {
            "desktop_count": _safe_int(parity.get("desktop_count"), 0),
            "mobile_count": _safe_int(parity.get("mobile_count"), 0),
            "desktop_chars": _safe_int(parity.get("desktop_chars"), 0),
            "mobile_chars": _safe_int(parity.get("mobile_chars"), 0),
            "truncated": bool(parity.get("truncated")),
            "missing_on_mobile_count": _safe_int(parity.get("missing_on_mobile_count"), 0),
            "missing_on_desktop_count": _safe_int(parity.get("missing_on_desktop_count"), 0),
            "missing_on_mobile": [_san(x, max_len=120) for x in (parity.get("missing_on_mobile") or [])[:MAX_COPY_PARITY_SAMPLES]],
            "missing_on_desktop": [_san(x, max_len=120) for x in (parity.get("missing_on_desktop") or [])[:MAX_COPY_PARITY_SAMPLES]],
            "parity_ratio": _safe_float(parity.get("parity_ratio"), 1.0),
        }

    fonts = raw_probes.get("fonts")
    if isinstance(fonts, dict):
        out["fonts"] = {
            "loaded": [_san(x, max_len=MAX_FONT_LEN) for x in (fonts.get("loaded") or [])[:40]],
            "failed": [
                {
                    "family": _san(x.get("family"), max_len=MAX_FONT_LEN),
                    "status": _san_enum(x.get("status"), _ALLOWED_FONT_STATUSES, default="error"),
                }
                for x in (fonts.get("failed") or [])[:40]
                if isinstance(x, dict)
            ],
            "missing_families": [_san(x, max_len=MAX_FONT_LEN) for x in (fonts.get("missing_families") or [])[:40]],
            "total_loaded": _safe_int(fonts.get("total_loaded"), 0),
            "total_failed": _safe_int(fonts.get("total_failed"), 0),
            "total_missing": _safe_int(fonts.get("total_missing"), 0),
        }

    fold = raw_probes.get("above_the_fold")
    if isinstance(fold, dict):
        def _clean_fold_el(el: Any) -> Optional[Dict[str, Any]]:
            if not isinstance(el, dict):
                return None
            return {
                "tag": _san(el.get("tag"), max_len=24),
                "text": _san(el.get("text"), max_len=80),
                "top": _safe_int(el.get("top"), 0),
                "bottom": _safe_int(el.get("bottom"), 0),
                "left": _safe_int(el.get("left"), 0),
                "right": _safe_int(el.get("right"), 0),
                "in_viewport": bool(el.get("in_viewport")),
                "clipped_bottom": bool(el.get("clipped_bottom")),
                "clipped_right": bool(el.get("clipped_right")),
            }

        vp = fold.get("viewport") if isinstance(fold.get("viewport"), dict) else {}
        out["above_the_fold"] = {
            "viewport": {
                "width": _safe_int(vp.get("width"), 1280),
                "height": _safe_int(vp.get("height"), 800),
            },
            "headline_found": bool(fold.get("headline_found")),
            "headline_fit": bool(fold.get("headline_fit")),
            "headline": _clean_fold_el(fold.get("headline")),
            "cta_found": bool(fold.get("cta_found")),
            "cta_fit": bool(fold.get("cta_fit")),
            "cta": _clean_fold_el(fold.get("cta")),
        }

    # Propagate any extra network_error / url / rule_snippet fields cleanly sanitized.
    for net_k in ("network_error", "error", "reason"):
        if net_k in raw_probes and raw_probes.get(net_k) is not None:
            out[net_k] = _san_detail_with_urls(raw_probes.get(net_k), max_len=200)
    if "rule_snippet" in raw_probes and raw_probes.get("rule_snippet") is not None:
        out["rule_snippet"] = _san(raw_probes.get("rule_snippet"), max_len=MAX_SNIPPET_LEN)
    if "url" in raw_probes and raw_probes.get("url") is not None:
        out["url"] = _san_url_components(raw_probes.get("url"))

    return out


def _safe_int(val: Any, default: int = 0) -> int:
    if isinstance(val, bool) or val is None:
        return default
    try:
        return int(val)
    except (TypeError, ValueError):
        return default


def _is_dangerous_href(raw_href: str) -> bool:
    """Strip ASCII tab/LF/CR and leading C0/space bytes before scheme check (matches browser URL parsing)."""
    cleaned = raw_href.replace("\t", "").replace("\n", "").replace("\r", "")
    cleaned = cleaned.lstrip("".join(chr(c) for c in range(0x21)) + "\x7f")
    return bool(_DANGEROUS_HREF_RE.match(cleaned))


def _is_clip_path_hidden(clip_path: str) -> bool:
    """Return True if clip-path collapses the element via inset(...) >=100% or zero-area shapes."""
    if _CLIP_PATH_HIDE_RE.search(clip_path):
        return True
    for im in _CLIP_PATH_INSET_RE.finditer(clip_path):
        inner = re.split(r"\bround\b", im.group(1), maxsplit=1, flags=re.IGNORECASE)[0].strip()
        toks = inner.split()
        if not (1 <= len(toks) <= 4):
            continue
        parsed: List[Optional[float]] = []
        for tok in toks:
            tm = _NUM_UNIT_RE.fullmatch(tok)
            if not tm:
                parsed.append(None)
                continue
            val = float(tm.group(1))
            unit = tm.group(2).lower()
            if unit == "%":
                parsed.append(val)
            elif val == 0.0:
                parsed.append(0.0)
            else:
                parsed.append(None)
        if len(parsed) == 1:
            t = r = b = l = parsed[0]
        elif len(parsed) == 2:
            t = b = parsed[0]
            r = l = parsed[1]
        elif len(parsed) == 3:
            t = parsed[0]
            r = l = parsed[1]
            b = parsed[2]
        else:
            t, r, b, l = parsed
        if any(side is not None and side >= 100.0 for side in (t, r, b, l)):
            return True
        if t is not None and b is not None and (t + b) >= 100.0:
            return True
        if l is not None and r is not None and (l + r) >= 100.0:
            return True
    return False


def _safe_float(val: Any, default: Optional[float] = 0.0) -> Any:
    if isinstance(val, bool) or val is None:
        return default
    try:
        f = float(val)
        return round(f, 4) if math.isfinite(f) else default
    except (TypeError, ValueError):
        return default


def _parse_css_color_rgba(value: Any) -> Optional[Tuple[float, float, float, float]]:
    if value is None:
        return None
    s = str(value).strip().lower()
    if not s:
        return None
    if s in _NAMED_COLORS:
        return _NAMED_COLORS[s]
    mh = _HEX_ANY_RE.fullmatch(s)
    if mh:
        h = mh.group(1)
        if len(h) == 3:
            return (float(int(h[0] * 2, 16)), float(int(h[1] * 2, 16)), float(int(h[2] * 2, 16)), 1.0)
        if len(h) == 4:
            return (
                float(int(h[0] * 2, 16)),
                float(int(h[1] * 2, 16)),
                float(int(h[2] * 2, 16)),
                int(h[3] * 2, 16) / 255.0,
            )
        if len(h) == 6:
            return (float(int(h[0:2], 16)), float(int(h[2:4], 16)), float(int(h[4:6], 16)), 1.0)
        return (
            float(int(h[0:2], 16)),
            float(int(h[2:4], 16)),
            float(int(h[4:6], 16)),
            int(h[6:8], 16) / 255.0,
        )
    mr = _RGB_RE.fullmatch(s)
    if mr:
        r_v, r_p, g_v, g_p, b_v, b_p, a_v, a_p = mr.groups()
        r = float(r_v) * 2.55 if r_p else float(r_v)
        g = float(g_v) * 2.55 if g_p else float(g_v)
        b = float(b_v) * 2.55 if b_p else float(b_v)
        a = 1.0 if a_v is None else (float(a_v) / 100.0 if a_p else float(a_v))
        return (max(0.0, min(255.0, r)), max(0.0, min(255.0, g)), max(0.0, min(255.0, b)), max(0.0, min(1.0, a)))
    ms = _HSL_RE.fullmatch(s)
    if ms:
        h_v, s_v, l_v, a_v, a_p = ms.groups()
        h = (float(h_v) % 360.0) / 360.0
        sat = max(0.0, min(1.0, float(s_v) / 100.0))
        lig = max(0.0, min(1.0, float(l_v) / 100.0))
        a = 1.0 if a_v is None else (float(a_v) / 100.0 if a_p else float(a_v))
        if sat == 0.0:
            c_v = lig * 255.0
            return (c_v, c_v, c_v, max(0.0, min(1.0, a)))
        q = lig * (1.0 + sat) if lig < 0.5 else lig + sat - lig * sat
        p = 2.0 * lig - q

        def _hue(t: float) -> float:
            t = t % 1.0
            if t < 1.0 / 6.0:
                return p + (q - p) * 6.0 * t
            if t < 0.5:
                return q
            if t < 2.0 / 3.0:
                return p + (q - p) * (2.0 / 3.0 - t) * 6.0
            return p

        return (_hue(h + 1.0 / 3.0) * 255.0, _hue(h) * 255.0, _hue(h - 1.0 / 3.0) * 255.0, max(0.0, min(1.0, a)))
    return None


def _is_zero_alpha_color(value: Any) -> bool:
    s = str(value or "").strip().lower()
    if not s:
        return False
    if s == "transparent":
        return True
    parsed = _parse_css_color_rgba(s)
    if parsed is not None:
        return parsed[3] <= 0.01
    mo = _OKLCH_ALPHA_RE.fullmatch(s)
    if mo:
        val = float(mo.group(1))
        if mo.group(2):
            val /= 100.0
        return val <= 0.01
    return False


def _blend_rgba(
    top: Tuple[float, float, float, float],
    bot: Tuple[float, float, float, float],
) -> Tuple[float, float, float, float]:
    a = top[3] + bot[3] * (1.0 - top[3])
    if a <= 0.0:
        return (255.0, 255.0, 255.0, 1.0)
    return (
        (top[0] * top[3] + bot[0] * bot[3] * (1.0 - top[3])) / a,
        (top[1] * top[3] + bot[1] * bot[3] * (1.0 - top[3])) / a,
        (top[2] * top[3] + bot[2] * bot[3] * (1.0 - top[3])) / a,
        a,
    )


def _rel_luminance(rgb: Tuple[float, float, float]) -> float:
    def _ch(v: float) -> float:
        s = max(0.0, min(1.0, v / 255.0))
        return s / 12.92 if s <= 0.03928 else ((s + 0.055) / 1.055) ** 2.4

    return 0.2126 * _ch(rgb[0]) + 0.7152 * _ch(rgb[1]) + 0.0722 * _ch(rgb[2])


def _wcag_contrast_ratio(
    fg: Tuple[float, float, float],
    bg: Tuple[float, float, float],
) -> float:
    l1 = _rel_luminance(fg)
    l2 = _rel_luminance(bg)
    return round((max(l1, l2) + 0.05) / (min(l1, l2) + 0.05), 2)


def _extract_declared_webfont_families(html_text: str) -> Set[str]:
    """Extract normalized font-family names explicitly declared via @font-face."""
    declared: Set[str] = set()
    for sm in _STYLE_TAG_RE.finditer(html_text):
        cleaned = _strip_css_comments_linear(sm.group(1))
        for bm in _FONT_FACE_BLOCK_RE.finditer(cleaned):
            fm = _FONT_FAMILY_DECL_RE.search(bm.group(1))
            if fm:
                fam = fm.group(1).strip().strip("'\"").strip().lower()
                if fam:
                    declared.add(fam)
    return declared


def score_web_probes(
    web_probes: Dict[str, Any],
    *,
    declared_fonts: Optional[Set[str]] = None,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], Dict[str, Any]]:
    """Evaluate all 6 real-browser web perception probes deterministically.

    Returns (findings, warnings, sanitized_probes).
    """
    probes = _sanitize_web_probes_hnd03(web_probes)
    findings: List[Dict[str, Any]] = []
    warnings: List[Dict[str, Any]] = []
    declared_set = {f.strip().lower() for f in (declared_fonts or set()) if f.strip()}

    # 1. Computed visible text WCAG contrast (>= 4.5:1 normal, >= 3:1 large text)
    contrast = probes.get("contrast") or {}
    contrast_fails_emitted = 0
    page_bg: Tuple[float, float, float] = (255.0, 255.0, 255.0)
    elem_bg_map: Dict[str, Tuple[float, float, float]] = {}
    bg_counts: Dict[Tuple[int, int, int], int] = {}

    for it in contrast.get("items") or []:
        if not isinstance(it, dict):
            continue
        sel = _san(it.get("selector"), max_len=MAX_SELECTOR_LEN)
        bg_raw = it.get("bg_rgb")
        fg_raw = it.get("fg_rgb")
        if isinstance(bg_raw, list) and len(bg_raw) == 3:
            bg_t = (int(bg_raw[0]), int(bg_raw[1]), int(bg_raw[2]))
            elem_bg_map[sel] = (float(bg_t[0]), float(bg_t[1]), float(bg_t[2]))
            bg_counts[bg_t] = bg_counts.get(bg_t, 0) + 1
            if str(it.get("tag", "")).lower() in ("body", "html"):
                page_bg = (float(bg_t[0]), float(bg_t[1]), float(bg_t[2]))

        is_large = bool(it.get("is_large"))
        threshold = 3.0 if is_large else 4.5
        if isinstance(fg_raw, list) and len(fg_raw) == 3 and isinstance(bg_raw, list) and len(bg_raw) == 3:
            ratio = _wcag_contrast_ratio(
                (float(fg_raw[0]), float(fg_raw[1]), float(fg_raw[2])),
                (float(bg_raw[0]), float(bg_raw[1]), float(bg_raw[2])),
            )
        else:
            ratio = _safe_float(it.get("contrast_ratio"), 0.0)

        if ratio < threshold or not it.get("passes", True):
            if contrast_fails_emitted < MAX_FINDINGS_PER_PROBE:
                f_entry: Dict[str, Any] = {
                    "code": "web-contrast-fail",
                    "severity": "FAIL",
                    "tier": "floor",
                    "tag": _san(it.get("tag"), max_len=24),
                    "selector": sel,
                    "text_preview": _san(it.get("text_preview"), max_len=80),
                    "contrast_ratio": ratio,
                    "threshold": threshold,
                    "is_large": is_large,
                    "font_size_px": _safe_float(it.get("font_size_px"), 0.0),
                    "font_weight": _safe_int(it.get("font_weight"), 400),
                }
                if it.get("rule_snippet"):
                    f_entry["rule_snippet"] = _san(it.get("rule_snippet"), max_len=MAX_SNIPPET_LEN)
                findings.append(f_entry)
                contrast_fails_emitted += 1

    if bg_counts and page_bg == (255.0, 255.0, 255.0):
        most_common_bg = max(bg_counts.items(), key=lambda kv: kv[1])[0]
        page_bg = (float(most_common_bg[0]), float(most_common_bg[1]), float(most_common_bg[2]))

    if _safe_int(contrast.get("failing_count"), 0) > 0 and contrast_fails_emitted == 0:
        findings.append({
            "code": "web-contrast-fail",
            "severity": "FAIL",
            "tier": "floor",
            "failing_count": _safe_int(contrast.get("failing_count"), 0),
            "min_ratio": contrast.get("min_ratio"),
        })

    # 2. :focus-visible outline presence & >= 3:1 pixel contrast
    focus = probes.get("focus_visible") or {}
    focus_missing_emitted = 0
    for it in focus.get("items") or []:
        if not isinstance(it, dict):
            continue
        sel = _san(it.get("selector"), max_len=MAX_SELECTOR_LEN)
        tag = _san(it.get("tag"), max_len=24)
        outline_style = _san(it.get("outline_style"), max_len=32).lower()
        outline_w = _safe_float(it.get("outline_width_px"), 0.0)
        outline_color_raw = it.get("outline_color", "")
        box_shadow = _san(it.get("box_shadow"), max_len=100).lower()
        has_css_ind = bool(it.get("has_css_indicator"))
        has_px_diff = bool(it.get("has_pixel_diff"))
        has_ind = bool(it.get("has_indicator")) if "has_indicator" in it else (has_css_ind or has_px_diff)
        changed_px = _safe_int(it.get("changed_pixels"), 0)
        max_luma_delta = _safe_int(it.get("max_luma_delta"), 0)

        if not has_ind:
            findings.append({
                "code": "web-focus-indicator-missing",
                "severity": "FAIL",
                "tier": "floor",
                "tag": tag,
                "selector": sel,
                "focus_visible_matched": bool(it.get("focus_visible_matched")),
                "outline_style": _san(outline_style, max_len=32),
                "outline_width_px": outline_w,
                "outline_color": _san(outline_color_raw, max_len=48),
                "changed_pixels": changed_px,
                "max_luma_delta": max_luma_delta,
            })
            focus_missing_emitted += 1
            continue

        # Check explicit caller-supplied outline_contrast_ratio first.
        explicit_ratio = it.get("outline_contrast_ratio")
        if explicit_ratio is not None and _safe_float(explicit_ratio, 3.0) < 3.0:
            findings.append({
                "code": "web-focus-outline-low-contrast",
                "severity": "FAIL",
                "tier": "floor",
                "tag": tag,
                "selector": sel,
                "outline_color": _san(outline_color_raw, max_len=48),
                "contrast_ratio": _safe_float(explicit_ratio, 0.0),
                "threshold": 3.0,
                "max_luma_delta": max_luma_delta,
                "changed_pixels": changed_px,
            })
            continue

        has_outline_css = outline_style not in ("", "none") and outline_w >= 1.0
        has_shadow_css = box_shadow not in ("", "none")
        parsed_outline = _parse_css_color_rgba(outline_color_raw) if has_outline_css else None
        low_contrast_detected = False
        reported_ratio: Optional[float] = None

        if parsed_outline is not None:
            o_rgba = parsed_outline
            if o_rgba[3] <= 0.05 and not has_shadow_css and not has_px_diff:
                low_contrast_detected = True
                reported_ratio = 1.0
            elif o_rgba[3] > 0.05:
                elem_bg = elem_bg_map.get(sel, page_bg)
                fg_on_elem = _blend_rgba(o_rgba, (*elem_bg, 1.0))[:3]
                fg_on_page = _blend_rgba(o_rgba, (*page_bg, 1.0))[:3]
                cr_elem = _wcag_contrast_ratio(fg_on_elem, elem_bg)
                cr_page = _wcag_contrast_ratio(fg_on_page, page_bg)
                if changed_px == 0 and max_luma_delta == 0:
                    if max(cr_elem, cr_page) < 3.0:
                        low_contrast_detected = True
                        reported_ratio = max(cr_elem, cr_page)
                elif max_luma_delta < 72:
                    if min(cr_elem, cr_page) < 3.0:
                        low_contrast_detected = True
                        reported_ratio = min(cr_elem, cr_page)
        elif has_px_diff and max_luma_delta < MIN_FOCUS_LUMA_DELTA:
            low_contrast_detected = True
            reported_ratio = round(max_luma_delta / 25.0, 2)

        if low_contrast_detected:
            findings.append({
                "code": "web-focus-outline-low-contrast",
                "severity": "FAIL",
                "tier": "floor",
                "tag": tag,
                "selector": sel,
                "outline_color": _san(outline_color_raw, max_len=48),
                "contrast_ratio": reported_ratio,
                "threshold": 3.0,
                "max_luma_delta": max_luma_delta,
                "changed_pixels": changed_px,
            })

    if _safe_int(focus.get("missing_indicator_count"), 0) > 0 and focus_missing_emitted == 0:
        findings.append({
            "code": "web-focus-indicator-missing",
            "severity": "FAIL",
            "tier": "floor",
            "missing_indicator_count": _safe_int(focus.get("missing_indicator_count"), 0),
        })

    # 3. Occlusion / invisibility / overlap geometry
    occ = probes.get("occlusion") or {}
    occ_emitted = 0
    for it in (occ.get("occluded") or [])[:MAX_FINDINGS_PER_PROBE]:
        if not isinstance(it, dict):
            continue
        findings.append({
            "code": "web-element-occluded",
            "severity": "FAIL",
            "tier": "floor",
            "tag": _san(it.get("tag"), max_len=24),
            "selector": _san(it.get("selector"), max_len=MAX_SELECTOR_LEN),
            "occluded_by_tag": _san(it.get("occluded_by_tag"), max_len=24),
            "occluded_by_selector": _san(it.get("occluded_by_selector"), max_len=MAX_SELECTOR_LEN),
            "cx": _safe_int(it.get("cx"), 0),
            "cy": _safe_int(it.get("cy"), 0),
        })
        occ_emitted += 1
    if _safe_int(occ.get("occluded_count"), 0) > 0 and occ_emitted == 0:
        findings.append({
            "code": "web-element-occluded",
            "severity": "FAIL",
            "tier": "floor",
            "occluded_count": _safe_int(occ.get("occluded_count"), 0),
        })

    inv_emitted = 0
    for it in (occ.get("invisible") or [])[:MAX_FINDINGS_PER_PROBE]:
        if not isinstance(it, dict):
            continue
        findings.append({
            "code": "web-control-invisible",
            "severity": "FAIL",
            "tier": "floor",
            "tag": _san(it.get("tag"), max_len=24),
            "selector": _san(it.get("selector"), max_len=MAX_SELECTOR_LEN),
            "reason": _san_enum(it.get("reason"), _ALLOWED_INVISIBLE_REASONS, default="other"),
        })
        inv_emitted += 1
    if _safe_int(occ.get("invisible_count"), 0) > 0 and inv_emitted == 0:
        findings.append({
            "code": "web-control-invisible",
            "severity": "FAIL",
            "tier": "floor",
            "invisible_count": _safe_int(occ.get("invisible_count"), 0),
        })

    ovl_emitted = 0
    for it in (occ.get("overlaps") or [])[:MAX_FINDINGS_PER_PROBE]:
        if not isinstance(it, dict):
            continue
        findings.append({
            "code": "web-text-overlap",
            "severity": "FAIL",
            "tier": "floor",
            "a": _san(it.get("a"), max_len=MAX_SELECTOR_LEN),
            "b": _san(it.get("b"), max_len=MAX_SELECTOR_LEN),
            "overlap_w": _safe_int(it.get("overlap_w"), 0),
            "overlap_h": _safe_int(it.get("overlap_h"), 0),
        })
        ovl_emitted += 1
    if _safe_int(occ.get("overlap_count"), 0) > 0 and ovl_emitted == 0:
        findings.append({
            "code": "web-text-overlap",
            "severity": "FAIL",
            "tier": "floor",
            "overlap_count": _safe_int(occ.get("overlap_count"), 0),
        })

    # 4. 390px vs 1440px visible copy parity
    parity = probes.get("copy_parity") or {}
    miss_m_cnt = _safe_int(parity.get("missing_on_mobile_count"), 0)
    miss_d_cnt = _safe_int(parity.get("missing_on_desktop_count"), 0)
    parity_ratio = _safe_float(parity.get("parity_ratio"), 1.0)
    if miss_m_cnt > 0 or miss_d_cnt > 0 or parity_ratio < 1.0:
        findings.append({
            "code": "web-copy-parity-mismatch",
            "severity": "FAIL",
            "tier": "floor",
            "desktop_count": _safe_int(parity.get("desktop_count"), 0),
            "mobile_count": _safe_int(parity.get("mobile_count"), 0),
            "parity_ratio": parity_ratio,
            "missing_on_mobile_count": miss_m_cnt,
            "missing_on_desktop_count": miss_d_cnt,
            "missing_on_mobile": [_san(x, max_len=120) for x in (parity.get("missing_on_mobile") or [])[:MAX_COPY_PARITY_SAMPLES]],
            "missing_on_desktop": [_san(x, max_len=120) for x in (parity.get("missing_on_desktop") or [])[:MAX_COPY_PARITY_SAMPLES]],
        })

    # 5. Webfont loading check (WARN on missing/failed declared webfonts)
    fonts = probes.get("fonts") or {}
    failed_fonts = [it for it in (fonts.get("failed") or []) if isinstance(it, dict)]
    missing_fonts = [str(f) for f in (fonts.get("missing_families") or []) if str(f).strip()]
    total_failed_fonts = _safe_int(fonts.get("total_failed"), 0)
    declared_missing = [f for f in missing_fonts if f.strip().lower() in declared_set] if declared_set else []
    undeclared_missing = [f for f in missing_fonts if f not in declared_missing]

    if failed_fonts or total_failed_fonts > 0 or declared_missing:
        warnings.append({
            "code": "web-font-load-warning",
            "severity": "WARN",
            "tier": "finish",
            "advisory": False,
            "failed_count": max(total_failed_fonts, len(failed_fonts)),
            "failed": [
                {
                    "family": _san(it.get("family"), max_len=MAX_FONT_LEN),
                    "status": _san_enum(it.get("status"), _ALLOWED_FONT_STATUSES, default="error"),
                }
                for it in failed_fonts[:20]
            ],
            "missing_declared_families": [_san(f, max_len=MAX_FONT_LEN) for f in declared_missing[:20]],
        })
    if undeclared_missing:
        warnings.append({
            "code": "web-font-fallback-advisory",
            "severity": "WARN",
            "tier": "finish",
            "advisory": True,
            "missing_families": [_san(f, max_len=MAX_FONT_LEN) for f in undeclared_missing[:20]],
        })

    # 6. 1280x800 above-the-fold primary CTA / headline fit
    fold = probes.get("above_the_fold") or {}
    if fold:
        h_found = bool(fold.get("headline_found"))
        h_fit = bool(fold.get("headline_fit"))
        c_found = bool(fold.get("cta_found"))
        c_fit = bool(fold.get("cta_fit"))
        vp = fold.get("viewport") if isinstance(fold.get("viewport"), dict) else {"width": 1280, "height": 800}
        if not h_found and not c_found:
            findings.append({
                "code": "web-above-fold-content-missing",
                "severity": "FAIL",
                "tier": "floor",
                "viewport": vp,
            })
        elif h_found and not h_fit:
            h_el = fold.get("headline") if isinstance(fold.get("headline"), dict) else {}
            findings.append({
                "code": "web-above-fold-headline-clipped",
                "severity": "FAIL",
                "tier": "floor",
                "viewport": vp,
                "tag": _san(h_el.get("tag"), max_len=24),
                "text": _san(h_el.get("text"), max_len=80),
                "top": _safe_int(h_el.get("top"), 0),
                "bottom": _safe_int(h_el.get("bottom"), 0),
                "left": _safe_int(h_el.get("left"), 0),
                "right": _safe_int(h_el.get("right"), 0),
                "clipped_bottom": bool(h_el.get("clipped_bottom")),
                "clipped_right": bool(h_el.get("clipped_right")),
            })
        elif not h_found:
            findings.append({
                "code": "web-above-fold-headline-missing",
                "severity": "FAIL",
                "tier": "floor",
                "viewport": vp,
            })
        if c_found and not c_fit:
            c_el = fold.get("cta") if isinstance(fold.get("cta"), dict) else {}
            findings.append({
                "code": "web-above-fold-cta-clipped",
                "severity": "FAIL",
                "tier": "floor",
                "viewport": vp,
                "tag": _san(c_el.get("tag"), max_len=24),
                "text": _san(c_el.get("text"), max_len=80),
                "top": _safe_int(c_el.get("top"), 0),
                "bottom": _safe_int(c_el.get("bottom"), 0),
                "left": _safe_int(c_el.get("left"), 0),
                "right": _safe_int(c_el.get("right"), 0),
                "clipped_bottom": bool(c_el.get("clipped_bottom")),
                "clipped_right": bool(c_el.get("clipped_right")),
            })
        elif h_found and not c_found:
            warnings.append({
                "code": "web-above-fold-cta-missing",
                "severity": "WARN",
                "tier": "finish",
                "advisory": True,
                "viewport": vp,
            })

    return findings, warnings, probes


def _boxes_overlap(a: Tuple[int, int, int, int], b: Tuple[int, int, int, int], tol: int = 18000) -> bool:
    """Return True if two EMU boxes (l, t, r, b) overlap more than tol (~0.02 in)."""
    ax1, ay1, ax2, ay2 = a
    bx1, by1, bx2, by2 = b
    ix = min(ax2, bx2) - max(ax1, bx1)
    iy = min(ay2, by2) - max(ay1, by1)
    return ix > tol and iy > tol


def _is_overlap_intended(shape: Any) -> bool:
    name = (getattr(shape, "name", "") or "").lower()
    if "[overlap:intended]" in name:
        return True
    try:
        c_nv_pr = shape._element.xpath(".//p:cNvPr")
        if c_nv_pr:
            descr = (c_nv_pr[0].get("descr") or "").lower()
            if "[overlap:intended]" in descr:
                return True
    except Exception:
        pass
    return False


def audit_pptx_perception(pptx_path: Path, preview_dir: Path) -> Dict[str, Any]:
    validate_pptx_archive(pptx_path)
    prs = Presentation(str(pptx_path))
    sw, sh = int(prs.slide_width), int(prs.slide_height)
    slide_area = sw * sh
    findings: List[Dict[str, Any]] = []

    for s_idx, slide in enumerate(prs.slides, start=1):
        foreground_boxes: List[Tuple[str, Tuple[int, int, int, int], bool, bool]] = []
        for shape in slide.shapes:
            left, top, width, height = int(shape.left), int(shape.top), int(shape.width), int(shape.height)
            right, bottom = left + width, top + height
            sname = _san(getattr(shape, "name", f"shape-{shape.shape_id}"), max_len=80)

            if left < 0 or top < 0 or right > sw or bottom > sh:
                findings.append({
                    "code": "pptx-off-slide-shape",
                    "slide": s_idx,
                    "shape": sname,
                    "bounds_emu": [left, top, right, bottom],
                    "slide_emu": [sw, sh],
                })

            has_text = bool(shape.has_text_frame and (shape.text_frame.text or "").strip())
            if shape.has_text_frame:
                txt = shape.text_frame.text or ""
                if txt.strip() and width > 0 and height > 0:
                    w_pt = width / 12700.0
                    h_pt = height / 12700.0
                    max_font_pt = 14.0
                    for p in shape.text_frame.paragraphs:
                        for r in p.runs:
                            if r.font.size:
                                max_font_pt = max(max_font_pt, float(r.font.size.pt))
                    chars_per_line = max(1.0, w_pt / (max_font_pt * 0.52))
                    est_lines = 0
                    for para_line in txt.splitlines() or [""]:
                        est_lines += max(1, int((len(para_line) + chars_per_line - 1) // chars_per_line))
                    est_height_pt = est_lines * max_font_pt * 1.15
                    if est_height_pt > h_pt * 1.25:
                        findings.append({
                            "code": "pptx-text-overflow",
                            "slide": s_idx,
                            "shape": sname,
                            "estimated_height_pt": round(est_height_pt, 1),
                            "box_height_pt": round(h_pt, 1),
                        })

            intended = _is_overlap_intended(shape)
            is_bg_backdrop = (width * height) >= (0.85 * slide_area) and not has_text
            if not is_bg_backdrop and width > 0 and height > 0:
                foreground_boxes.append((sname, (left, top, right, bottom), intended, has_text))

        for i in range(len(foreground_boxes)):
            name_a, box_a, int_a, txt_a = foreground_boxes[i]
            for j in range(i + 1, len(foreground_boxes)):
                name_b, box_b, int_b, txt_b = foreground_boxes[j]
                if (int_a and int_b) or (int_a and not txt_b) or (int_b and not txt_a):
                    continue
                if _boxes_overlap(box_a, box_b):
                    findings.append({
                        "code": "pptx-unintended-overlap",
                        "slide": s_idx,
                        "shape_a": name_a,
                        "shape_b": name_b,
                    })

    render_res = render_pptx_to_pngs(pptx_path, preview_dir)
    if render_res.get("status") != "PASS":
        findings.append({
            "code": "pptx-render-failure",
            "detail": _san(render_res.get("error"), max_len=200),
        })
        return {"status": "FAIL", "findings": findings, "pngs": [], "runtime_render": "failed"}

    pngs = render_res.get("pngs", [])
    for idx, png in enumerate(pngs, start=1):
        with Image.open(png) as img:
            gray = img.convert("L")
            stat = ImageStat.Stat(gray)
            if stat.stddev[0] < 2.0:
                findings.append({
                    "code": "pptx-blank-rendered-slide",
                    "slide": idx,
                    "png": png,
                    "stddev": round(stat.stddev[0], 3),
                })

    return {
        "status": "FAIL" if findings else "PASS",
        "findings": findings,
        "pngs": pngs,
        "runtime_render": render_res.get("runtime_capture"),
    }


def _parse_css_decls(decl_block: str) -> Dict[str, str]:
    decls: Dict[str, str] = {}
    for part in decl_block.split(";"):
        if ":" not in part:
            continue
        k, v = part.split(":", 1)
        kn = k.strip().lower()
        vn = re.sub(r"\s*!important\s*\Z", "", v.strip(), flags=re.IGNORECASE)
        if kn and vn:
            decls[kn] = vn
    return decls


def _parse_simple_css_rules(html_text: str) -> List[Tuple[str, Dict[str, str]]]:
    """Linear-time CSS rule extractor for simple tag/.class/#id selectors inside <style> blocks."""
    rules: List[Tuple[str, Dict[str, str]]] = []
    for sm in _STYLE_TAG_RE.finditer(html_text):
        cleaned = _strip_css_comments_linear(sm.group(1))
        pos = 0
        n = len(cleaned)
        while pos < n:
            brace_open = cleaned.find("{", pos)
            if brace_open == -1:
                break
            sel_raw = cleaned[pos:brace_open].strip()
            # Skip @-rule headers like @media, @font-face, @keyframes safely.
            if sel_raw.startswith("@"):
                depth = 1
                idx = brace_open + 1
                while idx < n and depth > 0:
                    if cleaned[idx] == "{":
                        depth += 1
                    elif cleaned[idx] == "}":
                        depth -= 1
                    idx += 1
                pos = idx
                continue
            brace_close = cleaned.find("}", brace_open + 1)
            if brace_close == -1:
                break
            decls = _parse_css_decls(cleaned[brace_open + 1 : brace_close])
            for sel in sel_raw.split(","):
                s = sel.strip().lower()
                if s and decls and re.fullmatch(r"(?:[a-z0-9_-]+)?(?:[.#][a-z0-9_-]+)*", s):
                    rules.append((s, decls))
            pos = brace_close + 1
    return rules


_COMPOUND_SEL_RE = re.compile(r"^([a-z0-9_-]+)?((?:[.#][a-z0-9_-]+)*)\Z")
_SEL_TOKEN_RE = re.compile(r"([.#])([a-z0-9_-]+)")


def _selector_matches_elem(sel: str, tag: str, elem_id: str, classes: Set[str]) -> bool:
    m = _COMPOUND_SEL_RE.fullmatch(sel)
    if not m:
        return False
    s_tag, rest = m.groups()
    if s_tag and s_tag != tag:
        return False
    tokens = _SEL_TOKEN_RE.findall(rest)
    if not s_tag and not tokens:
        return False
    for prefix, ident in tokens:
        if prefix == "#":
            if ident != elem_id:
                return False
        elif ident not in classes:
            return False
    return True


def _css_len_px(val: str) -> Optional[float]:
    m = _NUM_UNIT_RE.fullmatch(val)
    if not m:
        return None
    num = float(m.group(1))
    unit = m.group(2).lower()
    if unit in ("", "px"):
        return num
    if unit in ("em", "rem"):
        return num * 16.0
    if unit == "pt":
        return num * (96.0 / 72.0)
    if unit == "%":
        return num
    if unit in ("vw", "vh"):
        return num * 10.0
    return num


def _is_hidden_by_attrs_or_css(
    tag: str,
    attr_map: Dict[str, str],
    decls: Dict[str, str],
    parent_bg: Tuple[float, float, float, float],
    in_svg: bool,
) -> Tuple[bool, Optional[str], Tuple[float, float, float, float]]:
    """Evaluate all extended hidden/spoofed DOM vectors."""
    if tag in _HIDDEN_SKIP_TAGS:
        return True, f"tag:{tag}", parent_bg
    if in_svg and tag in ("desc", "title"):
        return True, f"svg:{tag}", parent_bg
    if "hidden" in attr_map:
        return True, "attr:hidden", parent_bg
    if "inert" in attr_map:
        return True, "attr:inert", parent_bg
    if attr_map.get("aria-hidden", "").strip().lower() == "true":
        return True, "attr:aria-hidden", parent_bg

    classes = {c.strip().lower() for c in attr_map.get("class", "").split() if c.strip()}
    if any(_SR_ONLY_CLASS_RE.fullmatch(c) for c in classes):
        return True, "class:sr-only", parent_bg

    disp = decls.get("display", "").strip().lower()
    if disp == "none":
        return True, "css:display-none", parent_bg

    vis = decls.get("visibility", "").strip().lower()
    if vis in ("hidden", "collapse"):
        return True, "css:visibility-hidden", parent_bg

    op_raw = decls.get("opacity", "").strip()
    if op_raw:
        try:
            op_val = float(op_raw.rstrip("%")) / (100.0 if op_raw.endswith("%") else 1.0)
            if op_val <= 0.05:
                return True, "css:opacity-low", parent_bg
        except ValueError:
            pass

    fs_raw = decls.get("font-size", "").strip()
    if fs_raw:
        fs_px = _css_len_px(fs_raw)
        if fs_px is not None and fs_px <= 0.5:
            return True, "css:font-size-zero", parent_bg

    tr_raw = decls.get("transform", "").strip()
    if tr_raw and _SCALE_ZERO_RE.search(tr_raw):
        return True, "css:transform-scale-zero", parent_bg

    ti_raw = decls.get("text-indent", "").strip()
    if ti_raw:
        ti_px = _css_len_px(ti_raw)
        if ti_px is not None and ti_px <= -100.0:
            return True, "css:negative-text-indent", parent_bg

    clip_path = decls.get("clip-path", "").strip().lower()
    if clip_path and _is_clip_path_hidden(clip_path):
        return True, "css:clip-path", parent_bg

    legacy_clip = decls.get("clip", "").strip().lower()
    if legacy_clip and _LEGACY_CLIP_HIDE_RE.fullmatch(legacy_clip):
        return True, "css:legacy-clip", parent_bg

    pos_val = decls.get("position", "").strip().lower()
    if pos_val in ("absolute", "fixed"):
        for side in ("left", "top", "right", "bottom"):
            s_raw = decls.get(side, "").strip()
            if s_raw:
                s_px = _css_len_px(s_raw)
                if s_px is not None and (s_px <= -500.0 or s_px >= 5000.0):
                    return True, "css:offscreen-position", parent_bg

    overflow = decls.get("overflow", "").strip().lower()
    overflow_x = decls.get("overflow-x", "").strip().lower()
    overflow_y = decls.get("overflow-y", "").strip().lower()
    has_clip_overflow = any(o in ("hidden", "clip") for o in (overflow, overflow_x, overflow_y))
    if has_clip_overflow:
        w_raw = decls.get("width", "").strip()
        h_raw = decls.get("height", "").strip()
        w_px = _css_len_px(w_raw) if w_raw else None
        h_px = _css_len_px(h_raw) if h_raw else None
        if (w_px is not None and w_px <= 1.0) or (h_px is not None and h_px <= 1.0):
            return True, "css:tiny-overflow-hidden", parent_bg
    else:
        w_raw = decls.get("width", "").strip()
        h_raw = decls.get("height", "").strip()
        w_px = _css_len_px(w_raw) if w_raw else None
        h_px = _css_len_px(h_raw) if h_raw else None
        if w_px == 0.0 and h_px == 0.0:
            return True, "css:zero-size", parent_bg

    # Resolve effective background color for matching fg/bg check
    eff_bg = parent_bg
    bg_raw = decls.get("background-color", "")
    if not bg_raw and "background" in decls:
        bg_first = decls["background"].strip().split()[0]
        if _parse_css_color_rgba(bg_first) is not None:
            bg_raw = bg_first
    if bg_raw:
        parsed_bg = _parse_css_color_rgba(bg_raw)
        if parsed_bg is not None and parsed_bg[3] > 0.01:
            eff_bg = _blend_rgba(parsed_bg, parent_bg)

    fg_raw = decls.get("color", "").strip()
    if fg_raw:
        if _is_zero_alpha_color(fg_raw):
            return True, "css:zero-alpha-color", eff_bg
        parsed_fg = _parse_css_color_rgba(fg_raw)
        if parsed_fg is not None:
            fg_eff = _blend_rgba(parsed_fg, eff_bg)[:3]
            if _wcag_contrast_ratio(fg_eff, eff_bg[:3]) <= 1.05:
                return True, "css:matching-fg-bg", eff_bg

    return False, None, eff_bg


class _HtmlMediaParser(html.parser.HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.img_issues: List[Dict[str, Any]] = []
        self.intended_overlap_count = 0

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        if attr_map.get("data-overlap") == "intended":
            self.intended_overlap_count += 1
        if tag.lower() == "img":
            safe_src = _san(attr_map.get("src", ""), max_len=160)
            if "alt" not in attr_map:
                self.img_issues.append({"code": "html-img-missing-alt", "src": safe_src})
            style = attr_map.get("style", "")
            has_dims = ("width" in attr_map and "height" in attr_map) or ("aspect-ratio" in style)
            if not has_dims:
                self.img_issues.append({"code": "html-img-missing-dimensions", "src": safe_src})


class _RedesignInventoryParser(html.parser.HTMLParser):
    """Extract 6 redesign preservation sets + bounded alt/title metadata excluding all hidden vectors."""

    _VOID_TAGS = frozenset({
        "area", "base", "br", "col", "embed", "hr", "img", "input",
        "link", "meta", "param", "source", "track", "wbr",
    })

    def __init__(self, css_rules: List[Tuple[str, Dict[str, str]]]) -> None:
        super().__init__(convert_charrefs=True)
        self.css_rules = css_rules
        # Stack items: (tag, is_hidden, bg_rgba, in_svg)
        self._stack: List[Tuple[str, bool, Tuple[float, float, float, float], bool]] = []
        self.hrefs: List[str] = []
        self.forms: List[str] = []
        self.inputs: List[str] = []
        self.event_handlers: List[str] = []
        self.data_testids: List[str] = []
        self.factual_claims: List[str] = []
        self.alts: List[str] = []
        self.titles: List[str] = []
        self.hidden_excluded_count = 0
        self._text_buf: List[str] = []

    def _flush_text(self) -> None:
        if not self._text_buf:
            return
        joined = " ".join("".join(self._text_buf).split()).strip()
        self._text_buf.clear()
        if not joined:
            return
        if _CLAIM_DIGIT_RE.search(joined):
            self.factual_claims.append(_san(joined, max_len=160))

    def _merged_decls(self, tag: str, attr_map: Dict[str, str]) -> Dict[str, str]:
        elem_id = attr_map.get("id", "").strip().lower()
        classes = {c.strip().lower() for c in attr_map.get("class", "").split() if c.strip()}
        decls: Dict[str, str] = {}
        for sel, r_decls in self.css_rules:
            if _selector_matches_elem(sel, tag, elem_id, classes):
                decls.update(r_decls)
        inline_style = attr_map.get("style", "")
        if inline_style:
            decls.update(_parse_css_decls(inline_style))
        return decls

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        self._flush_text()
        t = tag.lower()
        attr_map: Dict[str, str] = {}
        for k, v in attrs:
            if k is None:
                continue
            attr_map[k.lower()] = "" if v is None else v

        parent_hidden = self._stack[-1][1] if self._stack else False
        parent_bg = self._stack[-1][2] if self._stack else (255.0, 255.0, 255.0, 1.0)
        parent_svg = self._stack[-1][3] if self._stack else False
        in_svg = parent_svg or (t == "svg")

        decls = self._merged_decls(t, attr_map)
        self_hidden, _reason, eff_bg = _is_hidden_by_attrs_or_css(t, attr_map, decls, parent_bg, in_svg)
        is_hidden = parent_hidden or self_hidden
        if self_hidden and not parent_hidden and t not in ("script", "style", "head", "link", "meta"):
            self.hidden_excluded_count += 1

        if t not in self._VOID_TAGS:
            self._stack.append((t, is_hidden, eff_bg, in_svg))

        # Event handlers: strictly attribute name + SHA-256 prefix (NEVER raw inline JS!).
        for ak, av in attr_map.items():
            if _EVENT_HANDLER_ATTR_RE.fullmatch(ak):
                digest = hashlib.sha256(av.strip().encode("utf-8", errors="ignore")).hexdigest()[:16]
                self.event_handlers.append(f"{ak}:sha256:{digest}" if av.strip() else ak)

        # Bounded HND-01-only metadata (excluded from HND-04 by project_redesign_inventory_for_hnd04).
        if "alt" in attr_map and attr_map["alt"].strip():
            self.alts.append(_san(attr_map["alt"], max_len=160))
        if "title" in attr_map and attr_map["title"].strip():
            self.titles.append(_san(attr_map["title"], max_len=160))
        if "data-testid" in attr_map and attr_map["data-testid"].strip():
            self.data_testids.append(_san(attr_map["data-testid"], max_len=160))

        # Functional preservation elements (always tracked, even if inside collapsible menus).
        if t in ("a", "area") and "href" in attr_map:
            raw_href = attr_map["href"].strip()
            if raw_href and not _is_dangerous_href(raw_href):
                self.hrefs.append(_san(raw_href, max_len=160))
        elif t == "form":
            method = _san(attr_map.get("method", "get").strip().lower() or "get", max_len=16)
            action = _san(attr_map.get("action", "").strip(), max_len=120)
            fid = _san(attr_map.get("id", "").strip() or attr_map.get("name", "").strip(), max_len=64)
            self.forms.append(_san(f"{method}:{action}#{fid}", max_len=160))
        elif t in ("input", "select", "textarea"):
            itype = _san(attr_map.get("type", t).strip().lower() or t, max_len=24)
            name = _san(attr_map.get("name", "").strip(), max_len=64)
            iid = _san(attr_map.get("id", "").strip(), max_len=64)
            self.inputs.append(_san(f"{t}:{itype}:{name}:{iid}", max_len=160))

    def handle_endtag(self, tag: str) -> None:
        self._flush_text()
        t = tag.lower()
        for idx in range(len(self._stack) - 1, -1, -1):
            if self._stack[idx][0] == t:
                del self._stack[idx:]
                break

    def handle_data(self, data: str) -> None:
        if not data:
            return
        is_hidden = self._stack[-1][1] if self._stack else False
        if is_hidden:
            if data.strip():
                self.hidden_excluded_count += 1
            return
        self._text_buf.append(data)

    def handle_comment(self, data: str) -> None:
        # Comments are strictly excluded from factual-claim extraction.
        if data and data.strip():
            self.hidden_excluded_count += 1

    def build(self) -> Dict[str, Any]:
        self._flush_text()
        return {
            "hrefs": sorted(set(self.hrefs))[:MAX_REDESIGN_ITEMS],
            "forms": sorted(set(self.forms))[:MAX_REDESIGN_ITEMS],
            "inputs": sorted(set(self.inputs))[:MAX_REDESIGN_ITEMS],
            "event_handlers": sorted(set(self.event_handlers))[:MAX_REDESIGN_ITEMS],
            "data_testids": sorted(set(self.data_testids))[:MAX_REDESIGN_ITEMS],
            "factual_claims": sorted(set(self.factual_claims))[:MAX_REDESIGN_ITEMS],
            "alts": self.alts[:MAX_REDESIGN_ITEMS],
            "titles": self.titles[:MAX_REDESIGN_ITEMS],
            "hidden_excluded_count": self.hidden_excluded_count,
        }


def extract_redesign_inventory(html_text: str) -> Dict[str, Any]:
    """Extract sanitized redesign 6-set preservation inventory excluding extended hidden-DOM vectors."""
    rules = _parse_simple_css_rules(html_text)
    parser = _RedesignInventoryParser(rules)
    parser.feed(html_text)
    parser.close()
    return parser.build()


def audit_redesign_preservation(baseline_html: str, candidate_html: str) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Compare baseline vs candidate across 6 preservation sets and produce aggregate-only HND-04 projection."""
    base_inv = extract_redesign_inventory(baseline_html)
    cand_inv = extract_redesign_inventory(candidate_html)
    categories = ("hrefs", "forms", "inputs", "event_handlers", "data_testids", "factual_claims")

    set_results: Dict[str, Dict[str, Any]] = {}
    findings: List[Dict[str, Any]] = []
    total_base = 0
    total_cand = 0
    total_missing = 0

    for cat in categories:
        b_set = set(base_inv[cat])
        c_set = set(cand_inv[cat])
        missing = sorted(b_set - c_set)
        total_base += len(b_set)
        total_cand += len(c_set)
        total_missing += len(missing)
        preserved = len(missing) == 0
        set_results[cat] = {
            "baseline_count": len(b_set),
            "candidate_count": len(c_set),
            "missing_count": len(missing),
            "preserved_bool": preserved,
            "missing": [_san(x, max_len=160) for x in missing[:30]],
        }
        if not preserved:
            findings.append({
                "code": "redesign-item-dropped",
                "severity": "FAIL",
                "tier": "floor",
                "category": cat,
                "baseline_count": len(b_set),
                "candidate_count": len(c_set),
                "missing_count": len(missing),
                "missing": [_san(x, max_len=160) for x in missing[:20]],
            })

    # Reuse vc_common.sanitize_redesign_inventory + project_redesign_inventory_for_hnd04
    # so HND-04 receives ONLY aggregate counts/booleans (zero alt/title/data-testid/raw JS).
    san_inv = sanitize_redesign_inventory({
        "baseline_count": total_base,
        "candidate_count": total_cand,
        "missing_count": total_missing,
        "preserved_bool": total_missing == 0,
        "hrefs": cand_inv["hrefs"],
        "forms": cand_inv["forms"],
        "inputs": cand_inv["inputs"],
        "event_handlers": cand_inv["event_handlers"],
        "data_testids": cand_inv["data_testids"],
        "factual_claims": cand_inv["factual_claims"],
        "alts": cand_inv["alts"],
        "titles": cand_inv["titles"],
    })
    hnd04_agg = project_redesign_inventory_for_hnd04(san_inv)

    summary = {
        "preserved": total_missing == 0,
        "baseline_count": total_base,
        "candidate_count": total_cand,
        "missing_count": total_missing,
        "baseline_hidden_excluded_count": base_inv["hidden_excluded_count"],
        "candidate_hidden_excluded_count": cand_inv["hidden_excluded_count"],
        "sets": set_results,
        "hnd04_aggregate": hnd04_agg,
    }
    return findings, summary


def score_component_states(component_states: Any) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Verify all 8 mandatory interactive states exist, are visible, and pass contrast/focus checks."""
    findings: List[Dict[str, Any]] = []
    if not isinstance(component_states, dict):
        findings.append({
            "code": "component-states-missing",
            "severity": "FAIL",
            "tier": "floor",
            "expected_states": list(COMPONENT_STATES),
            "states_found": [],
            "states_missing": list(COMPONENT_STATES),
        })
        return findings, {
            "scope": "component",
            "expected_states": list(COMPONENT_STATES),
            "states_found": [],
            "states_missing": list(COMPONENT_STATES),
            "complete": False,
            "state_metrics": {},
            "sheet_png": None,
        }

    raw_found = {_san(s, max_len=32).lower() for s in (component_states.get("states_found") or [])}
    raw_metrics = component_states.get("state_metrics") if isinstance(component_states.get("state_metrics"), dict) else {}
    states_found: List[str] = []
    states_missing: List[str] = []
    clean_metrics: Dict[str, Dict[str, Any]] = {}

    for st in COMPONENT_STATES:
        m = raw_metrics.get(st)
        if st not in raw_found or not isinstance(m, dict):
            states_missing.append(st)
            findings.append({
                "code": "component-state-missing",
                "severity": "FAIL",
                "tier": "floor",
                "state": st,
            })
            continue
        states_found.append(st)
        w = _safe_int(m.get("width"), 0)
        h = _safe_int(m.get("height"), 0)
        opacity = _safe_float(m.get("opacity"), 1.0)
        color_s = _san(m.get("color"), max_len=48)
        bg_s = _san(m.get("background_color"), max_len=48)
        outline_s = _san(m.get("outline_style"), max_len=32)
        preview_s = _san(m.get("text_preview"), max_len=48)
        clean_metrics[st] = {
            "width": w,
            "height": h,
            "color": color_s,
            "background_color": bg_s,
            "outline_style": outline_s,
            "opacity": opacity,
            "text_preview": preview_s,
        }

        if w <= 0 or h <= 0:
            findings.append({
                "code": "component-state-zero-size",
                "severity": "FAIL",
                "tier": "floor",
                "state": st,
                "width": w,
                "height": h,
            })
            continue
        if opacity <= 0.05:
            findings.append({
                "code": "component-state-invisible",
                "severity": "FAIL",
                "tier": "floor",
                "state": st,
                "opacity": opacity,
            })
            continue

        fg_rgba = _parse_css_color_rgba(color_s)
        bg_rgba = _parse_css_color_rgba(bg_s)
        if fg_rgba is not None:
            eff_bg = _blend_rgba(bg_rgba, (255.0, 255.0, 255.0, 1.0)) if (bg_rgba is not None and bg_rgba[3] > 0.01) else (255.0, 255.0, 255.0, 1.0)
            fg_eff = _blend_rgba(fg_rgba, eff_bg)[:3]
            cr = _wcag_contrast_ratio(fg_eff, eff_bg[:3])
            clean_metrics[st]["contrast_ratio"] = cr
            if cr < 4.5:
                findings.append({
                    "code": "component-state-contrast-fail",
                    "severity": "FAIL",
                    "tier": "floor",
                    "state": st,
                    "contrast_ratio": cr,
                    "threshold": 4.5,
                })

        if st == "focus-visible" and outline_s.strip().lower() in ("", "none"):
            findings.append({
                "code": "component-state-focus-indicator-missing",
                "severity": "FAIL",
                "tier": "floor",
                "state": st,
                "outline_style": outline_s,
            })

    sheet_png = component_states.get("sheet_png")
    return findings, {
        "scope": "component",
        "expected_states": list(COMPONENT_STATES),
        "states_found": states_found,
        "states_missing": states_missing,
        "complete": len(states_missing) == 0,
        "state_metrics": clean_metrics,
        "sheet_png": _san(sheet_png, max_len=400) if sheet_png else None,
    }


def _fetch_loopback_html(url: str, *, timeout_sec: float = 15.0) -> str:
    """Fetch bounded HTML from a validated exact-origin loopback URL (no redirects, identity encoding, <= 2 MiB, monotonic deadline)."""
    if isinstance(timeout_sec, bool) or not math.isfinite(float(timeout_sec)) or float(timeout_sec) <= 0.0:
        raise ValueError("timeout_sec must be a finite positive number")
    deadline = time.monotonic() + float(timeout_sec)
    canonical = validate_loopback_target_url(url)
    parsed = urllib.parse.urlsplit(canonical)
    port = parsed.port
    target_path = parsed.path or "/"
    if parsed.query:
        target_path = f"{target_path}?{parsed.query}"
    remaining = deadline - time.monotonic()
    if remaining <= 0.0:
        raise TimeoutError("Loopback baseline fetch deadline exceeded before connect")
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=remaining)
    resp: Optional[http.client.HTTPResponse] = None
    try:
        conn.request(
            "GET",
            target_path,
            headers={
                "Host": f"127.0.0.1:{port}",
                "Connection": "close",
                "Accept-Encoding": "identity",
            },
        )
        resp = conn.getresponse()
        if resp.status != 200:
            raise ValueError(f"Loopback baseline fetch failed with HTTP {resp.status} (redirects disabled)")
        content_enc = (resp.getheader("Content-Encoding") or "").strip().lower()
        if content_enc and content_enc != "identity":
            raise ValueError(f"Unsupported compressed Content-Encoding refused: {content_enc!r}")
        content_len_hdr = resp.getheader("Content-Length")
        if content_len_hdr is not None:
            try:
                declared_len = int(content_len_hdr.strip())
            except ValueError as exc:
                raise ValueError("Invalid Content-Length header in loopback baseline response") from exc
            if declared_len < 0 or declared_len > MAX_RESPONSE_BYTES:
                raise ValueError("Loopback baseline Content-Length exceeds 2 MiB cap")

        chunks: List[bytes] = []
        total = 0
        while True:
            if getattr(resp, "closed", False) or getattr(resp, "isclosed", lambda: False)():
                break
            remaining = deadline - time.monotonic()
            if remaining <= 0.0:
                raise TimeoutError("Loopback baseline fetch monotonic deadline exceeded during stream")
            sock = conn.sock
            if sock is not None:
                if sock.fileno() == -1:
                    break
                try:
                    sock.settimeout(remaining)
                except OSError as exc:
                    if exc.errno == errno.EBADF:
                        break
                    raise
            read_limit = min(65536, MAX_RESPONSE_BYTES - total + 1)
            chunk = resp.read1(read_limit) if hasattr(resp, "read1") else resp.read(read_limit)
            if time.monotonic() >= deadline:
                raise TimeoutError("Loopback baseline fetch monotonic deadline exceeded after read")
            if not chunk:
                break
            total += len(chunk)
            if total > MAX_RESPONSE_BYTES:
                raise ValueError("Loopback baseline HTML exceeds 2 MiB cap")
            chunks.append(chunk)
        return b"".join(chunks).decode("utf-8", errors="replace")
    finally:
        if resp is not None:
            try:
                resp.close()
            except OSError:
                pass
        conn.close()


def _finalize_status(findings: List[Dict[str, Any]], warnings: List[Dict[str, Any]]) -> str:
    if findings:
        return "FAIL"
    if any(not bool(w.get("advisory")) for w in warnings):
        return "WARN"
    return "PASS"


def _apply_render_audit(
    render_res: Dict[str, Any],
    *,
    scope: str,
    declared_fonts: Optional[Set[str]],
    findings: List[Dict[str, Any]],
    warnings: List[Dict[str, Any]],
) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]], Dict[str, Any]]:
    """Consume render_capture.py result, score all 6 web probes + optional component states, sanitize HND-03."""
    if render_res.get("status") != "PASS":
        findings.append({
            "code": "html-render-failure",
            "detail": _san_detail_with_urls(render_res.get("reason") or render_res.get("error"), max_len=200),
        })
    runtime_mode = render_res.get("runtime_capture", "skipped_unavailable")
    dom_audit = render_res.get("dom_audit")
    if runtime_mode == "playwright_chromium" and isinstance(dom_audit, dict):
        for vp in ("desktop", "mobile"):
            vp_data = dom_audit.get(vp) or {}
            if vp_data.get("overflowX"):
                findings.append({"code": "html-dom-horizontal-overflow", "viewport": vp})
            for clip in vp_data.get("clipped") or []:
                findings.append({
                    "code": "html-dom-element-clipped",
                    "viewport": vp,
                    "tag": _san(clip.get("tag"), max_len=24),
                    "id": _san(clip.get("id"), max_len=64),
                    "right": _safe_int(clip.get("right"), 0),
                    "vw": _safe_int(clip.get("vw"), 0),
                })

    clean_probes: Optional[Dict[str, Any]] = None
    raw_probes = render_res.get("web_probes")
    if runtime_mode == "playwright_chromium" and isinstance(raw_probes, dict):
        p_findings, p_warnings, clean_probes = score_web_probes(raw_probes, declared_fonts=declared_fonts)
        findings.extend(p_findings)
        warnings.extend(p_warnings)

    clean_comp: Optional[Dict[str, Any]] = None
    if scope == "component":
        c_findings, clean_comp = score_component_states(render_res.get("component_states"))
        findings.extend(c_findings)

    clean_sec = _sanitize_security_events_hnd03(render_res.get("security_events"))
    return clean_probes, clean_comp, clean_sec


def _maybe_stitch_baseline(
    *,
    cand_pngs: List[str],
    preview_dir: Path,
    baseline_html_path: Optional[Path],
    baseline_url: Optional[str],
    allow_local_js: bool,
) -> Tuple[Optional[str], Optional[str]]:
    if not cand_pngs or (baseline_html_path is None and baseline_url is None):
        return None, None
    scratch_dir = create_ephemeral_scratch_dir(preview_dir)
    base_out = scratch_dir / "baseline"
    base_out.mkdir(parents=True, exist_ok=True)
    if baseline_url is not None:
        base_res = render_url_to_pngs(baseline_url, base_out, allow_local_js=allow_local_js, scope="page")
    else:
        assert baseline_html_path is not None
        base_res = render_html_to_pngs(baseline_html_path, base_out, scope="page")
    if base_res.get("status") != "PASS" or not base_res.get("pngs"):
        err = _san_detail_with_urls(base_res.get("reason") or base_res.get("error") or "unknown", max_len=200)
        return None, f"Baseline capture failed: {err}"
    comp = stitch_reference_comparison(
        Path(base_res["pngs"][0]),
        Path(cand_pngs[0]),
        scratch_dir / "comparison.png",
    )
    return str(comp), None


def audit_html_perception(
    html_path: Path,
    preview_dir: Path,
    *,
    scope: str = "page",
    baseline_html: Optional[Path] = None,
    baseline_url: Optional[str] = None,
) -> Dict[str, Any]:
    raw_bytes, _ = _open_regular_nofollow_bounded(html_path, max_bytes=MAX_HTML_BYTES)
    text = raw_bytes.decode("utf-8", errors="replace")
    parser = _HtmlMediaParser()
    parser.feed(text)
    findings: List[Dict[str, Any]] = list(parser.img_issues)
    warnings: List[Dict[str, Any]] = []

    # Static horizontal overflow hazard: fixed width > 1200px without max-width
    for m in re.finditer(r"(?<![a-z-])width\s*:\s*(\d{4,})px", text, re.IGNORECASE):
        px = int(m.group(1))
        if px > 1200 and "max-width" not in text:
            findings.append({
                "code": "html-fixed-overflow-width",
                "width_px": px,
            })

    declared_fonts = _extract_declared_webfont_families(text)
    render_res = render_html_to_pngs(html_path, preview_dir, scope=scope)
    clean_probes, clean_comp, clean_sec = _apply_render_audit(
        render_res,
        scope=scope,
        declared_fonts=declared_fonts,
        findings=findings,
        warnings=warnings,
    )

    redesign_summary: Optional[Dict[str, Any]] = None
    comparison_png: Optional[str] = None
    if baseline_html is not None or baseline_url is not None:
        base_text: Optional[str] = None
        if baseline_html is not None:
            _validate_no_symlink_components_lstat(baseline_html)
            base_resolved = validate_no_symlink_path(baseline_html, must_exist=True, allowed_suffixes=HTML_SUFFIXES)
            b_bytes, _ = _open_regular_nofollow_bounded(base_resolved, max_bytes=MAX_HTML_BYTES)
            base_text = b_bytes.decode("utf-8", errors="replace")
        elif baseline_url is not None:
            base_text = _fetch_loopback_html(baseline_url)

        if base_text is not None:
            r_findings, redesign_summary = audit_redesign_preservation(base_text, text)
            findings.extend(r_findings)

        if render_res.get("status") == "PASS" and render_res.get("pngs"):
            comp_p, comp_err = _maybe_stitch_baseline(
                cand_pngs=render_res.get("pngs", []),
                preview_dir=preview_dir,
                baseline_html_path=baseline_html,
                baseline_url=baseline_url,
                allow_local_js=False,
            )
            if comp_err:
                findings.append({"code": "redesign-comparison-failed", "detail": _san_detail_with_urls(comp_err, max_len=200)})
            else:
                comparison_png = comp_p

    status = _finalize_status(findings, warnings)
    pngs = list(render_res.get("pngs", []))
    if comparison_png:
        pngs = [comparison_png, *pngs]
    report: Dict[str, Any] = {
        "status": status,
        "findings": findings,
        "warnings": warnings,
        "pngs": pngs,
        "runtime_dom_check": render_res.get("runtime_capture", "skipped_unavailable"),
        "runtime_reason": (
            _san_detail_with_urls(render_res.get("reason") or render_res.get("error"), max_len=240)
            if (render_res.get("reason") or render_res.get("error"))
            else None
        ),
        "intended_overlaps_annotated": parser.intended_overlap_count,
    }
    if clean_probes is not None:
        report["web_probes"] = clean_probes
    if clean_comp is not None:
        report["component_states"] = clean_comp
    if clean_sec:
        report["security_events"] = clean_sec
    if redesign_summary is not None:
        report["redesign"] = redesign_summary
    if comparison_png is not None:
        report["comparison_png"] = comparison_png
    return report


def audit_url_perception(
    url: str,
    preview_dir: Path,
    *,
    allow_local_js: bool = False,
    scope: str = "page",
    baseline_html: Optional[Path] = None,
    baseline_url: Optional[str] = None,
) -> Dict[str, Any]:
    canonical_url = validate_loopback_target_url(url)
    findings: List[Dict[str, Any]] = []
    warnings: List[Dict[str, Any]] = []

    cand_html: Optional[str] = None
    declared_fonts: Optional[Set[str]] = None
    if baseline_html is not None or baseline_url is not None:
        cand_html = _fetch_loopback_html(canonical_url)
        declared_fonts = _extract_declared_webfont_families(cand_html)
    else:
        try:
            cand_html_probe = _fetch_loopback_html(canonical_url)
            declared_fonts = _extract_declared_webfont_families(cand_html_probe)
        except Exception:
            declared_fonts = None

    render_res = render_url_to_pngs(
        canonical_url,
        preview_dir,
        allow_local_js=allow_local_js,
        scope=scope,
    )
    clean_probes, clean_comp, clean_sec = _apply_render_audit(
        render_res,
        scope=scope,
        declared_fonts=declared_fonts,
        findings=findings,
        warnings=warnings,
    )

    redesign_summary: Optional[Dict[str, Any]] = None
    comparison_png: Optional[str] = None
    if (baseline_html is not None or baseline_url is not None) and cand_html is not None:
        base_text: Optional[str] = None
        if baseline_html is not None:
            _validate_no_symlink_components_lstat(baseline_html)
            base_resolved = validate_no_symlink_path(baseline_html, must_exist=True, allowed_suffixes=HTML_SUFFIXES)
            b_bytes, _ = _open_regular_nofollow_bounded(base_resolved, max_bytes=MAX_HTML_BYTES)
            base_text = b_bytes.decode("utf-8", errors="replace")
        elif baseline_url is not None:
            base_text = _fetch_loopback_html(baseline_url)

        if base_text is not None:
            r_findings, redesign_summary = audit_redesign_preservation(base_text, cand_html)
            findings.extend(r_findings)

        if render_res.get("status") == "PASS" and render_res.get("pngs"):
            comp_p, comp_err = _maybe_stitch_baseline(
                cand_pngs=render_res.get("pngs", []),
                preview_dir=preview_dir,
                baseline_html_path=baseline_html,
                baseline_url=baseline_url,
                allow_local_js=allow_local_js,
            )
            if comp_err:
                findings.append({"code": "redesign-comparison-failed", "detail": _san_detail_with_urls(comp_err, max_len=200)})
            else:
                comparison_png = comp_p

    status = _finalize_status(findings, warnings)
    pngs = list(render_res.get("pngs", []))
    if comparison_png:
        pngs = [comparison_png, *pngs]
    report: Dict[str, Any] = {
        "status": status,
        "findings": findings,
        "warnings": warnings,
        "pngs": pngs,
        "target_url": _san_detail_with_urls(canonical_url, max_len=240),
        "target_url_parts": _san_url_components(canonical_url),
        "js_enabled": bool(allow_local_js),
        "runtime_dom_check": render_res.get("runtime_capture", "skipped_unavailable"),
        "runtime_reason": (
            _san_detail_with_urls(render_res.get("reason") or render_res.get("error"), max_len=240)
            if (render_res.get("reason") or render_res.get("error"))
            else None
        ),
    }
    if clean_probes is not None:
        report["web_probes"] = clean_probes
    if clean_comp is not None:
        report["component_states"] = clean_comp
    if clean_sec:
        report["security_events"] = clean_sec
    if redesign_summary is not None:
        report["redesign"] = redesign_summary
    if comparison_png is not None:
        report["comparison_png"] = comparison_png
    return report


def audit_image_perception(image_path: Path) -> Dict[str, Any]:
    resolved = validate_no_symlink_path(image_path, must_exist=True, allowed_suffixes=IMAGE_SUFFIXES)
    file_bytes = resolved.stat().st_size
    findings: List[Dict[str, Any]] = []
    if file_bytes <= 0 or file_bytes > MAX_IMAGE_BYTES:
        findings.append({
            "code": "image-size-out-of-bounds",
            "file_bytes": file_bytes,
            "max_bytes": MAX_IMAGE_BYTES,
        })
        return {"status": "FAIL", "findings": findings, "pngs": [], "image_metrics": None}

    width = 0
    height = 0
    stddev = 0.0
    old_max_pixels = Image.MAX_IMAGE_PIXELS
    Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS
    try:
        img_bytes, _ = _open_regular_nofollow_bounded(resolved, max_bytes=MAX_IMAGE_BYTES)
        file_bytes = len(img_bytes)
        if file_bytes <= 0 or file_bytes > MAX_IMAGE_BYTES:
            findings.append({
                "code": "image-size-out-of-bounds",
                "file_bytes": file_bytes,
                "max_bytes": MAX_IMAGE_BYTES,
            })
            return {"status": "FAIL", "findings": findings, "pngs": [], "image_metrics": None}
        with Image.open(io.BytesIO(img_bytes)) as img:
            width, height = img.size
            if width <= 0 or height <= 0 or (width * height) > MAX_IMAGE_PIXELS:
                raise ValueError(f"Image pixel count exceeds {MAX_IMAGE_PIXELS} safety cap")
            gray = img.convert("L")
            stddev = float(ImageStat.Stat(gray).stddev[0])
    except (OSError, ValueError, Image.DecompressionBombError) as exc:
        findings.append({
            "code": "image-unreadable",
            "detail": _san(str(exc), max_len=200),
        })
        return {"status": "FAIL", "findings": findings, "pngs": [], "image_metrics": None}
    finally:
        Image.MAX_IMAGE_PIXELS = old_max_pixels

    if min(width, height) < MIN_IMAGE_SHORT_EDGE:
        findings.append({
            "code": "image-too-small",
            "width": width,
            "height": height,
            "min_short_edge": MIN_IMAGE_SHORT_EDGE,
        })
    if stddev < MIN_NONBLANK_STDDEV:
        findings.append({
            "code": "image-blank-frame",
            "stddev": round(stddev, 3),
            "min_stddev": MIN_NONBLANK_STDDEV,
        })

    return {
        "status": "FAIL" if findings else "PASS",
        "findings": findings,
        "pngs": [str(resolved)],
        "image_metrics": {
            "width": width,
            "height": height,
            "file_bytes": file_bytes,
            "stddev": round(stddev, 3),
        },
    }


def audit_media_perception(media_path: Path, preview_dir: Path) -> Dict[str, Any]:
    resolved = validate_no_symlink_path(media_path, must_exist=True, allowed_suffixes=MEDIA_SUFFIXES)
    suffix = resolved.suffix.lower()
    max_dur = MAX_GIF_DURATION_SEC if suffix == ".gif" else MAX_VIDEO_DURATION_SEC
    max_bytes = MAX_GIF_BYTES if suffix == ".gif" else MAX_VIDEO_BYTES
    file_bytes = resolved.stat().st_size
    if file_bytes <= 0 or file_bytes > max_bytes:
        return {
            "status": "FAIL",
            "findings": [{
                "code": "media-size-exceeded",
                "file_bytes": file_bytes,
                "max_bytes": max_bytes,
            }],
            "pngs": [],
            "keyframes_sheet": None,
            "probe": None,
        }

    probe = probe_media(resolved)
    if probe.get("status") != "PASS":
        return {
            "status": "FAIL",
            "findings": [{
                "code": "media-probe-failure",
                "detail": _san(probe.get("error"), max_len=240),
            }],
            "pngs": [],
            "keyframes_sheet": None,
            "probe": probe,
        }

    duration_sec = float(probe.get("duration_sec") or 0.0)
    fps = float(probe.get("fps") or 0.0)
    pre_findings: List[Dict[str, Any]] = []
    if duration_sec <= 0.0 or duration_sec > max_dur:
        pre_findings.append({
            "code": "media-duration-exceeded",
            "duration_sec": duration_sec,
            "max_duration_sec": max_dur,
        })
    if fps < MIN_MEDIA_FPS:
        pre_findings.append({
            "code": "media-fps-too-low",
            "fps": fps,
            "min_fps": MIN_MEDIA_FPS,
        })
    if pre_findings:
        return {
            "status": "FAIL",
            "findings": pre_findings,
            "pngs": [],
            "keyframes_sheet": None,
            "probe": probe,
        }

    capture = render_media_to_keyframes(resolved, preview_dir)
    findings: List[Dict[str, Any]] = []
    if capture.get("status") != "PASS":
        findings.append({
            "code": "media-probe-failure",
            "detail": _san(capture.get("error"), max_len=240),
        })
        return {
            "status": "FAIL",
            "findings": findings,
            "pngs": [],
            "keyframes_sheet": None,
            "probe": capture.get("probe", probe),
        }

    blank_frames = int(capture.get("blank_frames") or 0)
    if blank_frames >= 3:
        findings.append({
            "code": "media-blank-keyframes",
            "blank_frames": blank_frames,
            "total_frames": len(capture.get("frames") or []),
        })

    sheet = capture.get("keyframes_sheet")
    return {
        "status": "FAIL" if findings else "PASS",
        "findings": findings,
        "pngs": [sheet] if sheet else [],
        "keyframes_sheet": sheet,
        "frames": capture.get("frames", []),
        "blank_frames": blank_frames,
        "probe": probe,
    }


def _exit_code_for_status(status: str) -> int:
    if status == "PASS":
        return 0
    if status == "WARN":
        return 2
    return 1


def main() -> int:
    parser = argparse.ArgumentParser(description="Visual Craft V1 Visual Perception Audit")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--target", help="Local file path (.pptx, .html, .htm, image, or media)")
    group.add_argument("--url", help="Loopback-only URL (http://127.0.0.1:PORT/...)")
    parser.add_argument("--preview-dir", default=None)
    parser.add_argument("--allow-local-js", action="store_true", help="Explicit JS opt-in for --url loopback app ONLY")
    parser.add_argument("--scope", choices=("page", "component"), default="page", help="Audit scope")
    parser.add_argument("--baseline-url", default=None, help="Baseline loopback URL for redesign preservation check")
    parser.add_argument("--baseline-html", default=None, help="Baseline static HTML path for redesign preservation check")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    if args.baseline_url and args.baseline_html:
        print(json.dumps({"status": "FAIL", "error": "Specify at most one of --baseline-url or --baseline-html"}))
        return 1
    if args.allow_local_js and not args.url:
        print(json.dumps({"status": "FAIL", "error": "--allow-local-js is only permitted with --url (never static HTML)"}))
        return 1

    cleanup_tmp = None
    try:
        if args.preview_dir:
            preview_dir = validate_no_symlink_path(Path(args.preview_dir), must_exist=False)
            preview_dir.mkdir(parents=True, exist_ok=True)
        elif args.url or args.baseline_url or args.baseline_html:
            preview_dir = create_ephemeral_scratch_dir(
                Path(os.environ.get("VISUAL_CRAFT_SCRATCH_ROOT", str(Path.cwd())))
            )
        else:
            cleanup_tmp = tempfile.TemporaryDirectory(prefix="vc_audit_")
            preview_dir = Path(cleanup_tmp.name)

        baseline_html_path: Optional[Path] = Path(args.baseline_html) if args.baseline_html else None
        if args.url:
            report = audit_url_perception(
                args.url,
                preview_dir,
                allow_local_js=args.allow_local_js,
                scope=args.scope,
                baseline_html=baseline_html_path,
                baseline_url=args.baseline_url,
            )
            report["target"] = _san_detail_with_urls(args.url, max_len=240)
            report["target_url_parts"] = _san_url_components(args.url)
        else:
            target = validate_no_symlink_path(
                Path(args.target),
                must_exist=True,
                allowed_suffixes=(".pptx", ".html", ".htm", *IMAGE_SUFFIXES, *MEDIA_SUFFIXES),
            )
            suffix = target.suffix.lower()
            if suffix == ".pptx":
                report = audit_pptx_perception(target, preview_dir)
            elif suffix in HTML_SUFFIXES:
                report = audit_html_perception(
                    target,
                    preview_dir,
                    scope=args.scope,
                    baseline_html=baseline_html_path,
                    baseline_url=args.baseline_url,
                )
            elif suffix in IMAGE_SUFFIXES:
                report = audit_image_perception(target)
            else:
                report = audit_media_perception(target, preview_dir)
            report["target"] = _san(str(target), max_len=400)

        print(json.dumps(report, indent=2))
        return _exit_code_for_status(str(report.get("status", "FAIL")))
    except (ValueError, FileNotFoundError, OSError) as exc:
        print(json.dumps({"status": "FAIL", "error": _san_detail_with_urls(str(exc), max_len=240)}))
        return 1
    finally:
        if cleanup_tmp is not None:
            cleanup_tmp.cleanup()


if __name__ == "__main__":
    sys.exit(main())
