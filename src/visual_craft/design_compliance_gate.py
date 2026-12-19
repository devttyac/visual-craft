#!/usr/bin/env python3
"""Deterministic V1 token, OKLCH WCAG 2.1, rejected-pattern, and AI-slop gate.

Exit codes:
  0  PASS
  1  FAIL (unauthorized raw style tokens, deterministic rejected pattern, or WCAG AA failure)
  2  WARN_ESCALATE_V2 (ungrounded AI-slop defaults not in DESIGN.md frontmatter allow list)
"""

from __future__ import annotations

import argparse
import html.parser
import json
import math
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

import yaml
from pptx import Presentation

from visual_craft.vc_common import sanitize_untrusted_text, validate_no_symlink_path, validate_pptx_archive

DEFAULT_REJECTED = Path(__file__).resolve().parent / "data" / "rejected-patterns.yaml"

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
CONTROL_WS_RE = re.compile(r"[\x00-\x20]+")
ACTIVE_URI_RE = re.compile(
    r"(?:(?:java|vb)script:|data:(?:text/html|image/svg\+xml))",
    re.IGNORECASE,
)
SRI_INTEGRITY_RE = re.compile(
    r"^(?:sha256-[A-Za-z0-9+/]{43}=|sha384-[A-Za-z0-9+/]{64}|sha512-[A-Za-z0-9+/]{86}==)$"
)
CSS_REMOTE_IMPORT_RE = re.compile(r"@import\b", re.IGNORECASE)
CSS_EXTERNAL_URL_RE = re.compile(r"url\(\s*['\"]?\s*(?:https?:|file:|//|data:image/svg\+xml|data:text/html)", re.IGNORECASE)
MAX_FINDINGS = 200
MAX_TEXT_FILE_BYTES = 10 * 1024 * 1024
MAX_META_FILE_BYTES = 2 * 1024 * 1024


def _read_text_bounded(path: Path, max_bytes: int = MAX_TEXT_FILE_BYTES) -> str:
    size = path.stat().st_size
    if size > max_bytes:
        raise ValueError(f"File {path.name} ({size} bytes) exceeds {max_bytes}-byte limit")
    return path.read_text(encoding="utf-8")

COLOR_PROPS = frozenset({
    "color", "background", "background-color", "border-color",
    "outline-color", "fill", "stroke", "text-decoration-color",
})
TEXT_SIZE_PROPS = frozenset({"font-size"})
FONT_PROPS = frozenset({"font-family", "font"})

PURPLE_GRADIENT_RE = re.compile(
    r"(linear-gradient|radial-gradient)\([^)]*(?:#(?:7c3aed|8b5cf6|9333ea|a855f7|6366f1|6d28d9|5b21b6)|purple|violet|oklch\([^)]*\s+(?:2[6-9]\d|3[0-2]\d))[^)]*(?:#fff|#ffffff|white|oklch\(\s*(?:0\.9\d|9\d%))",
    re.IGNORECASE,
)
PURPLE_GRADIENT_REV_RE = re.compile(
    r"(linear-gradient|radial-gradient)\([^)]*(?:#fff|#ffffff|white|oklch\(\s*(?:0\.9\d|9\d%))[^)]*(?:#(?:7c3aed|8b5cf6|9333ea|a855f7|6366f1|6d28d9|5b21b6)|purple|violet|oklch\([^)]*\s+(?:2[6-9]\d|3[0-2]\d))",
    re.IGNORECASE,
)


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
    if not path or not path.is_file():
        return info
    text = _read_text_bounded(path, max_bytes=MAX_META_FILE_BYTES)
    info["active"] = True
    fm_match = re.match(r"\A---\r?\n(.*?)\r?\n---(?:\r?\n|\Z)", text, re.DOTALL)
    if fm_match:
        fm = yaml.safe_load(fm_match.group(1)) or {}
        if isinstance(fm, dict):
            allow = fm.get("allow") or []
            if isinstance(allow, list):
                info["allow"] = {str(x).strip().lower() for x in allow}
            fonts = fm.get("fonts") or []
            if isinstance(fonts, list):
                info["allowed_fonts"] = {str(f).strip().lower() for f in fonts}
            colors = fm.get("colors") or []
            if isinstance(colors, list):
                info["allowed_colors"] = {str(c).strip().lower() for c in colors}
            pairs = fm.get("contrast_pairs") or []
            if isinstance(pairs, list):
                info["contrast_pairs"] = pairs
    return info


def load_rejected_patterns(path: Path) -> List[Dict[str, Any]]:
    if not path.is_file():
        return []
    data = yaml.safe_load(_read_text_bounded(path, max_bytes=MAX_META_FILE_BYTES)) or {}
    return [p for p in (data.get("patterns") or []) if isinstance(p, dict)]


