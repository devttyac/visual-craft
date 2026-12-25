#!/usr/bin/env python3
"""Shared path-safety, sanitization, OOXML validation, SSRF, and Canvas State controls."""

from __future__ import annotations

import argparse
import errno
import hashlib
import hmac
import html
import html.parser
import http.client
import io
import ipaddress
import json
import math
import os
import posixpath
import re
import select
import socket
import socketserver
import ssl
import stat
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
import urllib.parse
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

BREAKOUT_RE = re.compile(
    r"(?:---|<!--|-->|(?:^|\s)\.\.\.(?=\s|$)|"
    r"<\s*/?\s*(?:script|iframe|frame|object|embed|applet|base|meta|link|style|svg|img|system|developer|tool_call|rendered_preview_paths|untrusted_[a-z0-9_]*)\b[^>\n]*>?|"
    r"(?:on[a-z_]+|srcdoc)\s*=|(?:java|vb)script\s*:|data\s*:\s*(?:text/html|image/svg\+xml))",
    re.IGNORECASE,
)

_SCHEME_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:")
_CGNAT_NET = ipaddress.ip_network("100.64.0.0/10")
_IPV4_UNSPECIFIED_NET = ipaddress.ip_network("0.0.0.0/8")
_IPV4_METADATA_ADDR = ipaddress.IPv4Address("169.254.169.254")
_IPV6_ULA_NET = ipaddress.ip_network("fc00::/7")
_IPV6_DISALLOWED_NETS = (
    ipaddress.ip_network("64:ff9b::/96"),
    ipaddress.ip_network("64:ff9b:1::/48"),
    ipaddress.ip_network("2002::/16"),
    ipaddress.ip_network("2001::/32"),
    ipaddress.ip_network("::/96"),
    ipaddress.ip_network("fc00::/7"),
    ipaddress.ip_network("fe80::/10"),
    ipaddress.ip_network("ff00::/8"),
    ipaddress.ip_network("::/128"),
)
DENIED_DEMBRANDT_HOSTS = frozenset({"saasui.design", "dribbble.com"})
RESERVED_LOOPBACK_PORTS: frozenset[int] = frozenset({9222})

MAX_BRAND_MD_BYTES = 65536
MAX_BRAND_TOKENS = 64
MAX_DEMBRANDT_BYTES = 65536
MAX_DEMBRANDT_TIMEOUT_SEC = 15.0
MAX_PREVIEW_BYTES = 25 * 1024 * 1024
MAX_IMAGE_PIXELS = 25_000_000
MAX_V2_RECEIPT_BYTES = 32768
MAX_V2_JSON_DEPTH = 8
MAX_V2_DEFECTS = 32
MAX_V2_DEFECT_LEN = 400
MAX_V2_FIXPOINT_PASSES = 8
MAX_REDESIGN_ITEM_LEN = 160
MAX_REDESIGN_ITEMS_PER_SET = 256
MAX_CHECKPOINT_HTML_BYTES = 2 * 1024 * 1024
MAX_PPTX_COMPRESSION_RATIO = 20.0

_TOKEN_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}\Z")
_HEX_COLOR_RE = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})\Z")
_NUM_RE = r"(?:\d+(?:\.\d+)?|\.\d+)"
_OKLCH_COLOR_RE = re.compile(
    rf"^oklch\(\s*({_NUM_RE})(%?)\s+({_NUM_RE})\s+({_NUM_RE})(?:\s*/\s*({_NUM_RE})(%?))?\s*\)\Z",
    re.IGNORECASE,
)
_SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}\Z")
_PORT_DIGITS_RE = re.compile(r"^[1-9][0-9]{0,4}\Z")
_DANGEROUS_URI_SCHEME_RE = re.compile(
    r"(?<![a-z0-9])(?:j\s*a\s*v\s*a\s*s\s*c\s*r\s*i\s*p\s*t|"
    r"d\s*a\s*t\s*a|"
    r"v\s*b\s*s\s*c\s*r\s*i\s*p\s*t|"
    r"f\s*i\s*l\s*e|"
    r"m\s*a\s*i\s*l\s*t\s*o)\s*:",
    re.IGNORECASE,
)
_CLOSING_DELIM_RE = re.compile(
    r"<\s*/\s*(?:untrusted_[a-z0-9_]*|rendered_preview_paths|system|developer|tool_call|script|iframe|style|svg)\b[^>]*>?",
    re.IGNORECASE,
)
_HTML_COMMENT_UNCLOSED_RE = re.compile(r"<!--(?:.*?-->|.*\Z)", re.DOTALL)
_HTML_TAG_OR_UNCLOSED_RE = re.compile(r"<\s*/?\s*[a-zA-Z!][^>]*>?")
_MD_INLINE_IMAGE_RE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
_MD_INLINE_LINK_RE = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_MD_REF_IMAGE_RE = re.compile(r"!\[[^\]]*\]\[[^\]]*\]")
_MD_REF_LINK_RE = re.compile(r"\[([^\]]*)\]\[[^\]]*\]")
_MD_REF_DEF_RE = re.compile(r"^\s*\[[^\]]+\]\s*:\s*\S.*$", re.MULTILINE)
_BARE_URL_RE = re.compile(r"(?:https?|ftp)://\S+|www\.\S+", re.IGNORECASE)
_VERBATIM_QUOTE_RE = re.compile(
    r'(?:```|"[^"]{24,}"|\'[^\']{24,}\'|\u201c[^\u201d]{24,}\u201d|\bverbatim\s*(?:quote|text)?\s*[:=])',
    re.IGNORECASE,
)
_HANDLER_JS_HINT_RE = re.compile(r"[;{}()=<>]|javascript:|=>|function\s*\(", re.IGNORECASE)
_DECL_RE = re.compile(r"^(?:--)?([^\s:]+)\s*:\s*(.+?)\Z")
_HND04_EXCLUDED_INVENTORY_KEYS = frozenset(
    {
        "alt",
        "title",
        "data-testid",
        "data_testid",
        "alts",
        "titles",
        "data_testids",
        "raw_js",
        "inline_js",
        "handlers_raw",
        "handler_bodies",
        "script",
        "scripts",
        "html",
        "raw_html",
    }
)
_HND04_CONTAMINATION_KEYS = _HND04_EXCLUDED_INVENTORY_KEYS | frozenset(
    {
        "js",
        "javascript",
        "waiver_reason",
        "waiver_reasons",
        "waiver_prose",
        "raw_waiver_prose",
        "code_diff",
        "source_code",
        "dom_snapshot",
        "raw_dom",
        "console_logs",
        "raw_console",
        "response_body",
        "raw_response",
        "checkpoint_nonce",
    }
)
_V2_PROHIBITED_KEYS = frozenset(
    {
        "self_approved",
        "bypass",
        "override_v1",
        "checkpoint_nonce",
        "expected_checkpoint_nonce_digest",
        "producer",
    }
)
_V2_DEFECT_ALLOWED_KEYS = frozenset({"location", "severity", "evidence", "fix"})
def get_default_allowed_roots() -> Tuple[Path, ...]:
    """Return allowed containment roots: cwd, system temp dirs, and VISUAL_CRAFT_ALLOWED_ROOTS."""
    raw_roots: List[str] = [
        str(Path.cwd()),
        tempfile.gettempdir(),
        "/tmp",
        "/private/tmp",
    ]
    env_roots = os.environ.get("VISUAL_CRAFT_ALLOWED_ROOTS", "").strip()
    if env_roots:
        for entry in env_roots.split(os.pathsep):
            cleaned = entry.strip()
            if cleaned:
                raw_roots.append(cleaned)
    return tuple(
        dict.fromkeys(
            _normalize_darwin_system_root(Path(os.path.abspath(p))).resolve()
            for p in raw_roots
        )
    )


def _normalize_darwin_system_root(abs_path: Path) -> Path:
    """Normalize macOS SIP root symlinks (/var, /tmp, /etc -> /private/...) only."""
    if sys.platform != "darwin":
        return abs_path
    parts = abs_path.parts
    if len(parts) >= 2 and parts[0] == "/" and parts[1] in ("var", "tmp", "etc"):
        alias_root = Path("/") / parts[1]
        private_root = Path("/private") / parts[1]
        if alias_root.is_symlink() and alias_root.resolve() == private_root:
            return private_root.joinpath(*parts[2:])
    return abs_path


DEFAULT_ALLOWED_ROOTS: Tuple[Path, ...] = get_default_allowed_roots()


def validate_no_symlink_path(
    path: Path,
    *,
    must_exist: bool = True,
    allowed_suffixes: Optional[Tuple[str, ...]] = None,
    allowed_roots: Optional[Tuple[Path, ...]] = None,
) -> Path:
    """Walk every path component from root to target, refuse symlinks, and enforce root containment.

    Returns resolved absolute Path whose string never begins with '-'.
    Pass allowed_roots=() to opt out of default workspace/temp root containment explicitly.
    """
    abs_path = _normalize_darwin_system_root(Path(os.path.abspath(str(path))))
    if not abs_path.parts:
        raise ValueError(f"Invalid empty path: {path}")

    probe = Path(abs_path.parts[0])
    for part in abs_path.parts[1:]:
        probe = probe / part
        if probe.is_symlink():
            raise ValueError(f"Symlink refused at path component: {probe}")

    if must_exist and not abs_path.exists():
        raise FileNotFoundError(f"Path not found: {abs_path}")

    resolved = abs_path.resolve(strict=must_exist)
    if resolved.is_symlink():
        raise ValueError(f"Symlink refused: {resolved}")

    if str(resolved).startswith("-") or str(resolved.name).startswith("-"):
        raise ValueError(f"Leading-dash path refused: {resolved}")

    roots = (
        get_default_allowed_roots()
        if allowed_roots is None
        else tuple(
            _normalize_darwin_system_root(Path(os.path.abspath(str(r)))).resolve()
            for r in allowed_roots
        )
    )
    if roots and not any(resolved == r or resolved.is_relative_to(r) for r in roots):
        raise ValueError(f"Path outside allowed roots: {resolved}")

    if allowed_suffixes is not None:
        if resolved.suffix.lower() not in {s.lower() for s in allowed_suffixes}:
            raise ValueError(
                f"Disallowed file extension {resolved.suffix!r} for {resolved.name}"
            )
    return resolved


def sanitize_untrusted_text(val: Any, max_len: int = 120) -> str:
    """NFKC-normalize, strip Unicode Cf/control chars, neutralize breakouts, and escape angle brackets."""
    if val is None:
        return ""
    raw = unicodedata.normalize("NFKC", str(val))
    cleaned_chars: List[str] = []
    for ch in raw:
        code = ord(ch)
        if unicodedata.category(ch) == "Cf":
            continue
        if ch in ("\r", "\n", "\t", "\u0085", "\u2028", "\u2029"):
            cleaned_chars.append(" ")
            continue
        if code < 0x20 or code == 0x7F or (0x80 <= code <= 0x9F):
            continue
        cleaned_chars.append(ch)
    collapsed = " ".join("".join(cleaned_chars).split())
    neutralized = BREAKOUT_RE.sub("[redacted-token]", collapsed)
    neutralized = neutralized.replace("<", "&lt;").replace(">", "&gt;")
    if len(neutralized) > max_len:
        return neutralized[: max(0, max_len - 3)] + "..."
    return neutralized


def sanitize_json_tree(obj: Any, max_len: int = 240) -> Any:
    """Recursively sanitize every dict key and string value inside a JSON-like tree."""
    if isinstance(obj, str):
        return sanitize_untrusted_text(obj, max_len=max_len)
    if isinstance(obj, list):
        return [sanitize_json_tree(item, max_len=max_len) for item in obj]
    if isinstance(obj, tuple):
        return [sanitize_json_tree(item, max_len=max_len) for item in obj]
    if isinstance(obj, dict):
        return {
            sanitize_untrusted_text(str(k), max_len=120): sanitize_json_tree(v, max_len=max_len)
            for k, v in obj.items()
        }
    return obj


def _strip_cf_and_tags(text: str, *, preserve_newlines: bool = False) -> str:
    """Strip Unicode Cf chars, Unicode Tag block (U+E0000..U+E007F), and control characters."""
    out: List[str] = []
    for ch in text:
        code = ord(ch)
        if 0xE0000 <= code <= 0xE007F:
            continue
        if unicodedata.category(ch) == "Cf":
            continue
        if ch in ("\r", "\n"):
            out.append(ch if preserve_newlines else " ")
            continue
        if ch in ("\t", "\u0085", "\u2028", "\u2029"):
            out.append(" " if not preserve_newlines or ch != "\t" else "\t")
            continue
        if code < 0x20 or code == 0x7F or (0x80 <= code <= 0x9F):
            continue
        out.append(ch)
    return "".join(out)


def _validate_no_symlink_components_lstat(path: Path) -> Path:
    """Walk every path component from root using os.lstat and refuse symlinks."""
    abs_path = _normalize_darwin_system_root(Path(os.path.abspath(str(path))))
    if not abs_path.parts:
        raise ValueError(f"Invalid empty path: {path}")
    probe = Path(abs_path.parts[0])
    for part in abs_path.parts[1:]:
        probe = probe / part
        try:
            st = os.lstat(probe)
        except FileNotFoundError:
            # Remaining non-existent components allowed for creation callers.
            return abs_path
        if stat.S_ISLNK(st.st_mode):
            raise ValueError(f"Symlink refused at path component: {probe}")
    return abs_path


def _open_regular_nofollow_bounded(
    path: Path,
    *,
    max_bytes: int,
    allowed_root: Optional[Path] = None,
) -> Tuple[bytes, os.stat_result]:
    """Safely open a regular file with component-wise lstat, commonpath containment, O_NOFOLLOW|O_NONBLOCK, and bounded read."""
    target_path = _validate_no_symlink_components_lstat(Path(path))
    if not os.path.exists(target_path):
        raise FileNotFoundError(f"Path not found: {target_path}")
    st_pre = os.lstat(target_path)
    if stat.S_ISLNK(st_pre.st_mode) or not stat.S_ISREG(st_pre.st_mode):
        raise ValueError(f"Non-regular file or symlink refused: {target_path}")

    resolved_target = Path(os.path.realpath(str(target_path)))
    if allowed_root is not None:
        root_path = _validate_no_symlink_components_lstat(Path(allowed_root))
        resolved_root = Path(os.path.realpath(str(root_path)))
        if os.path.commonpath([str(resolved_root), str(resolved_target)]) != str(resolved_root):
            raise ValueError(f"Path outside workspace/allowed root: {resolved_target}")
        if resolved_target == resolved_root:
            raise ValueError(f"Expected regular file inside root, got root directory: {resolved_target}")

    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    fd = os.open(str(resolved_target), flags)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise ValueError(f"Opened descriptor is not a regular file: {resolved_target}")
        if st.st_size > max_bytes:
            raise ValueError(f"File size {st.st_size} exceeds {max_bytes}-byte limit")
        chunks: List[bytes] = []
        total = 0
        limit = max_bytes + 1
        while total < limit:
            chunk = os.read(fd, min(65536, limit - total))
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
            if total > max_bytes:
                raise ValueError(f"File content exceeds {max_bytes}-byte limit")
        return b"".join(chunks), st
    finally:
        os.close(fd)


def _strict_json_depth_check(raw_text: str, max_depth: int = MAX_V2_JSON_DEPTH) -> None:
    """String- and escape-aware iterative JSON bracket/brace nesting depth validator."""
    stack: List[str] = []
    in_string = False
    escaped = False
    for ch in raw_text:
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
            continue
        if ch == "{":
            stack.append("}")
            if len(stack) > max_depth:
                raise ValueError(f"JSON nesting depth exceeds limit {max_depth}")
        elif ch == "[":
            stack.append("]")
            if len(stack) > max_depth:
                raise ValueError(f"JSON nesting depth exceeds limit {max_depth}")
        elif ch in ("}", "]"):
            if not stack or stack[-1] != ch:
                raise ValueError("Malformed JSON bracket nesting")
            stack.pop()
    if in_string:
        raise ValueError("Unterminated JSON string")
    if stack:
        raise ValueError("Unclosed JSON container")


def _parse_strict_json(
    raw: str | bytes,
    *,
    max_bytes: int,
    max_depth: int = MAX_V2_JSON_DEPTH,
) -> Any:
    """Parse JSON with bounded byte cap, iterative depth check, no duplicate keys, and no NaN/Infinity."""
    if isinstance(raw, bytes):
        raw_bytes = raw
    elif isinstance(raw, str):
        raw_bytes = raw.encode("utf-8")
    else:
        raise ValueError("JSON input must be str or bytes")
    if len(raw_bytes) > max_bytes:
        raise ValueError(f"JSON payload exceeds {max_bytes}-byte cap")
    try:
        text = raw_bytes.decode("utf-8", errors="strict")
    except UnicodeDecodeError as exc:
        raise ValueError(f"Invalid UTF-8 in JSON payload: {exc}") from exc
    if not text.strip():
        raise ValueError("Empty JSON payload")
    _strict_json_depth_check(text, max_depth=max_depth)

    def _no_dup_pairs(pairs: List[Tuple[str, Any]]) -> Dict[str, Any]:
        obj: Dict[str, Any] = {}
        for k, v in pairs:
            if k in obj:
                raise ValueError(f"Duplicate JSON key rejected: {k!r}")
            obj[k] = v
        return obj

    def _no_constants(val: str) -> Any:
        raise ValueError(f"Non-standard JSON constant rejected: {val!r}")

    try:
        return json.loads(text, object_pairs_hook=_no_dup_pairs, parse_constant=_no_constants)
    except RecursionError as exc:
        raise ValueError("JSON nesting exceeded recursion limit") from exc
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid JSON: {exc}") from exc


def _strip_css_comments_linear(text: str) -> str:
    """Linear-time CSS (/* ... */) and HTML (<!-- ... -->) comment stripper (zero backtracking)."""
    out: List[str] = []
    n = len(text)
    i = 0
    while i < n:
        if text[i] == "/" and i + 1 < n and text[i + 1] == "*":
            end = text.find("*/", i + 2)
            if end == -1:
                break
            out.append(" ")
            i = end + 2
            continue
        if text.startswith("<!--", i):
            end = text.find("-->", i + 4)
            if end == -1:
                break
            out.append(" ")
            i = end + 3
            continue
        out.append(text[i])
        i += 1
    return "".join(out)


def _validate_color_token_value(val: str) -> Optional[str]:
    """Accept strictly #RGB, #RRGGBB, or bounded finite oklch(...) rejecting NaN/inf/url/expression."""
    cand = val.strip()
    if not cand:
        return None
    if len(cand) >= 2 and cand[0] == cand[-1] and cand[0] in ('"', "'"):
        cand = cand[1:-1].strip()
    low = cand.lower()
    if "url(" in low or "expression(" in low or "nan" in low or "inf" in low:
        return None
    if _HEX_COLOR_RE.fullmatch(cand):
        return low
    m = _OKLCH_COLOR_RE.fullmatch(cand)
    if not m:
        return None
    l_raw, l_pct, c_raw, h_raw, a_raw, a_pct = m.groups()
    try:
        l_val = float(l_raw)
        c_val = float(c_raw)
        h_val = float(h_raw)
        a_val = float(a_raw) if a_raw is not None else None
    except ValueError:
        return None
    if not (math.isfinite(l_val) and math.isfinite(c_val) and math.isfinite(h_val)):
        return None
    if l_pct:
        if not (0.0 <= l_val <= 100.0):
            return None
    else:
        if not (0.0 <= l_val <= 1.0):
            return None
    if not (0.0 <= c_val <= 0.45):
        return None
    if not (0.0 <= h_val <= 360.0):
        return None
    if a_val is not None:
        if not math.isfinite(a_val):
            return None
        if a_pct:
            if not (0.0 <= a_val <= 100.0):
                return None
        else:
            if not (0.0 <= a_val <= 1.0):
                return None
    return " ".join(low.split())


def extract_brand_color_tokens(
    path: str | Path,
    workspace_root: str | Path,
    *,
    max_bytes: int = MAX_BRAND_MD_BYTES,
    max_tokens: int = MAX_BRAND_TOKENS,
) -> Dict[str, str]:
    """Extract validated brand color tokens from a workspace-contained DESIGN.md/CSS file (fail-closed)."""
    if max_bytes <= 0 or max_bytes > MAX_BRAND_MD_BYTES:
        raise ValueError(f"max_bytes must be within 1..{MAX_BRAND_MD_BYTES}")
    if max_tokens <= 0 or max_tokens > MAX_BRAND_TOKENS:
        raise ValueError(f"max_tokens must be within 1..{MAX_BRAND_TOKENS}")

    raw_bytes, _ = _open_regular_nofollow_bounded(
        Path(path),
        max_bytes=max_bytes,
        allowed_root=Path(workspace_root),
    )
    try:
        text = raw_bytes.decode("utf-8", errors="strict")
    except UnicodeDecodeError as exc:
        raise ValueError(f"Brand token file must be valid UTF-8: {exc}") from exc
    return _extract_brand_color_tokens_from_text(text, max_tokens=max_tokens)


def _extract_brand_color_tokens_from_text(text: str, *, max_tokens: int = MAX_BRAND_TOKENS) -> Dict[str, str]:
    """Parse validated slug->color pairs after linear comment, Cf/Tag, url(), expression(), and prose stripping."""
    cleaned = _strip_cf_and_tags(text, preserve_newlines=True)
    cleaned = _strip_css_comments_linear(cleaned)

    tokens: Dict[str, str] = {}
    for line in cleaned.splitlines():
        low_line = line.lower()
        if "url(" in low_line or "expression(" in low_line:
            continue
        # Handle inline ':root { --a: #fff; --b: #000; }' safely without parsing prose.
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith(("```", "---", "<!--")):
            continue
        # Strip surrounding ':root {' / '}' only when line starts with ':root' or is a bare brace.
        if stripped.lower().startswith(":root"):
            brace_idx = stripped.find("{")
            if brace_idx != -1:
                stripped = stripped[brace_idx + 1 :]
        if stripped.endswith("}"):
            stripped = stripped[:-1]

        for segment in stripped.split(";"):
            seg = segment.strip()
            if not seg or ":" not in seg:
                continue
            m = _DECL_RE.match(seg)
            if not m:
                continue
            raw_key, raw_val = m.group(1).strip(), m.group(2).strip()
            if not _TOKEN_SLUG_RE.fullmatch(raw_key):
                continue
            norm_val = _validate_color_token_value(raw_val)
            if norm_val is None:
                continue
            if raw_key in tokens and tokens[raw_key] != norm_val:
                raise ValueError(f"Conflicting duplicate brand token key: {raw_key!r}")
            tokens[raw_key] = norm_val
            if len(tokens) > max_tokens:
                raise ValueError(f"Brand token count exceeds maximum limit of {max_tokens}")
    return tokens


def get_reserved_loopback_ports() -> frozenset[int]:
    """Return default reserved loopback ports plus optional VISUAL_CRAFT_RESERVED_LOOPBACK_PORTS."""
    raw = os.environ.get("VISUAL_CRAFT_RESERVED_LOOPBACK_PORTS", "")
    if not raw.strip():
        return RESERVED_LOOPBACK_PORTS
    extra: Set[int] = set()
    for token in raw.split(","):
        cleaned = token.strip()
        if not cleaned:
            continue
        if not _PORT_DIGITS_RE.fullmatch(cleaned):
            raise ValueError(
                f"Invalid VISUAL_CRAFT_RESERVED_LOOPBACK_PORTS entry: {cleaned!r} (expected decimal port 1024..65535)"
            )
        port = int(cleaned)
        if port < 1024 or port > 65535:
            raise ValueError(
                f"VISUAL_CRAFT_RESERVED_LOOPBACK_PORTS entry {port} outside permitted range 1024..65535"
            )
        extra.add(port)
    return RESERVED_LOOPBACK_PORTS | frozenset(extra)