def check_deterministic_rejected(
    content_blob: str,
    target_kind: str,
    patterns: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    findings: List[Dict[str, Any]] = []
    lower_blob = content_blob.lower()
    for p in patterns:
        if p.get("detector_type") != "deterministic":
            continue
        scope = [str(s).lower() for s in (p.get("scope") or [])]
        if scope and target_kind not in scope:
            continue
        spec = str(p.get("pattern") or "")
        if spec.startswith("paired:"):
            parts = [part.strip().lower() for part in spec[len("paired:"):].split("+") if part.strip()]
            if parts and all(part in lower_blob for part in parts):
                safe_id = sanitize_untrusted_text(p.get("id"), max_len=80)
                safe_parts = [sanitize_untrusted_text(part, max_len=60) for part in parts]
                findings.append({
                    "code": "rejected-pattern-match",
                    "pattern_id": safe_id,
                    "severity": "HARD_FAIL",
                    "detail": f"Matched paired rejected tokens: {' + '.join(safe_parts)}",
                })
        elif spec.startswith("regex:"):
            rx = re.compile(spec[len("regex:"):])
            if rx.search(content_blob):
                safe_id = sanitize_untrusted_text(p.get("id"), max_len=80)
                findings.append({
                    "code": "rejected-pattern-match",
                    "pattern_id": safe_id,
                    "severity": "HARD_FAIL",
                    "detail": f"Matched deterministic pattern {safe_id}",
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
    """Detect inline HTML event handlers, active URIs, unpinned scripts, and <svg> script vectors."""

    def __init__(self, *, allow_inline_script: bool = False) -> None:
        super().__init__()
        self.svg_depth = 0
        self.allow_inline_script = allow_inline_script
        self.vectors: List[str] = []

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        tl = tag.lower()
        attrs_map = {(k or "").lower(): (v or "") for k, v in attrs}
        if tl == "svg":
            self.svg_depth += 1
        elif self.svg_depth > 0 and tl in ("script", "foreignobject"):
            self.vectors.append(f"svg-{tl}")
        elif tl in ("iframe", "frame", "object", "embed", "applet", "base"):
            self.vectors.append(f"html-{tl}")
        elif tl == "meta" and attrs_map.get("http-equiv", "").strip().lower() == "refresh":
            self.vectors.append("html-meta-refresh")
        elif tl == "link":
            href = attrs_map.get("href", "").strip().lower()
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

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "svg" and self.svg_depth > 0:
            self.svg_depth -= 1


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
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    raw_text = _read_text_bounded(target, max_bytes=MAX_TEXT_FILE_BYTES)
    ext_kind = "css" if target.suffix.lower() == ".css" else "html"
    findings = check_deterministic_rejected(raw_text, ext_kind, patterns)
    warnings: List[Dict[str, Any]] = []

    if ext_kind == "css":
        style_blocks = [CSS_COMMENT_RE.sub(" ", raw_text)]
    else:
        scanner = _ActiveVectorScanner(allow_inline_script=allow_inline_script)
        scanner.feed(raw_text)
        for vec in scanner.vectors[:10]:
            findings.append({
                "code": "active-html-svg-script-vector",
                "severity": "HARD_FAIL",
                "vector": sanitize_untrusted_text(vec, max_len=80),
            })
        style_blocks = [CSS_COMMENT_RE.sub(" ", blk) for blk in STYLE_TAG_RE.findall(raw_text)]
        # Strip <svg> blocks before scanning inline HTML style="..." so SVG geometry is never misread.
        html_no_svg = SVG_BLOCK_RE.sub("", raw_text)
        for m in INLINE_STYLE_RE.finditer(html_no_svg):
            inline_decl = m.group(1) if m.group(1) is not None else (m.group(2) or "")
            style_blocks.append(f"inline-element {{ {CSS_COMMENT_RE.sub(' ', inline_decl)} }}")

    css_vars: Dict[str, str] = {}
    has_root_tokens = False
    parsed_rules: List[Tuple[str, List[Tuple[str, str]]]] = []
    for block in style_blocks:
        if CSS_REMOTE_IMPORT_RE.search(block):
            findings.append({
                "code": "active-html-svg-script-vector",
                "severity": "HARD_FAIL",
                "vector": "css-@import",
                "detail": "CSS @import rule is disallowed in static compliance audit",
            })
        if CSS_EXTERNAL_URL_RE.search(block):
            findings.append({
                "code": "active-html-svg-script-vector",
                "severity": "HARD_FAIL",
                "vector": "css-external-url",
                "detail": "Remote/file/active CSS url() reference is disallowed",
            })
        for sel, decls_str in _iter_css_rules(block):
            sel_clean = sel.strip()
            decls = _parse_declarations(decls_str)
            parsed_rules.append((sel_clean, decls))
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
                        "severity": "HARD_FAIL",
                        "selector": "DESIGN.md contrast_pairs",
                        "ratio": round(ratio, 2),
                        "required": floor,
                    })

    for sel, decls in parsed_rules:
        rule_fg: Optional[str] = None
        rule_bg: Optional[str] = None
        is_large_sel = bool(re.search(r"\b(h1|h2|display|hero)\b", sel, re.IGNORECASE))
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
                            "severity": "HARD_FAIL",
                            "selector": safe_sel,
                            "property": prop,
                            "value": safe_val,
                        })

            if prop in FONT_PROPS:
                if "inter" in val_lower and "font:inter" not in allow and is_large_sel:
                    warnings.append({
                        "code": "ungrounded-default-font",
                        "severity": "WARN_ESCALATE_V2",
                        "selector": safe_sel,
                        "value": safe_val,
                    })
                elif "roboto" in val_lower and "font:roboto" not in allow and is_large_sel:
                    warnings.append({
                        "code": "ungrounded-default-font",
                        "severity": "WARN_ESCALATE_V2",
                        "selector": safe_sel,
                        "value": safe_val,
                    })

            if prop in ("background", "background-image") and "gradient:purple" not in allow:
                resolved_bg = _resolve_var(val, css_vars)
                if PURPLE_GRADIENT_RE.search(resolved_bg) or PURPLE_GRADIENT_REV_RE.search(resolved_bg):
                    warnings.append({
                        "code": "ungrounded-purple-gradient",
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
                        "severity": "HARD_FAIL",
                        "selector": safe_sel,
                        "fg": sanitize_untrusted_text(fg_resolved, max_len=64),
                        "bg": sanitize_untrusted_text(bg_resolved, max_len=64),
                        "ratio": round(ratio, 2),
                        "required": floor,
                    })

    # 3-column rounded card grid heuristic
    combined_css = "\n".join(style_blocks)
    if (
        "layout:3col-grid" not in allow
        and re.search(r"repeat\(\s*3\s*,", combined_css)
        and re.search(r"\.card\b", combined_css)
        and re.search(r"border-radius\s*:\s*8px", combined_css)
    ):
        warnings.append({
            "code": "ungrounded-3col-card-grid",
            "severity": "WARN_ESCALATE_V2",
            "detail": "Detected repeat(3, ...) + .card + border-radius: 8px without allow: [layout:3col-grid]",
        })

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
                        "severity": "WARN_ESCALATE_V2",
                        "slide": slide_idx,
                        "font": safe_font,
                    })
                if design["active"] and design["allowed_fonts"] and fl not in design["allowed_fonts"]:
                    findings.append({
                        "code": "unauthorized-pptx-font",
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
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    validate_pptx_archive(target)
    prs = Presentation(str(target))
    text_chunks: List[str] = []
    hex_tokens_seen: Set[str] = set()
    findings: List[Dict[str, Any]] = []
    warnings: List[Dict[str, Any]] = []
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
    return findings, warnings


def main() -> int:
    parser = argparse.ArgumentParser(description="Visual Craft V1 Design Compliance Gate")
    parser.add_argument("--target", required=True, help="Path to HTML, CSS, or PPTX artifact")
    parser.add_argument("--design-md", default=None, help="Optional path to DESIGN.md")
    parser.add_argument("--rejected-patterns", default=str(DEFAULT_REJECTED))
    parser.add_argument("--allow-inline-script", action="store_true", help="Allow non-JSON inline <script> in interactive viz templates")
    parser.add_argument("--json", action="store_true", help="Emit structured JSON report")
    args = parser.parse_args()

    try:
        target = validate_no_symlink_path(
            Path(args.target), must_exist=True, allowed_suffixes=(".html", ".htm", ".css", ".pptx")
        )
        design_path = (
            validate_no_symlink_path(Path(args.design_md), must_exist=True, allowed_suffixes=(".md",))
            if args.design_md
            else None
        )
        rejected_path = validate_no_symlink_path(
            Path(args.rejected_patterns), must_exist=True, allowed_suffixes=(".yaml", ".yml")
        )
        design = parse_design_md(design_path)
        patterns = load_rejected_patterns(rejected_path)

        suffix = target.suffix.lower()
        if suffix in (".html", ".htm", ".css"):
            findings, warnings = audit_html_css(
                target, design, patterns, allow_inline_script=bool(args.allow_inline_script)
            )
        else:
            findings, warnings = audit_pptx(target, design, patterns)
    except (ValueError, FileNotFoundError, yaml.YAMLError, re.error) as exc:
        print(json.dumps({"status": "FAIL", "error": sanitize_untrusted_text(str(exc), max_len=200)}))
        return 1

    findings_truncated = len(findings) > MAX_FINDINGS
    if findings_truncated:
        findings = findings[:MAX_FINDINGS]
    warnings_truncated = len(warnings) > MAX_FINDINGS
    if warnings_truncated:
        warnings = warnings[:MAX_FINDINGS]
    status = "FAIL" if findings else ("WARN_ESCALATE_V2" if warnings else "PASS")
    exit_code = 1 if findings else (2 if warnings else 0)
    report = {
        "status": status,
        "target": sanitize_untrusted_text(str(target), max_len=400),
        "design_md": sanitize_untrusted_text(args.design_md, max_len=400) if args.design_md else None,
        "finding_count": len(findings),
        "findings_truncated": findings_truncated,
        "warning_count": len(warnings),
        "warnings_truncated": warnings_truncated,
        "findings": findings,
        "warnings": warnings,
    }
    print(json.dumps(report, indent=2))
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