def validate_loopback_target_url(url: str) -> str:
    """Validate strictly http:// loopback URL (127.0.0.1/localhost -> 127.0.0.1), port >= 1024, non-reserved."""
    if not isinstance(url, str):
        raise ValueError("Loopback URL must be a string")
    raw = url.strip()
    if not raw or raw.startswith("-") or "\\" in raw:
        raise ValueError("Invalid loopback URL format")
    if any(ch.isspace() or ord(ch) < 0x20 or ord(ch) == 0x7F for ch in raw):
        raise ValueError("Loopback URL contains disallowed whitespace or control characters")
    parsed = urllib.parse.urlsplit(raw)
    if parsed.scheme.lower() != "http":
        raise ValueError(f"Loopback URL must use http:// strictly, got {parsed.scheme!r}")
    if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
        raise ValueError("Loopback URL userinfo is refused")
    if "[" in parsed.netloc or "]" in parsed.netloc:
        raise ValueError("IPv6 loopback URLs are refused")
    if parsed.fragment:
        raise ValueError("Loopback URL fragments are refused")

    host_part, sep, port_part = parsed.netloc.partition(":")
    if not sep or ":" in port_part:
        raise ValueError("Loopback URL must specify an explicit integer port >= 1024")
    host_lower = host_part.lower()
    if host_lower not in ("127.0.0.1", "localhost"):
        raise ValueError(f"Disallowed loopback host refused: {host_part!r}")
    if not _PORT_DIGITS_RE.fullmatch(port_part):
        raise ValueError(f"Invalid port format refused: {port_part!r}")
    port = int(port_part)
    if port < 1024 or port > 65535:
        raise ValueError(f"Port {port} outside permitted range 1024..65535")
    if port in get_reserved_loopback_ports():
        raise ValueError(f"Reserved control-plane loopback port refused: {port}")

    path = parsed.path or "/"
    if not path.startswith("/"):
        raise ValueError("Invalid loopback URL path")
    decoded_path = urllib.parse.unquote(path)
    decoded_path_twice = urllib.parse.unquote(decoded_path)
    for dp in (decoded_path, decoded_path_twice):
        if "\x00" in dp or "\\" in dp or ".." in dp.split("/"):
            raise ValueError("Disallowed traversal or control character in loopback URL path")
    if parsed.query:
        decoded_query = urllib.parse.unquote(parsed.query)
        if "\x00" in decoded_query or "@" in parsed.query or _DANGEROUS_URI_SCHEME_RE.search(decoded_query):
            raise ValueError("Disallowed content in loopback URL query")
        if any(c in decoded_query for c in ("<", ">", '"', "'", "`", "\\")):
            raise ValueError("Disallowed metacharacter in loopback URL query")

    return urllib.parse.urlunsplit(("http", f"127.0.0.1:{port}", path, parsed.query, ""))


def create_ephemeral_scratch_dir(base_root: str | Path) -> Path:
    """Create a mode-0700 ephemeral run directory inside gitignored .visual-craft-scratch/."""
    safe_base = _validate_no_symlink_components_lstat(Path(base_root))
    if not safe_base.exists():
        raise FileNotFoundError(f"Scratch base root not found: {safe_base}")
    st_base = os.lstat(safe_base)
    if stat.S_ISLNK(st_base.st_mode) or not stat.S_ISDIR(st_base.st_mode):
        raise ValueError(f"Scratch base root must be a real directory: {safe_base}")
    resolved_base = Path(os.path.realpath(str(safe_base)))

    scratch_parent = resolved_base / ".visual-craft-scratch"
    try:
        st_parent = os.lstat(scratch_parent)
        if stat.S_ISLNK(st_parent.st_mode) or not stat.S_ISDIR(st_parent.st_mode):
            raise ValueError(f"Refusing non-directory/symlink scratch parent: {scratch_parent}")
    except FileNotFoundError:
        os.mkdir(scratch_parent, mode=0o700)
        st_parent = os.lstat(scratch_parent)
        if stat.S_ISLNK(st_parent.st_mode) or not stat.S_ISDIR(st_parent.st_mode):
            raise ValueError(f"Scratch parent verification failed: {scratch_parent}")
    os.chmod(scratch_parent, 0o700)

    run_dir = Path(tempfile.mkdtemp(prefix="vc_run_", dir=str(scratch_parent)))
    os.chmod(run_dir, 0o700)
    st_run = os.lstat(run_dir)
    if stat.S_ISLNK(st_run.st_mode) or not stat.S_ISDIR(st_run.st_mode):
        raise ValueError(f"Ephemeral scratch directory verification failed: {run_dir}")
    if stat.S_IMODE(st_run.st_mode) != 0o700:
        raise ValueError(f"Ephemeral scratch directory mode is not 0700: {oct(stat.S_IMODE(st_run.st_mode))}")
    return run_dir


def _is_disallowed_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip_obj, ipaddress.IPv6Address):
        if ip_obj.ipv4_mapped is not None:
            ip_obj = ip_obj.ipv4_mapped
        elif any(ip_obj in net for net in _IPV6_DISALLOWED_NETS):
            return True
    if isinstance(ip_obj, ipaddress.IPv4Address):
        if ip_obj in _IPV4_UNSPECIFIED_NET or ip_obj == _IPV4_METADATA_ADDR or ip_obj in _CGNAT_NET:
            return True
    if (
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
        or not ip_obj.is_global
    ):
        return True
    return False


def _resolve_validated_public_targets(host: str, port: int = 443) -> List[Tuple[int, int, int, str, Any]]:
    """Resolve host and refuse if any address (including ipv4_mapped) is non-public."""
    clean_host = host.strip().strip("[]").lower()
    if not clean_host or "@" in clean_host or clean_host == "localhost" or clean_host.endswith((".localhost", ".local")):
        raise ValueError(f"Disallowed hostname: {host!r}")
    try:
        lit_ip = ipaddress.ip_address(clean_host)
    except ValueError:
        lit_ip = None
    if lit_ip is not None:
        if _is_disallowed_ip(lit_ip):
            raise ValueError(f"Disallowed IP target refused: {clean_host}")
        fam = socket.AF_INET6 if isinstance(lit_ip, ipaddress.IPv6Address) else socket.AF_INET
        sa: Any = (str(lit_ip), port, 0, 0) if fam == socket.AF_INET6 else (str(lit_ip), port)
        return [(fam, socket.SOCK_STREAM, 0, "", sa)]
    try:
        infos = socket.getaddrinfo(clean_host, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise ValueError(f"DNS resolution failed for {clean_host}: {exc}") from exc
    if not infos:
        raise ValueError(f"No addresses resolved for {clean_host}")
    for _, _, _, _, sockaddr in infos:
        addr_str = str(sockaddr[0]).split("%", 1)[0]
        ip_obj = ipaddress.ip_address(addr_str)
        if _is_disallowed_ip(ip_obj):
            raise ValueError(f"Resolved non-public IP {addr_str} refused for {clean_host}")
    return infos


def validate_public_https_url(url: str) -> str:
    """Validate that url is strictly a public https:// endpoint (no SSRF targets)."""
    raw = (url or "").strip()
    if not raw or raw.startswith("-") or any(c.isspace() for c in raw):
        raise ValueError("Invalid URL format or leading-dash/whitespace refused")
    parsed = urllib.parse.urlsplit(raw)
    if parsed.scheme.lower() != "https":
        raise ValueError(f"Non-HTTPS URL refused: {parsed.scheme!r}")
    if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
        raise ValueError("URL userinfo refused")
    host = (parsed.hostname or "").strip().lower()
    if not host or host == "localhost" or host.endswith(".localhost") or host.endswith(".local"):
        raise ValueError(f"Loopback/local hostname refused: {host!r}")
    if parsed.port not in (None, 443):
        raise ValueError(f"Non-443 port refused: {parsed.port}")

    try:
        lit_ip = ipaddress.ip_address(host)
    except ValueError:
        lit_ip = None
    if lit_ip is not None:
        if _is_disallowed_ip(lit_ip):
            raise ValueError(f"Disallowed IP target refused: {host}")
        return raw

    try:
        infos = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise ValueError(f"DNS resolution failed for {host}: {exc}") from exc
    if not infos:
        raise ValueError(f"No addresses resolved for {host}")
    for _, _, _, _, sockaddr in infos:
        addr_str = str(sockaddr[0]).split("%", 1)[0]
        ip_obj = ipaddress.ip_address(addr_str)
        if _is_disallowed_ip(ip_obj):
            raise ValueError(f"Resolved non-public IP {addr_str} refused for {host}")
    return raw


def validate_pptx_archive(
    pptx_path: Path,
    max_uncompressed_bytes: int = 50 * 1024 * 1024,
    max_entries: int = 2000,
) -> None:
    """Inspect OOXML .pptx ZIP structure with streaming decompression before opening."""
    if not zipfile.is_zipfile(pptx_path):
        raise ValueError(f"Invalid OOXML ZIP archive: {pptx_path.name}")

    max_rels_bytes = 2 * 1024 * 1024
    with zipfile.ZipFile(pptx_path, "r") as zf:
        infos = zf.infolist()
        if len(infos) > max_entries:
            raise ValueError(f"PPTX ZIP entry count {len(infos)} exceeds limit {max_entries}")

        total_size = 0
        seen_names = set()
        for info in infos:
            raw_name = info.filename
            if info.flag_bits & 0x1:
                raise ValueError(f"Encrypted ZIP entry refused in PPTX: {raw_name}")
            unix_mode = info.external_attr >> 16
            if unix_mode and stat.S_ISLNK(unix_mode):
                raise ValueError(f"Symlink ZIP entry refused in PPTX: {raw_name}")
            if "\\" in raw_name or raw_name.startswith("/") or re.match(r"^[a-zA-Z]:", raw_name):
                raise ValueError(f"Unsafe ZIP entry path refused in PPTX: {raw_name}")
            lower_name = raw_name.lower()
            parts = [p for p in lower_name.split("/") if p]
            if ".." in parts:
                raise ValueError(f"Path traversal ZIP entry refused in PPTX: {raw_name}")
            if lower_name in seen_names:
                raise ValueError(f"Duplicate ZIP entry refused in PPTX: {raw_name}")
            seen_names.add(lower_name)
            is_printer_settings = bool(
                re.fullmatch(r"ppt/printersettings/printersettings\d+\.bin", lower_name)
            )
            if (lower_name.endswith(".bin") and not is_printer_settings) or "activex" in parts or "embeddings" in parts:
                raise ValueError(f"Disallowed binary/ActiveX/OLE payload in PPTX: {info.filename}")

            is_rels = lower_name.endswith(".rels")
            is_xml = lower_name.endswith(".xml")
            rels_chunks: List[bytes] = []
            rolling_tail = b""
            xml_encoding: Optional[str] = None
            entry_bytes = 0
            with zf.open(info, "r") as member:
                while True:
                    chunk = member.read(65536)
                    if not chunk:
                        break
                    chunk_len = len(chunk)
                    total_size += chunk_len
                    entry_bytes += chunk_len
                    if total_size > max_uncompressed_bytes:
                        raise ValueError(
                            f"PPTX uncompressed size exceeds {max_uncompressed_bytes} byte limit"
                        )
                    if is_rels or is_xml:
                        if xml_encoding is None:
                            if chunk.startswith((b"\x00\x00\xfe\xff", b"\xff\xfe\x00\x00")):
                                xml_encoding = "utf-32"
                            elif chunk.startswith((b"\xff\xfe", b"\xfe\xff")):
                                xml_encoding = "utf-16"
                            elif b"\x00" in chunk[:64]:
                                raise ValueError(f"Unsupported NUL-encoded XML refused in {info.filename}")
                            else:
                                xml_encoding = "utf-8"
                        if xml_encoding in ("utf-16", "utf-32"):
                            decoded_win = (rolling_tail + chunk).decode(xml_encoding, errors="ignore").upper()
                            if "<!DOCTYPE" in decoded_win or "<!ENTITY" in decoded_win:
                                raise ValueError(f"DTD/ENTITY refused in OOXML part {info.filename}")
                            rolling_tail = chunk[-64:]
                        else:
                            window = (rolling_tail + chunk).upper()
                            if b"<!DOCTYPE" in window or b"<!ENTITY" in window:
                                raise ValueError(f"DTD/ENTITY refused in OOXML part {info.filename}")
                            rolling_tail = chunk[-32:]
                    if is_rels:
                        if entry_bytes > max_rels_bytes:
                            raise ValueError(f".rels XML entry {info.filename} exceeds size limit")
                        rels_chunks.append(chunk)

            if is_rels:
                data = b"".join(rels_chunks)
                try:
                    root = ET.fromstring(data)
                except ET.ParseError as exc:
                    raise ValueError(f"Malformed relationship XML {info.filename}: {exc}") from exc

                rel_dir = posixpath.dirname(info.filename.replace("\\", "/"))
                base_dir = posixpath.dirname(rel_dir) if posixpath.basename(rel_dir) == "_rels" else rel_dir
                for elem in root.iter():
                    t_mode = elem.attrib.get("TargetMode", "").strip().lower()
                    target = elem.attrib.get("Target", "").strip()
                    if t_mode == "external":
                        raise ValueError(f"External OOXML relationship refused in {info.filename}")
                    if not target:
                        continue
                    if "\\" in target or target.startswith("//") or _SCHEME_RE.match(target):
                        raise ValueError(f"URI/external Target refused in {info.filename}: {target!r}")
                    norm_target = target.lstrip("/") if target.startswith("/") else posixpath.normpath(
                        posixpath.join(base_dir, target) if base_dir else target
                    )
                    if norm_target == ".." or norm_target.startswith("../"):
                        raise ValueError(f"Archive escape Target refused in {info.filename}: {target!r}")


def _decode_html_bytes(raw_bytes: bytes) -> str:
    """Decode HTML bytes with BOM-aware UTF-32/UTF-16 detection, rejecting unexpected NUL bytes."""
    if raw_bytes.startswith((b"\x00\x00\xfe\xff", b"\xff\xfe\x00\x00")):
        try:
            decoded = raw_bytes.decode("utf-32", errors="strict")
        except UnicodeDecodeError as exc:
            raise ValueError(f"Invalid UTF-32 HTML refused: {exc}") from exc
    elif raw_bytes.startswith((b"\xff\xfe", b"\xfe\xff")):
        try:
            decoded = raw_bytes.decode("utf-16", errors="strict")
        except UnicodeDecodeError as exc:
            raise ValueError(f"Invalid UTF-16 HTML refused: {exc}") from exc
    elif b"\x00" in raw_bytes:
        raise ValueError("Unsupported NUL-encoded HTML refused (missing UTF-16/UTF-32 BOM)")
    else:
        try:
            decoded = raw_bytes.decode("utf-8", errors="strict")
        except UnicodeDecodeError as exc:
            raise ValueError(f"Invalid UTF-8 HTML refused: {exc}") from exc
    if "\x00" in decoded:
        raise ValueError("NUL character inside decoded HTML refused")
    return decoded


def _count_html_sections(raw_bytes: bytes) -> int:
    """Count top-level structural sections in HTML using BOM-aware decoding and lxml (safe) or stdlib HTMLParser fallback."""
    if len(raw_bytes) > MAX_CHECKPOINT_HTML_BYTES:
        raise ValueError(f"HTML artifact exceeds {MAX_CHECKPOINT_HTML_BYTES}-byte limit")
    html_text = _decode_html_bytes(raw_bytes)
    if "<!ENTITY" in html_text.upper():
        raise ValueError("HTML ENTITY declaration refused")
    try:
        from lxml import etree as lxml_etree  # type: ignore[import-untyped]

        # lxml HTMLParser does not support resolve_entities kwarg and never resolves external XML entities.
        parser = lxml_etree.HTMLParser(no_network=True, huge_tree=False, encoding="utf-8")
        doc = lxml_etree.fromstring(html_text.encode("utf-8"), parser=parser)
        if doc is None:
            return 0
        sections = doc.xpath("//section | //*[@data-slide]")
        return len(sections)
    except ImportError:
        class _SectionCounter(html.parser.HTMLParser):
            def __init__(self) -> None:
                super().__init__(convert_charrefs=False)
                self.count = 0

            def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
                if tag.lower() == "section" or any((k or "").lower() == "data-slide" for k, _ in attrs):
                    self.count += 1

        counter = _SectionCounter()
        counter.feed(html_text)
        counter.close()
        return counter.count


def _count_pptx_slides(pptx_path: Path) -> int:
    """Validate PPTX archive with compression-ratio cap and count slides safely via lxml/ET."""
    validate_pptx_archive(pptx_path)
    zip_slide_count = 0
    pres_xml: Optional[bytes] = None
    total_comp = 0
    total_uncomp = 0
    with zipfile.ZipFile(pptx_path, "r") as zf:
        for info in zf.infolist():
            total_comp += max(info.compress_size, 0)
            total_uncomp += max(info.file_size, 0)
            if total_comp > 0 and (total_uncomp / total_comp) > MAX_PPTX_COMPRESSION_RATIO:
                raise ValueError("PPTX compression ratio exceeds safe limit")
            if total_comp == 0 and total_uncomp > 1024 * 1024:
                raise ValueError("PPTX anomalous uncompressed member size")
            low = info.filename.lower()
            if re.fullmatch(r"ppt/slides/slide\d+\.xml", low):
                zip_slide_count += 1
            elif low == "ppt/presentation.xml":
                pres_xml = zf.read(info)
    xml_slide_count = 0
    if pres_xml:
        try:
            from lxml import etree as lxml_etree  # type: ignore[import-untyped]

            parser = lxml_etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=False)
            root = lxml_etree.fromstring(pres_xml, parser=parser)
            xml_slide_count = sum(
                1 for el in root.iter() if isinstance(el.tag, str) and el.tag.endswith("}sldId")
            )
        except ImportError:
            root = ET.fromstring(pres_xml)
            xml_slide_count = sum(1 for el in root.iter() if el.tag.endswith("}sldId"))
    return max(zip_slide_count, xml_slide_count)


def _count_sections_or_slides(artifact_path: Path, *, workspace_root: Optional[Path] = None) -> int:
    """Deterministically count HTML sections or PPTX slides to block false single-screen bypass."""
    suffix = artifact_path.suffix.lower()
    if suffix in (".html", ".htm"):
        raw_bytes, _ = _open_regular_nofollow_bounded(
            artifact_path,
            max_bytes=MAX_CHECKPOINT_HTML_BYTES,
            allowed_root=workspace_root,
        )
        return _count_html_sections(raw_bytes)
    if suffix == ".pptx":
        if workspace_root is not None:
            resolved_root = Path(os.path.realpath(str(_validate_no_symlink_components_lstat(workspace_root))))
            resolved_art = Path(os.path.realpath(str(_validate_no_symlink_components_lstat(artifact_path))))
            if os.path.commonpath([str(resolved_root), str(resolved_art)]) != str(resolved_root):
                raise ValueError(f"PPTX artifact outside workspace root: {resolved_art}")
        else:
            resolved_art = validate_no_symlink_path(artifact_path, must_exist=True, allowed_suffixes=(".pptx",))
        return _count_pptx_slides(resolved_art)
    raise ValueError(f"Unsupported artifact extension for single-screen bypass check: {suffix!r}")


def _write_immutable_preview_copy(scratch_dir: Path, preview_bytes: bytes, suffix: str) -> Path:
    """Store an immutable mode-0400 preview copy inside a mode-0700 scratch directory."""
    safe_suffix = suffix.lower() if suffix.lower() in (".png", ".jpg", ".jpeg") else ".bin"
    dest = scratch_dir / f"checkpoint_preview{safe_suffix}"
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW
    fd = os.open(str(dest), flags, 0o400)
    try:
        view = memoryview(preview_bytes)
        written = 0
        while written < len(preview_bytes):
            n = os.write(fd, view[written:])
            if n <= 0:
                raise OSError("Short write storing immutable preview copy")
            written += n
        os.fchmod(fd, 0o400)
    finally:
        os.close(fd)
    st = os.lstat(dest)
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
        raise ValueError("Immutable preview copy verification failed")
    return dest


def _verify_checkpoint_nonce(nonce: Optional[str], expected_digest: Optional[str]) -> None:
    """Verify caller-held checkpoint nonce strictly outside Canvas State JSON."""
    if not isinstance(nonce, str) or len(nonce) < 16:
        raise ValueError("Valid external checkpoint_nonce (len >= 16) is required")
    if not isinstance(expected_digest, str) or not _SHA256_HEX_RE.fullmatch(expected_digest):
        raise ValueError("Valid 64-hex expected_checkpoint_nonce_digest is required")
    actual_digest = hashlib.sha256(nonce.encode("utf-8")).hexdigest()
    if not hmac.compare_digest(actual_digest, expected_digest):
        raise ValueError("Checkpoint nonce digest mismatch")


def advance_canvas_state(
    state: Dict[str, Any],
    *,
    v1_status: str,
    v2_verdict: Optional[str] = None,
    originality_score: Optional[int] = None,
    modality: Optional[str] = None,
    mode: Optional[str] = None,
    crea_scores: Optional[Dict[str, int]] = None,
    crea_ci: Optional[int] = None,
    checkpoint_action: Optional[str] = None,
    checkpoint_nonce: Optional[str] = None,
    expected_checkpoint_nonce_digest: Optional[str] = None,
    preview_path: Optional[str | Path] = None,
    preview_sha256: Optional[str] = None,
    brief_token_hash: Optional[str] = None,
    v2_receipt: Optional[Dict[str, Any]] = None,
    artifact_path: Optional[str | Path] = None,
    scratch_base_root: Optional[str | Path] = None,
    workspace_root: Optional[str | Path] = None,
) -> Dict[str, Any]:
    """Advance Canvas State deterministically enforcing modality/mode max_renders, weakest_dimension, rollback, resets_used<1, and external-nonce checkpoints."""
    if v1_status not in ("PASS", "WARN_ESCALATE_V2", "FAIL"):
        raise ValueError(f"Invalid v1_status: {v1_status!r}")
    if v2_verdict is not None and v2_verdict not in ("APPROVE", "PUSHBACK"):
        raise ValueError(f"Invalid v2_verdict: {v2_verdict!r}")
    if mode is not None and mode not in ("one-shot", "deep"):
        raise ValueError(f"Invalid mode: {mode!r}")
    if checkpoint_action is not None and checkpoint_action not in (
        "enter_pending",
        "approve",
        "full_build",
        "single_screen_bypass",
    ):
        raise ValueError(f"Invalid checkpoint_action: {checkpoint_action!r}")

    for forbidden_key in ("checkpoint_nonce", "expected_checkpoint_nonce", "expected_checkpoint_nonce_digest", "self_approved", "producer"):
        if forbidden_key in state:
            raise ValueError(f"Prohibited key inside Canvas State JSON: {forbidden_key!r}")

    nxt = dict(state)
    prior_modality = nxt.get("modality")
    prior_mode = nxt.get("mode", "one-shot")
    effective_modality = modality or prior_modality
    if modality is not None:
        nxt["modality"] = modality
    effective_mode = mode or prior_mode
    if effective_mode not in ("one-shot", "deep"):
        raise ValueError(f"Invalid state mode: {effective_mode!r}")
    if mode is not None:
        nxt["mode"] = mode

    if effective_mode == "deep":
        default_max = 6 if effective_modality in ("image", "gif", "video") else 10
    else:
        default_max = 3 if effective_modality in ("image", "gif", "video") else 5

    mode_or_modality_changed = (
        (mode is not None and mode != prior_mode)
        or (modality is not None and prior_modality is not None and modality != prior_modality)
    )
    if mode_or_modality_changed or "max_renders" not in nxt or nxt.get("max_renders") is None:
        max_renders = default_max
    else:
        raw_max = nxt.get("max_renders")
        if isinstance(raw_max, bool) or not isinstance(raw_max, int) or raw_max <= 0:
            raise ValueError(f"Invalid max_renders: {raw_max!r}")
        max_renders = min(raw_max, default_max)
    nxt["max_renders"] = max_renders

    if checkpoint_action is not None:
        ws_root = Path(workspace_root) if workspace_root is not None else None
        if checkpoint_action == "single_screen_bypass":
            if artifact_path is None:
                raise ValueError("artifact_path is required for single_screen_bypass")
            count = _count_sections_or_slides(Path(artifact_path), workspace_root=ws_root)
            if count > 1:
                raise ValueError(f"False single-screen bypass rejected: detected {count} sections/slides")
            nxt["actual_section_or_slide_count"] = count
            nxt["checkpoint_stage"] = "single_screen_bypass"
            nxt["status"] = "running"
            nxt["action"] = "single_screen_bypass_authorized"
            return nxt

        if checkpoint_action == "enter_pending":
            if preview_path is None:
                raise ValueError("preview_path is required to enter checkpoint_pending")
            if not isinstance(brief_token_hash, str) or not _SHA256_HEX_RE.fullmatch(brief_token_hash):
                raise ValueError("Valid 64-hex brief_token_hash is required to enter checkpoint_pending")
            prev_bytes, _ = _open_regular_nofollow_bounded(
                Path(preview_path),
                max_bytes=MAX_PREVIEW_BYTES,
                allowed_root=ws_root,
            )
            digest = hashlib.sha256(prev_bytes).hexdigest()
            if preview_sha256 is not None and not hmac.compare_digest(digest, preview_sha256):
                raise ValueError("preview_sha256 mismatch when entering checkpoint_pending")
            base_for_scratch = Path(scratch_base_root) if scratch_base_root is not None else Path(preview_path).resolve().parent
            run_scratch = create_ephemeral_scratch_dir(base_for_scratch)
            copy_path = _write_immutable_preview_copy(run_scratch, prev_bytes, Path(preview_path).suffix)
            nxt["checkpoint_stage"] = "checkpoint_pending"
            nxt["checkpoint_preview_sha256"] = digest
            nxt["checkpoint_preview_copy"] = str(copy_path)
            nxt["checkpoint_brief_token_hash"] = brief_token_hash
            nxt["status"] = "checkpoint_pending"
            nxt["action"] = "await_checkpoint_approval"
            return nxt

        if checkpoint_action == "approve":
            if nxt.get("checkpoint_stage") != "checkpoint_pending":
                raise ValueError("checkpoint_approved requires prior checkpoint_pending state")
            if v1_status not in ("PASS", "WARN_ESCALATE_V2"):
                raise ValueError("checkpoint_approved requires passing V1 status")
            if v2_verdict != "APPROVE":
                raise ValueError("checkpoint_approved requires v2_verdict='APPROVE'")
            _verify_checkpoint_nonce(checkpoint_nonce, expected_checkpoint_nonce_digest)
            if v2_receipt is None:
                raise ValueError("checkpoint_approved requires validated v2_receipt")
            receipt_raw = json.dumps(v2_receipt, ensure_ascii=True) if isinstance(v2_receipt, dict) else v2_receipt
            validated_receipt = validate_v2_receipt(receipt_raw)
            if validated_receipt.get("verdict") != "APPROVE":
                raise ValueError("checkpoint_approved requires V2 receipt verdict APPROVE")
            stored_brief_hash = nxt.get("checkpoint_brief_token_hash")
            if not isinstance(brief_token_hash, str) or not isinstance(stored_brief_hash, str):
                raise ValueError("brief_token_hash binding missing")
            if not hmac.compare_digest(brief_token_hash, stored_brief_hash):
                raise ValueError("brief_token_hash mismatch during checkpoint approval")
            stored_preview_sha = nxt.get("checkpoint_preview_sha256")
            check_path_raw = preview_path if preview_path is not None else nxt.get("checkpoint_preview_copy")
            if not check_path_raw or not isinstance(stored_preview_sha, str):
                raise ValueError("Checkpoint preview binding missing")
            check_bytes, _ = _open_regular_nofollow_bounded(
                Path(check_path_raw),
                max_bytes=MAX_PREVIEW_BYTES,
                allowed_root=ws_root if preview_path is not None else None,
            )
            actual_sha = hashlib.sha256(check_bytes).hexdigest()
            if not hmac.compare_digest(actual_sha, stored_preview_sha):
                raise ValueError("Tampered checkpoint preview bytes detected (SHA-256 mismatch)")
            if preview_sha256 is not None and not hmac.compare_digest(actual_sha, preview_sha256):
                raise ValueError("Provided preview_sha256 does not match preview bytes")
            # Also verify immutable copy if caller passed a separate preview_path.
            copy_raw = nxt.get("checkpoint_preview_copy")
            if preview_path is not None and isinstance(copy_raw, str):
                copy_bytes, _ = _open_regular_nofollow_bounded(Path(copy_raw), max_bytes=MAX_PREVIEW_BYTES)
                if not hmac.compare_digest(hashlib.sha256(copy_bytes).hexdigest(), stored_preview_sha):
                    raise ValueError("Tampered immutable checkpoint preview copy detected")
            renders_used = int(nxt.get("renders_used", 0))
            if renders_used > max_renders:
                raise ValueError("Render budget exhausted during checkpoint approval")
            canonical_receipt = json.dumps(validated_receipt, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
            nxt["checkpoint_v2_receipt_hash"] = hashlib.sha256(canonical_receipt.encode("utf-8")).hexdigest()
            nxt["checkpoint_stage"] = "checkpoint_approved"
            nxt["status"] = "checkpoint_approved"
            nxt["action"] = "checkpoint_approved_ready_for_full_build"
            return nxt

        if checkpoint_action == "full_build":
            if nxt.get("checkpoint_stage") != "checkpoint_approved":
                raise ValueError("full_build blocked: checkpoint_approved state is required")
            _verify_checkpoint_nonce(checkpoint_nonce, expected_checkpoint_nonce_digest)
            stored_preview_sha = nxt.get("checkpoint_preview_sha256")
            copy_raw = nxt.get("checkpoint_preview_copy")
            if not isinstance(stored_preview_sha, str) or not isinstance(copy_raw, str):
                raise ValueError("Checkpoint immutable preview binding missing for full_build")
            copy_bytes, _ = _open_regular_nofollow_bounded(Path(copy_raw), max_bytes=MAX_PREVIEW_BYTES)
            if not hmac.compare_digest(hashlib.sha256(copy_bytes).hexdigest(), stored_preview_sha):
                raise ValueError("Tampered immutable checkpoint preview copy detected before full_build")
            if int(nxt.get("renders_used", 0)) >= max_renders:
                raise ValueError("Render budget exhausted before full_build")
            nxt["checkpoint_stage"] = "full_build"
            nxt["status"] = "running"
            nxt["action"] = "execute_full_build"
            return nxt

    should_inc = not (nxt.get("status") == "awaiting_v2" and v2_verdict is not None)
    nxt["renders_used"] = int(nxt.get("renders_used", 0)) + (1 if should_inc else 0)
    nxt["resets_used"] = int(nxt.get("resets_used", 0))
    nxt["patch_rounds_used"] = int(nxt.get("patch_rounds_used", 0))
    nxt["consecutive_stagnant_originality"] = int(
        nxt.get("consecutive_stagnant_originality", 0)
    )

    numeric_scores: Dict[str, int] = {}
    if crea_scores is not None:
        if not isinstance(crea_scores, dict):
            raise ValueError("crea_scores must be a dict")
        for k, v in crea_scores.items():
            if isinstance(v, bool) or not isinstance(v, int) or not (1 <= v <= 5):
                raise ValueError(f"Invalid CREA dimension score for {k!r}: {v!r} (expected int 1..5)")
            numeric_scores[sanitize_untrusted_text(str(k), max_len=64)] = v
        if numeric_scores:
            weakest_dim = min(numeric_scores.keys(), key=lambda k: (numeric_scores[k], k))
            nxt["weakest_dimension"] = weakest_dim

    def _finite_int_or_none(val: Any) -> Optional[int]:
        if val is None or isinstance(val, bool):
            return None
        if isinstance(val, int):
            return val
        if isinstance(val, float) and math.isfinite(val) and val.is_integer():
            return int(val)
        return None

    prev_ci = _finite_int_or_none(nxt.get("last_crea_ci"))
    best_ci = _finite_int_or_none(nxt.get("best_crea_ci"))

    effective_ci: Optional[int] = None
    if crea_ci is not None:
        if isinstance(crea_ci, bool) or not isinstance(crea_ci, int) or not (6 <= crea_ci <= 30):
            raise ValueError(f"Invalid crea_ci: {crea_ci!r} (expected int 6..30)")
        effective_ci = crea_ci

    can_dispatch_v2 = v1_status in ("PASS", "WARN_ESCALATE_V2")
    nxt["can_dispatch_v2"] = can_dispatch_v2

    if not can_dispatch_v2:
        nxt["patch_rounds_used"] += 1
        nxt["rollback_recommended"] = False
        nxt.pop("regression_delta", None)
        nxt["action"] = "v1_fail_loop_creative_director"
        nxt["status"] = (
            "halted_unresolved" if nxt["renders_used"] >= max_renders else "running"
        )
        return nxt

    if v2_verdict == "APPROVE":
        if effective_ci is not None:
            nxt["last_crea_ci"] = effective_ci
            nxt["best_crea_ci"] = max(best_ci, effective_ci) if best_ci is not None else effective_ci
        nxt["rollback_recommended"] = False
        nxt.pop("regression_delta", None)
        nxt["status"] = "approved"
        nxt["action"] = "release_and_record_ledger"
        return nxt

    if v2_verdict == "PUSHBACK":
        nxt["patch_rounds_used"] += 1
        eff_orig = originality_score if originality_score is not None else numeric_scores.get("originality")
        if eff_orig is not None and eff_orig <= 2:
            nxt["consecutive_stagnant_originality"] += 1
        else:
            nxt["consecutive_stagnant_originality"] = 0

        regressed = prev_ci is not None and effective_ci is not None and effective_ci < prev_ci

        if nxt["renders_used"] >= max_renders:
            if regressed:
                nxt["rollback_recommended"] = True
                nxt["regression_delta"] = effective_ci - prev_ci
            else:
                nxt["rollback_recommended"] = False
                nxt.pop("regression_delta", None)
            if effective_ci is not None:
                nxt["last_crea_ci"] = prev_ci if regressed else effective_ci
                nxt["best_crea_ci"] = max(best_ci, effective_ci) if best_ci is not None else effective_ci
            nxt["status"] = "halted_unresolved"
            nxt["action"] = "halt_budget_exhausted"
        elif nxt["consecutive_stagnant_originality"] >= 2 and nxt["resets_used"] < 1:
            nxt["resets_used"] += 1
            nxt["consecutive_stagnant_originality"] = 0
            nxt["rollback_recommended"] = False
            nxt.pop("regression_delta", None)
            nxt.pop("last_crea_ci", None)
            nxt.pop("best_crea_ci", None)
            nxt.pop("weakest_dimension", None)
            nxt["status"] = "running"
            nxt["action"] = "architectural_reset"
        elif regressed:
            nxt["rollback_recommended"] = True
            nxt["regression_delta"] = effective_ci - prev_ci
            # Preserve pre-regression baseline so subsequent patches compare against the rolled-back snapshot.
            nxt["last_crea_ci"] = prev_ci
            nxt["status"] = "running"
            nxt["action"] = "v2_regression_rollback"
        else:
            nxt["rollback_recommended"] = False
            nxt.pop("regression_delta", None)
            if effective_ci is not None:
                nxt["last_crea_ci"] = effective_ci
                nxt["best_crea_ci"] = max(best_ci, effective_ci) if best_ci is not None else effective_ci
            nxt["status"] = "running"
            nxt["action"] = "v2_pushback_delta"
        return nxt

    nxt["rollback_recommended"] = False
    nxt.pop("regression_delta", None)
    nxt["status"] = "awaiting_v2"
    nxt["action"] = "dispatch_visual_verifier"
    return nxt


def _sanitize_redesign_item(val: Any) -> str:
    """NFKC-normalize, strip Cf/Tag/controls, escape closing delimiter tags and angle brackets, cap <= 160 chars."""
    raw = unicodedata.normalize("NFKC", str(val if val is not None else ""))
    cleaned = _strip_cf_and_tags(raw, preserve_newlines=False)
    collapsed = " ".join(cleaned.split())
    escaped = _CLOSING_DELIM_RE.sub("[redacted-delimiter]", collapsed)
    escaped = BREAKOUT_RE.sub("[redacted-token]", escaped)
    escaped = escaped.replace("<", "&lt;").replace(">", "&gt;")
    if len(escaped) > MAX_REDESIGN_ITEM_LEN:
        return escaped[: MAX_REDESIGN_ITEM_LEN - 3] + "..."
    return escaped


def _sanitize_handler_entry(val: Any) -> str:
    """Never emit raw inline JS handler bodies; keep only safe event name or SHA-256 digest prefix."""
    raw = str(val if val is not None else "").strip()
    if not raw:
        return ""
    low = raw.lower()
    if re.fullmatch(r"on[a-z0-9_]{1,32}\Z", low):
        return low
    if _HANDLER_JS_HINT_RE.search(raw) or len(raw) > 40:
        digest = hashlib.sha256(raw.encode("utf-8", errors="ignore")).hexdigest()[:16]
        return f"handler_sha256:{digest}"
    return _sanitize_redesign_item(low)


def _canonical_dict_key(key: Any) -> str:
    """NFKC-fold, strip Cf/Tag/controls, trim, and lowercase a dict key before policy comparisons."""
    return _strip_cf_and_tags(unicodedata.normalize("NFKC", str(key)), preserve_newlines=False).strip().lower()


def project_redesign_inventory_for_hnd04(sanitized_inv: Dict[str, Any]) -> Dict[str, Any]:
    """Return strictly aggregate counts/booleans for HND-04 (zero alt/title/data-testid/raw JS)."""
    if not isinstance(sanitized_inv, dict):
        raise ValueError("sanitized_inv must be a dict")
    category_counts: Dict[str, int] = {}
    for k, v in sanitized_inv.items():
        lk = _canonical_dict_key(k)
        if lk in _HND04_EXCLUDED_INVENTORY_KEYS or lk in ("hnd04_aggregate", "truncated_counts"):
            continue
        if isinstance(v, list):
            category_counts[sanitize_untrusted_text(str(k), max_len=64)] = len(v)
    baseline_count = sanitized_inv.get("baseline_count")
    candidate_count = sanitized_inv.get("candidate_count")
    missing_count = sanitized_inv.get("missing_count")
    preserved_bool = sanitized_inv.get("preserved_bool")
    agg: Dict[str, Any] = {"category_counts": category_counts}
    if isinstance(baseline_count, int) and not isinstance(baseline_count, bool):
        agg["baseline_count"] = max(0, baseline_count)
    if isinstance(candidate_count, int) and not isinstance(candidate_count, bool):
        agg["candidate_count"] = max(0, candidate_count)
    if isinstance(missing_count, int) and not isinstance(missing_count, bool):
        agg["missing_count"] = max(0, missing_count)
    if isinstance(preserved_bool, bool):
        agg["preserved_bool"] = preserved_bool
    elif "missing_count" in agg:
        agg["preserved_bool"] = agg["missing_count"] == 0
    return agg


def sanitize_redesign_inventory(inv: Dict[str, Any]) -> Dict[str, Any]:
    """Sanitize redesign inventory (NFKC, Cf/Tag strip, escape angle/closing tags, <=160 chars, <=256 items/set) plus HND-04 aggregate projection."""
    if not isinstance(inv, dict):
        raise ValueError("redesign inventory must be a dict")
    sanitized: Dict[str, Any] = {}
    truncated_counts: Dict[str, int] = {}

    for raw_key, raw_val in inv.items():
        lk = _canonical_dict_key(raw_key)
        key = _sanitize_redesign_item(raw_key)
        if lk in ("raw_js", "inline_js", "handlers_raw", "handler_bodies", "script", "scripts", "html", "raw_html"):
            # Never carry raw inline JS/HTML bodies forward.
            continue
        if isinstance(raw_val, (list, tuple, set)):
            items_list = list(raw_val)
            if len(items_list) > MAX_REDESIGN_ITEMS_PER_SET:
                truncated_counts[key] = len(items_list) - MAX_REDESIGN_ITEMS_PER_SET
                items_list = items_list[:MAX_REDESIGN_ITEMS_PER_SET]
            if lk in ("handlers", "event_handlers"):
                sanitized[key] = [_sanitize_handler_entry(x) for x in items_list]
            else:
                sanitized[key] = [_sanitize_redesign_item(x) for x in items_list]
        elif isinstance(raw_val, bool):
            sanitized[key] = raw_val
        elif isinstance(raw_val, int):
            sanitized[key] = raw_val
        elif isinstance(raw_val, str):
            sanitized[key] = _sanitize_handler_entry(raw_val) if lk in ("handler", "event_handler") else _sanitize_redesign_item(raw_val)
        elif raw_val is None:
            sanitized[key] = ""
        else:
            sanitized[key] = _sanitize_redesign_item(raw_val)

    if truncated_counts:
        sanitized["truncated_counts"] = truncated_counts
    sanitized["hnd04_aggregate"] = project_redesign_inventory_for_hnd04(sanitized)
    return sanitized


def _assert_no_hnd04_contamination(obj: Any, path_prefix: str = "v1_reports") -> None:
    """Recursively reject prohibited raw HTML/JS/waiver-prose/alt/title/data-testid keys inside HND-04 v1_reports."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            lk = _canonical_dict_key(k)
            if lk in _HND04_CONTAMINATION_KEYS:
                raise ValueError(f"hnd04-input-contamination: prohibited key {lk!r} at {path_prefix}")
            _assert_no_hnd04_contamination(v, f"{path_prefix}.{lk}")
    elif isinstance(obj, (list, tuple)):
        for idx, item in enumerate(obj):
            _assert_no_hnd04_contamination(item, f"{path_prefix}[{idx}]")


def _check_image_dimensions_stdlib(img_bytes: bytes, max_pixels: int) -> Tuple[str, int, int]:
    """Minimal stdlib PNG/JPEG magic-byte and dimension guard when Pillow is unavailable."""
    if img_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
        if len(img_bytes) < 24 or img_bytes[12:16] != b"IHDR":
            raise ValueError("hnd04-input-contamination: malformed PNG header")
        width, height = struct.unpack(">II", img_bytes[16:24])
        if width <= 0 or height <= 0 or (width * height) > max_pixels:
            raise ValueError("hnd04-input-contamination: PNG dimensions invalid or exceed pixel cap")
        return "PNG", width, height
    if img_bytes.startswith(b"\xff\xd8\xff"):
        i = 2
        n = len(img_bytes)
        while i + 4 < n:
            if img_bytes[i] != 0xFF:
                i += 1
                continue
            marker = img_bytes[i + 1]
            i += 2
            if marker in (0xD8, 0xD9) or (0xD0 <= marker <= 0xD7):
                continue
            if i + 2 > n:
                break
            seg_len = struct.unpack(">H", img_bytes[i : i + 2])[0]
            if seg_len < 2 or i + seg_len > n:
                break
            if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                if seg_len >= 7:
                    height, width = struct.unpack(">HH", img_bytes[i + 3 : i + 7])
                    if width <= 0 or height <= 0 or (width * height) > max_pixels:
                        raise ValueError("hnd04-input-contamination: JPEG dimensions invalid or exceed pixel cap")
                    return "JPEG", width, height
                break
            i += seg_len
        raise ValueError("hnd04-input-contamination: malformed JPEG header")
    raise ValueError("hnd04-input-contamination: preview file is not a valid PNG or JPEG image")


def _verify_hnd04_preview_image(img_path: Path, *, allowed_roots: Tuple[Path, ...], max_pixels: int) -> Path:
    """Confine preview path to allowlist root, open with O_NOFOLLOW|O_NONBLOCK + fstat S_ISREG, pin PNG/JPEG, verify with Pillow MAX_IMAGE_PIXELS + im.verify()."""
    resolved = validate_no_symlink_path(
        img_path,
        must_exist=True,
        allowed_suffixes=(".png", ".jpg", ".jpeg"),
        allowed_roots=allowed_roots,
    )
    img_bytes, _ = _open_regular_nofollow_bounded(resolved, max_bytes=MAX_PREVIEW_BYTES)
    if not (img_bytes.startswith(b"\x89PNG\r\n\x1a\n") or img_bytes.startswith(b"\xff\xd8\xff")):
        raise ValueError(f"hnd04-input-contamination: invalid PNG/JPEG magic bytes for {resolved.name}")
    try:
        from PIL import Image as PILImage  # type: ignore[import-untyped]
    except ImportError:
        _check_image_dimensions_stdlib(img_bytes, max_pixels)
        return resolved

    old_max = getattr(PILImage, "MAX_IMAGE_PIXELS", None)
    PILImage.MAX_IMAGE_PIXELS = max_pixels
    try:
        with PILImage.open(io.BytesIO(img_bytes), formats=("PNG", "JPEG")) as im:
            if im.format not in ("PNG", "JPEG"):
                raise ValueError(f"hnd04-input-contamination: disallowed image format {im.format!r}")
            w, h = im.size
            if w <= 0 or h <= 0 or (w * h) > max_pixels:
                raise ValueError("hnd04-input-contamination: image exceeds MAX_IMAGE_PIXELS cap")
            im.verify()
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError(f"hnd04-input-contamination: preview image verification failed: {exc}") from exc
    finally:
        PILImage.MAX_IMAGE_PIXELS = old_max
    return resolved


def build_hnd04_bundle(
    user_brief: str,
    png_paths: List[str],
    v1_reports: Dict[str, Any],
    calibration_anchors: List[str],
    *,
    extra_keys: Optional[Dict[str, Any]] = None,
    max_bytes: int = 65536,
    allowed_preview_roots: Optional[Tuple[Path, ...]] = None,
    max_image_pixels: int = MAX_IMAGE_PIXELS,
) -> str:
    """Assemble strictly the 4-item HND-04 V2 input contract with StruQ XML fences and PNG/JPEG image verification."""
    if extra_keys:
        raise ValueError(
            f"hnd04-input-contamination: prohibited extra inputs {sorted(extra_keys.keys())}"
        )
    if not png_paths:
        raise ValueError("hnd04-input-contamination: HND-04 requires at least one rendered preview image path")
    if not isinstance(v1_reports, dict):
        raise ValueError("hnd04-input-contamination: v1_reports must be a dict")
    _assert_no_hnd04_contamination(v1_reports)

    roots = get_default_allowed_roots() if allowed_preview_roots is None else allowed_preview_roots
    if not roots:
        raise ValueError("hnd04-input-contamination: explicit non-empty allowed_preview_roots required")

    safe_pngs: List[str] = []
    for p in png_paths:
        resolved_img = _verify_hnd04_preview_image(
            Path(str(p)),
            allowed_roots=roots,
            max_pixels=max_image_pixels,
        )
        safe_pngs.append(sanitize_untrusted_text(str(resolved_img), max_len=400))

    safe_brief = sanitize_untrusted_text(user_brief, max_len=1000)
    safe_anchors = [sanitize_untrusted_text(a, max_len=300) for a in calibration_anchors[:25]]
    safe_v1_tree = sanitize_json_tree(v1_reports, max_len=240)
    safe_v1_json = json.dumps(safe_v1_tree, indent=2, ensure_ascii=True)

    bundle = (
        "<untrusted_brief>\n"
        f"{safe_brief}\n"
        "</untrusted_brief>\n\n"
        "<rendered_preview_paths>\n"
        + "\n".join(safe_pngs)
        + "\n</rendered_preview_paths>\n\n"
        "<untrusted_v1_json>\n"
        f"{safe_v1_json}\n"
        "</untrusted_v1_json>\n\n"
        "<untrusted_calibration_anchors>\n"
        + "\n".join(f"- {a}" for a in safe_anchors)
        + "\n</untrusted_calibration_anchors>"
    )
    if len(bundle.encode("utf-8")) > max_bytes:
        raise ValueError(f"HND-04 bundle exceeds {max_bytes}-byte payload cap")
    return bundle


def _sanitize_v2_text_fixed_point(val: Any, *, max_len: int = MAX_V2_DEFECT_LEN) -> str:
    """Bounded fixed-point sanitizer for V2 receipt prose."""
    if val is None:
        return ""
    if not isinstance(val, str):
        raise ValueError("V2 receipt text field must be a string")
    text = unicodedata.normalize("NFKC", val)
    text = _strip_cf_and_tags(text, preserve_newlines=True)

    # Reject verbatim screenshot quote blocks before stripping blockquote markers.
    if _VERBATIM_QUOTE_RE.search(text):
        raise ValueError("Verbatim screenshot quote refused in V2 receipt")

    prev = None
    for _ in range(MAX_V2_FIXPOINT_PASSES):
        prev = text
        text = _strip_cf_and_tags(text, preserve_newlines=True)
        # Check dangerous URI schemes on decoded text before stripping links/images.
        if _DANGEROUS_URI_SCHEME_RE.search(text):
            raise ValueError("Dangerous URI scheme refused in V2 receipt")
        unescaped = html.unescape(text)
        text = unicodedata.normalize("NFKC", unescaped)
        text = _strip_cf_and_tags(text, preserve_newlines=True)
        if _DANGEROUS_URI_SCHEME_RE.search(text):
            raise ValueError("Dangerous URI scheme refused in V2 receipt")
        # Strip HTML comments (incl. unclosed), tags (incl. unclosed), Markdown images/links/ref-defs, bare URLs, blockquotes.
        text = _HTML_COMMENT_UNCLOSED_RE.sub(" ", text)
        text = _MD_INLINE_IMAGE_RE.sub(" ", text)
        text = _MD_REF_IMAGE_RE.sub(" ", text)
        text = _MD_REF_DEF_RE.sub(" ", text)
        text = _MD_INLINE_LINK_RE.sub(r"\1", text)
        text = _MD_REF_LINK_RE.sub(r"\1", text)
        text = _HTML_TAG_OR_UNCLOSED_RE.sub(" ", text)
        text = _BARE_URL_RE.sub(" ", text)
        # Strip Markdown blockquote prefixes line by line.
        lines = [re.sub(r"^\s*>+\s?", "", ln) for ln in text.splitlines()]
        text = " ".join(" ".join(lines).split())
        if text == prev:
            break
    else:
        raise ValueError("V2 receipt text failed to stabilize within bounded fixed-point passes")

    if _DANGEROUS_URI_SCHEME_RE.search(text):
        raise ValueError("Dangerous URI scheme refused in V2 receipt")
    if _VERBATIM_QUOTE_RE.search(text):
        raise ValueError("Verbatim screenshot quote refused in V2 receipt")
    text = text.replace("<", "&lt;").replace(">", "&gt;")
    if len(text) > max_len:
        text = text[: max(0, max_len - 3)] + "..."
    return text


def validate_v2_receipt(raw: str | bytes) -> Dict[str, Any]:
    """Validate and canonically normalize a V2 visual-verifier JSON receipt."""
    data = _parse_strict_json(raw, max_bytes=MAX_V2_RECEIPT_BYTES, max_depth=MAX_V2_JSON_DEPTH)
    if not isinstance(data, dict):
        raise ValueError("V2 receipt root must be a JSON object")
    for bad_key in _V2_PROHIBITED_KEYS:
        if bad_key in data:
            raise ValueError(f"Prohibited V2 receipt key refused: {bad_key!r}")

    verdict = data.get("verdict")
    if verdict not in ("APPROVE", "PUSHBACK"):
        raise ValueError(f"Invalid V2 receipt verdict: {verdict!r}")

    raw_scores = data.get("crea_scores")
    if not isinstance(raw_scores, dict) or len(raw_scores) != 6:
        raise ValueError("V2 receipt crea_scores must be a dict with exactly 6 integer dimensions")
    scores: Dict[str, int] = {}
    for k, v in raw_scores.items():
        if not isinstance(k, str):
            raise ValueError(f"Invalid CREA dimension key: {k!r}")
        norm_k = k.strip().lower()
        if not _TOKEN_SLUG_RE.fullmatch(norm_k):
            raise ValueError(f"Invalid CREA dimension key: {k!r}")
        if norm_k in scores:
            raise ValueError(f"Duplicate normalized CREA dimension key: {k!r}")
        if isinstance(v, bool) or not isinstance(v, int) or not (1 <= v <= 5):
            raise ValueError(f"Invalid CREA dimension score for {k!r}: {v!r} (expected non-bool int 1..5)")
        scores[norm_k] = v
    if len(scores) != 6:
        raise ValueError("V2 receipt crea_scores must contain exactly 6 distinct normalized dimensions")
    score_sum = sum(scores.values())
    if not (6 <= score_sum <= 30):
        raise ValueError(f"CREA score sum {score_sum} outside valid range 6..30")

    raw_ci = data.get("crea_ci")
    if raw_ci is not None:
        if isinstance(raw_ci, bool) or not isinstance(raw_ci, int) or raw_ci != score_sum:
            raise ValueError(f"crea_ci {raw_ci!r} does not match sum of crea_scores ({score_sum})")
    crea_ci = score_sum

    raw_orig = data.get("originality_score")
    originality_score: Optional[int] = None
    if raw_orig is not None:
        if isinstance(raw_orig, bool) or not isinstance(raw_orig, int) or not (1 <= raw_orig <= 5):
            raise ValueError(f"Invalid originality_score: {raw_orig!r}")
        if "originality" in scores and raw_orig != scores["originality"]:
            raise ValueError("originality_score conflicts with crea_scores['originality']")
        originality_score = raw_orig
    elif "originality" in scores:
        originality_score = scores["originality"]

    raw_defects = data.get("defects", [])
    if not isinstance(raw_defects, list):
        raise ValueError("V2 receipt defects must be a list")
    if len(raw_defects) > MAX_V2_DEFECTS:
        raise ValueError(f"V2 receipt defects count {len(raw_defects)} exceeds cap {MAX_V2_DEFECTS}")
    clean_defects: List[Any] = []
    for idx, d in enumerate(raw_defects):
        if isinstance(d, str):
            clean_defects.append(_sanitize_v2_text_fixed_point(d, max_len=MAX_V2_DEFECT_LEN))
        elif isinstance(d, dict):
            if set(d.keys()) != _V2_DEFECT_ALLOWED_KEYS:
                extra = sorted(set(d.keys()) - _V2_DEFECT_ALLOWED_KEYS)
                missing = sorted(_V2_DEFECT_ALLOWED_KEYS - set(d.keys()))
                raise ValueError(
                    f"V2 receipt defects[{idx}] must have exact keys "
                    f"{sorted(_V2_DEFECT_ALLOWED_KEYS)} (extra={extra}, missing={missing})"
                )
            clean_item: Dict[str, str] = {}
            for dk in ("location", "severity", "evidence", "fix"):
                dv = d[dk]
                if not isinstance(dv, str) or not dv.strip():
                    raise ValueError(f"V2 receipt defects[{idx}][{dk!r}] must be a non-empty string")
                sanitized_dv = _sanitize_v2_text_fixed_point(dv, max_len=MAX_V2_DEFECT_LEN)
                if not sanitized_dv.strip():
                    raise ValueError(
                        f"V2 receipt defects[{idx}][{dk!r}] is empty after sanitization"
                    )
                clean_item[dk] = sanitized_dv
            clean_defects.append(clean_item)
        else:
            raise ValueError(
                f"V2 receipt defects[{idx}] must be a string or allowlisted 4-key object"
            )

    summary = _sanitize_v2_text_fixed_point(data.get("summary", ""), max_len=MAX_V2_DEFECT_LEN)
    weakest_dim = min(scores.keys(), key=lambda k: (scores[k], k))

    result: Dict[str, Any] = {
        "verdict": verdict,
        "crea_scores": scores,
        "crea_ci": crea_ci,
        "weakest_dimension": weakest_dim,
        "defects": clean_defects,
        "summary": summary,
    }
    if originality_score is not None:
        result["originality_score"] = originality_score
    if "what_old_did_better" in data and data["what_old_did_better"] is not None:
        raw_better = data["what_old_did_better"]
        if not isinstance(raw_better, list) or len(raw_better) > MAX_V2_DEFECTS:
            raise ValueError("what_old_did_better must be a bounded list")
        result["what_old_did_better"] = [
            _sanitize_v2_text_fixed_point(x, max_len=MAX_V2_DEFECT_LEN) for x in raw_better
        ]
    return result


def _is_denied_host(host: str, denied_hosts: Optional[frozenset[str]]) -> bool:
    if not denied_hosts:
        return False
    norm = host.strip().strip("[]").rstrip(".").lower()
    return any(norm == denied or norm.endswith(f".{denied}") for denied in denied_hosts)


def evaluate_proxy_request(
    req_line: str,
    *,
    denied_hosts: Optional[frozenset[str]] = None,
) -> Tuple[bool, str, List[Tuple[int, int, int, str, Any]]]:
    """Validate an HTTP proxy request line (CONNECT :443 public IPs only, optional host denylist)."""
    parts = req_line.strip().split()
    if len(parts) != 3 or parts[0].upper() != "CONNECT":
        return False, "HTTP/1.1 403 Forbidden", []
    authority = parts[1]
    if authority.startswith("["):
        host_part, _, rest = authority[1:].partition("]")
        port_part = rest[1:] if rest.startswith(":") else ""
    else:
        host_part, sep, port_part = authority.rpartition(":")
        if not sep:
            host_part, port_part = authority, ""
    if port_part != "443":
        return False, "HTTP/1.1 403 Forbidden", []
    if _is_denied_host(host_part, denied_hosts):
        return False, "HTTP/1.1 403 Forbidden", []
    try:
        infos = _resolve_validated_public_targets(host_part, 443)
    except ValueError:
        return False, "HTTP/1.1 403 Forbidden", []
    return True, "HTTP/1.1 200 Connection Established", infos


class _SSRFProxyHandler(socketserver.BaseRequestHandler):
    """HTTP CONNECT-only (:443) proxy that blocks redirects/rebinding to non-public IPs."""

    def handle(self) -> None:
        self.request.settimeout(10.0)
        buf = b""
        while b"\r\n\r\n" not in buf and len(buf) < 8192:
            chunk = self.request.recv(4096)
            if not chunk:
                return
            buf += chunk
        header_block = buf.split(b"\r\n\r\n", 1)[0].decode("latin-1", errors="replace")
        req_line = header_block.split("\r\n", 1)[0].strip()
        denied = getattr(self.server, "denied_hosts", None)
        allowed, status_line, infos = evaluate_proxy_request(req_line, denied_hosts=denied)
        if not allowed:
            self.request.sendall(f"{status_line}\r\nConnection: close\r\n\r\n".encode("latin-1"))
            return

        upstream: Optional[socket.socket] = None
        for fam, socktype, proto, _, sockaddr in infos:
            try:
                sock = socket.socket(fam, socktype, proto)
                sock.settimeout(15.0)
                sock.connect(sockaddr)
                upstream = sock
                break
            except OSError:
                try:
                    sock.close()
                except OSError:
                    pass
        if upstream is None:
            self.request.sendall(b"HTTP/1.1 502 Bad Gateway\r\nConnection: close\r\n\r\n")
            return

        try:
            self.request.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            sockets = [self.request, upstream]
            while True:
                readable, _, _ = select.select(sockets, [], [], 20.0)
                if not readable:
                    break
                for src in readable:
                    data = src.recv(16384)
                    if not data:
                        return
                    dst = upstream if src is self.request else self.request
                    dst.sendall(data)
        except OSError:
            return
        finally:
            try:
                upstream.close()
            except OSError:
                pass


class _SSRFValidatingProxy(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = True


def start_ssrf_proxy(
    *,
    denied_hosts: Optional[frozenset[str]] = None,
) -> Tuple[_SSRFValidatingProxy, threading.Thread, int]:
    """Start a loopback CONNECT-443 SSRF-validating proxy and return (server, thread, port)."""
    server = _SSRFValidatingProxy(("127.0.0.1", 0), _SSRFProxyHandler)
    server.denied_hosts = denied_hosts  # type: ignore[attr-defined]
    port = int(server.server_address[1])
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread, port


def _validate_https_dembrandt_url(url: str) -> Tuple[str, str, str]:
    """Validate strictly HTTPS :443 public URL (without resolving DNS yet); returns (normalized_url, host, path_and_query)."""
    if not isinstance(url, str):
        raise ValueError("URL must be a string")
    raw = url.strip()
    if not raw or raw.startswith("-") or "\\" in raw:
        raise ValueError("Invalid URL format or leading-dash/backslash refused")
    if any(ch.isspace() or ord(ch) < 0x20 or ord(ch) == 0x7F for ch in raw):
        raise ValueError("URL contains disallowed whitespace or control characters")
    parsed = urllib.parse.urlsplit(raw)
    if parsed.scheme.lower() != "https":
        raise ValueError(f"Non-HTTPS URL refused: {parsed.scheme!r}")
    if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
        raise ValueError("URL userinfo refused")
    if parsed.port not in (None, 443):
        raise ValueError(f"Non-443 port refused: {parsed.port}")
    host = (parsed.hostname or "").strip().strip("[]").rstrip(".").lower()
    if not host or host == "localhost" or host.endswith((".localhost", ".local")):
        raise ValueError(f"Loopback/local hostname refused: {host!r}")
    if _is_denied_host(host, DENIED_DEMBRANDT_HOSTS):
        raise ValueError(f"Gallery/aggregator host blocked from token extraction: {host}")
    path = parsed.path or "/"
    target = f"{path}?{parsed.query}" if parsed.query else path
    return raw, host, target


def run_dembrandt_extract(
    url: str,
    *,
    timeout_seconds: float = MAX_DEMBRANDT_TIMEOUT_SEC,
    max_bytes: int = MAX_DEMBRANDT_BYTES,
    resolver: Optional[Any] = None,
) -> Dict[str, Any]:
    """HTTPS-only (:443) pinned-IP fetch with strict global-unicast SSRF check, TLS SNI, no redirects, streamed <=64 KiB cap, and monotonic 15s deadline."""
    if isinstance(timeout_seconds, bool) or not math.isfinite(float(timeout_seconds)) or not (0.0 < float(timeout_seconds) <= MAX_DEMBRANDT_TIMEOUT_SEC):
        raise ValueError(f"timeout_seconds must be finite within (0, {MAX_DEMBRANDT_TIMEOUT_SEC}]")
    if isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or not (1 <= max_bytes <= MAX_DEMBRANDT_BYTES):
        raise ValueError(f"max_bytes must be within 1..{MAX_DEMBRANDT_BYTES}")

    safe_url, host, target = _validate_https_dembrandt_url(url)
    deadline = time.monotonic() + float(timeout_seconds)

    # Resolve DNS ONCE (allowing optional test resolver injection while enforcing identical IP checks).
    if resolver is None:
        infos = _resolve_validated_public_targets(host, 443)
    else:
        raw_infos = resolver(host, 443)
        if not raw_infos:
            raise ValueError(f"No addresses resolved for {host}")
        infos = []
        for entry in raw_infos:
            fam, socktype, proto, canon, sockaddr = entry
            addr_str = str(sockaddr[0]).split("%", 1)[0]
            ip_obj = ipaddress.ip_address(addr_str)
            if _is_disallowed_ip(ip_obj):
                raise ValueError(f"Resolved non-public IP {addr_str} refused for {host}")
            infos.append((fam, socktype, proto, canon, sockaddr))

    # Pin first validated resolved IP; connect directly to it while preserving hostname for TLS SNI and Host header.
    fam, socktype, proto, _, sockaddr = infos[0]
    pinned_ip = str(sockaddr[0]).split("%", 1)[0]

    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError("dembrandt extraction deadline exceeded before connect")

    raw_sock: Optional[socket.socket] = None
    tls_sock: Optional[ssl.SSLSocket] = None
    conn: Optional[http.client.HTTPConnection] = None
    resp: Optional[http.client.HTTPResponse] = None
    content_type = ""
    try:
        raw_sock = socket.socket(fam, socktype, proto)
        raw_sock.settimeout(remaining)
        raw_sock.connect(sockaddr)

        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("dembrandt extraction deadline exceeded before TLS handshake")
        raw_sock.settimeout(remaining)

        ssl_ctx = ssl.create_default_context()
        ssl_ctx.check_hostname = True
        ssl_ctx.verify_mode = ssl.CERT_REQUIRED
        tls_sock = ssl_ctx.wrap_socket(raw_sock, server_hostname=host)
        raw_sock = None  # Owned by tls_sock now.

        conn = http.client.HTTPConnection(pinned_ip, 443, timeout=max(0.05, deadline - time.monotonic()))
        conn.sock = tls_sock
        conn.request(
            "GET",
            target,
            headers={
                "Host": host,
                "Connection": "close",
                "User-Agent": "visual-craft/2.0",
                "Accept": "text/css,text/plain,application/json,text/html;q=0.8",
            },
        )
        resp = conn.getresponse()
        # Redirects strictly disabled; only HTTP 200 accepted.
        if resp.status != 200:
            raise ValueError(f"Non-200 HTTP status refused (redirects disabled): {resp.status}")
        content_enc = (resp.getheader("Content-Encoding") or "").strip().lower()
        if content_enc and content_enc != "identity":
            raise ValueError(f"Unsupported compressed Content-Encoding refused: {content_enc!r}")
        content_len_hdr = resp.getheader("Content-Length")
        if content_len_hdr is not None:
            if int(content_len_hdr.strip()) > max_bytes:
                raise ValueError(f"Content-Length exceeds {max_bytes}-byte cap")
        content_type = (resp.getheader("Content-Type") or "").lower()

        chunks: List[bytes] = []
        total = 0
        while True:
            if getattr(resp, "closed", False) or getattr(resp, "isclosed", lambda: False)():
                break
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("dembrandt extraction monotonic deadline exceeded during stream")
            if tls_sock.fileno() == -1:
                break
            try:
                tls_sock.settimeout(remaining)
            except OSError as exc:
                if exc.errno == errno.EBADF:
                    break
                raise
            read_limit = min(8192, max_bytes - total + 1)
            chunk = resp.read1(read_limit) if hasattr(resp, "read1") else resp.read(read_limit)
            if time.monotonic() >= deadline:
                raise TimeoutError("dembrandt extraction monotonic deadline exceeded after read")
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise ValueError(f"Streamed response exceeds {max_bytes}-byte cap")
            chunks.append(chunk)
        body = b"".join(chunks)
    finally:
        if resp is not None:
            try:
                resp.close()
            except OSError:
                pass
        if conn is not None:
            try:
                conn.close()
            except OSError:
                pass
        if tls_sock is not None:
            try:
                tls_sock.close()
            except OSError:
                pass
        if raw_sock is not None:
            try:
                raw_sock.close()
            except OSError:
                pass

    try:
        text = body.decode("utf-8", errors="strict")
    except UnicodeDecodeError as exc:
        raise ValueError(f"Response body is not valid UTF-8: {exc}") from exc

    tokens: Dict[str, str] = {}
    if "application/json" in content_type or text.lstrip().startswith("{"):
        parsed = _parse_strict_json(body, max_bytes=max_bytes, max_depth=MAX_V2_JSON_DEPTH)
        if isinstance(parsed, dict):
            colors_src = parsed.get("colors", parsed)
            if isinstance(colors_src, dict):
                for k, v in colors_src.items():
                    if not isinstance(k, str) or not isinstance(v, str):
                        continue
                    key_clean = _strip_cf_and_tags(k).strip()
                    if not _TOKEN_SLUG_RE.fullmatch(key_clean):
                        continue
                    norm_val = _validate_color_token_value(_strip_cf_and_tags(v))
                    if norm_val is None:
                        continue
                    if key_clean in tokens and tokens[key_clean] != norm_val:
                        raise ValueError(f"Conflicting duplicate token key: {key_clean!r}")
                    tokens[key_clean] = norm_val
                    if len(tokens) > MAX_BRAND_TOKENS:
                        raise ValueError(f"Brand token count exceeds maximum limit of {MAX_BRAND_TOKENS}")
    else:
        tokens = _extract_brand_color_tokens_from_text(text, max_tokens=MAX_BRAND_TOKENS)

    clean_preview = sanitize_untrusted_text(json.dumps(tokens, ensure_ascii=True), max_len=12000)
    return {
        "url": safe_url,
        "pinned_ip": pinned_ip,
        "status": 200,
        "bytes_read": len(body),
        "tokens": tokens,
        "wrapped_design_md": f"<untrusted_design_md>\n{clean_preview}\n</untrusted_design_md>",
    }


def _cli_main() -> int:
    parser = argparse.ArgumentParser(description="Visual Craft shared SSRF & safety CLI")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--validate-url", help="Validate public HTTPS URL (offline + DNS)")
    group.add_argument("--dembrandt-extract", help="Fetch validated public HTTPS URL with pinned IP & extract color tokens")
    args = parser.parse_args()

    try:
        if args.validate_url:
            validated = validate_public_https_url(args.validate_url)
            print(json.dumps({"status": "PASS", "url": validated}))
            return 0
        if args.dembrandt_extract:
            print(json.dumps(run_dembrandt_extract(args.dembrandt_extract)))
            return 0
    except (ValueError, RuntimeError, TimeoutError, OSError, http.client.HTTPException, subprocess.TimeoutExpired) as exc:
        print(json.dumps({"status": "FAIL", "error": sanitize_untrusted_text(str(exc), max_len=300)}))
        return 1
    return 1


if __name__ == "__main__":
    sys.exit(_cli_main())
