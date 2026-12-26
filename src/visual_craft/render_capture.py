#!/usr/bin/env python3
"""Render preview PNGs and run hardened real-browser web perception probes.

Supports .pptx (soffice + pdftoppm), .mp4/.webm/.gif (ffmpeg + ffprobe),
static .html/.htm (Playwright Chromium, JS always disabled, strict file:// guards),
and exact-origin loopback --url (Playwright Chromium, ephemeral context, route/WS/
redirect/meta-refresh/srcdoc/cap hardening, optional --allow-local-js).

Uses argv-only subprocess calls (shell=False). Never fabricates screenshots
when headless Chromium is unavailable or sandbox-blocked.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from visual_craft.vc_common import (
    _validate_no_symlink_components_lstat,
    create_ephemeral_scratch_dir,
    get_default_allowed_roots,
    sanitize_json_tree,
    sanitize_untrusted_text,
    validate_loopback_target_url,
    validate_no_symlink_path,
    validate_pptx_archive,
)

MEDIA_SUFFIXES = (".mp4", ".webm", ".gif")
HTML_SUFFIXES = (".html", ".htm")


def _find_binary(name: str) -> Optional[str]:
    """Locate binary via PATH, falling back to /opt/homebrew/bin on macOS."""
    found = shutil.which(name)
    if found:
        return found
    if sys.platform == "darwin":
        hb = Path("/opt/homebrew/bin") / name
        if hb.is_file():
            return str(hb)
    return None


def _clean_subprocess_env(home_dir: Optional[str] = None) -> Dict[str, str]:
    path_parts = [os.environ.get("PATH", ""), "/usr/local/bin", "/usr/bin", "/bin"]
    if sys.platform == "darwin":
        path_parts.insert(1, "/opt/homebrew/bin")
    env: Dict[str, str] = {"PATH": os.pathsep.join(p for p in path_parts if p)}
    if home_dir is not None:
        env["HOME"] = home_dir
    return env

CHROMIUM_HARDENED_ARGS: Tuple[str, ...] = (
    "--disable-quic",
    "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
    "--dns-prefetch-disable",
    "--disable-background-networking",
    "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1",
)
CONTEXT_TIMEOUT_MS = 15000
SUBPROCESS_TIMEOUT_SEC = 45
INTERNAL_WATCHDOG_SEC = 40.0
MAX_RESPONSE_BYTES = 2 * 1024 * 1024  # 2 MiB decoded response cap
MAX_DOM_TEXT_BYTES = 512 * 1024       # 512 KiB DOM text cap
MAX_CONSOLE_BYTES = 16 * 1024         # 16 KiB console cap (excluded from HND-04)
MAX_REDIRECT_HOPS = 3

ALLOWED_STATIC_ASSET_EXTS: Tuple[str, ...] = (
    ".css",
    ".png",
    ".jpg",
    ".jpeg",
    ".webp",
    ".gif",
    ".svg",
    ".woff2",
    ".woff",
    ".ttf",
    ".otf",
    ".ico",
)
COMPONENT_STATES: Tuple[str, ...] = (
    "default",
    "hover",
    "focus-visible",
    "active",
    "disabled",
    "loading",
    "error",
    "success",
)

_LO_REGISTRY_XCU = """<?xml version="1.0" encoding="UTF-8"?>
<oor:items xmlns:oor="http://openoffice.org/2001/registry" xmlns:xs="http://www.w3.org/2001/XMLSchema" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
  <item oor:path="/org.openoffice.Office.Common/Security/Scripting">
    <prop oor:name="MacroSecurityLevel" oor:op="fuse"><value>3</value></prop>
    <prop oor:name="DisableMacrosExecution" oor:op="fuse"><value>true</value></prop>
  </item>
</oor:items>
"""


def render_pptx_to_pngs(pptx_path: Path, out_dir: Path) -> Dict[str, Any]:
    try:
        pptx_resolved = validate_no_symlink_path(
            pptx_path, must_exist=True, allowed_suffixes=(".pptx",)
        )
        out_resolved = validate_no_symlink_path(out_dir, must_exist=False)
        validate_pptx_archive(pptx_resolved)
    except (ValueError, FileNotFoundError) as exc:
        return {"status": "FAIL", "error": sanitize_untrusted_text(str(exc), max_len=240), "pngs": []}

    out_resolved.mkdir(parents=True, exist_ok=True)
    soffice_bin = _find_binary("soffice")
    pdftoppm_bin = _find_binary("pdftoppm")
    if not soffice_bin or not pdftoppm_bin:
        return {
            "status": "FAIL",
            "error": "Required soffice or pdftoppm binary not found on PATH",
            "pngs": [],
        }

    with tempfile.TemporaryDirectory(prefix="vc_pptx_", dir=tempfile.gettempdir()) as tmp:
        lo_profile_dir = Path(tmp) / "lo"
        lo_user_dir = lo_profile_dir / "user"
        lo_user_dir.mkdir(parents=True, exist_ok=True)
        (lo_user_dir / "registrymodifications.xcu").write_text(_LO_REGISTRY_XCU, encoding="utf-8")
        lo_profile = lo_profile_dir.as_uri()
        clean_env = _clean_subprocess_env(home_dir=tmp)
        try:
            res_pdf = subprocess.run(
                [
                    soffice_bin,
                    "--headless",
                    "--norestore",
                    "--nolockcheck",
                    f"-env:UserInstallation={lo_profile}",
                    "--convert-to",
                    "pdf",
                    "--outdir",
                    tmp,
                    str(pptx_resolved),
                ],
                shell=False,
                stdin=subprocess.DEVNULL,
                env=clean_env,
                capture_output=True,
                text=True,
                timeout=60,
            )
        except subprocess.TimeoutExpired:
            return {"status": "FAIL", "error": "soffice conversion timed out (>60s)", "pngs": []}
        if res_pdf.returncode != 0:
            err = sanitize_untrusted_text(res_pdf.stderr.strip(), max_len=240)
            return {
                "status": "FAIL",
                "error": f"soffice conversion failed ({res_pdf.returncode}): {err}",
                "pngs": [],
            }
        pdfs = sorted(Path(tmp).glob("*.pdf"))
        if not pdfs:
            return {"status": "FAIL", "error": "soffice produced no PDF output", "pngs": []}

        prefix = str(out_resolved / "slide")
        try:
            res_png = subprocess.run(
                [pdftoppm_bin, "-png", "-r", "150", str(pdfs[0]), prefix],
                shell=False,
                stdin=subprocess.DEVNULL,
                env=clean_env,
                capture_output=True,
                text=True,
                timeout=60,
            )
        except subprocess.TimeoutExpired:
            return {"status": "FAIL", "error": "pdftoppm timed out (>60s)", "pngs": []}
        if res_png.returncode != 0:
            err = sanitize_untrusted_text(res_png.stderr.strip(), max_len=240)
            return {
                "status": "FAIL",
                "error": f"pdftoppm failed ({res_png.returncode}): {err}",
                "pngs": [],
            }

    pngs = sorted(str(p) for p in out_resolved.glob("slide-*.png"))
    if not pngs:
        return {"status": "FAIL", "error": "pdftoppm produced zero PNG slides", "pngs": []}
    return {"status": "PASS", "runtime_capture": "soffice_pdftoppm", "pngs": pngs}


def _resolve_chromium_python() -> Tuple[Optional[Path], Optional[str]]:
    env_py = os.environ.get("VISUAL_CRAFT_CHROMIUM_PY", "").strip()
    if env_py:
        try:
            exec_roots = (
                Path("/opt/homebrew").resolve(),
                Path("/usr").resolve(),
                Path("/bin").resolve(),
                *get_default_allowed_roots(),
            )
            resolved = validate_no_symlink_path(
                Path(env_py), must_exist=True, allowed_roots=exec_roots
            )
            return resolved, None
        except (ValueError, FileNotFoundError) as exc:
            return None, f"Configured VISUAL_CRAFT_CHROMIUM_PY invalid: {exc}"
    if importlib.util.find_spec("playwright") is not None:
        return Path(sys.executable), None
    return None, None


# Self-contained Playwright capture script executed inside VISUAL_CRAFT_CHROMIUM_PY.
# Depends ONLY on Python stdlib + playwright (no Pillow/PyYAML required in Chromium venv).
_CHROMIUM_PROBE_CODE = r"""
import html as _html
import json
import os
import re
import signal
import stat
import sys
import threading
import unicodedata
import urllib.parse
from pathlib import Path
from playwright.sync_api import sync_playwright

cfg = json.loads(sys.argv[1])
MODE = cfg["mode"]                    # "file" or "url"
ALLOW_LOCAL_JS = bool(cfg["allow_local_js"]) and (MODE == "url")
SCOPE = cfg.get("scope", "page")      # "page" or "component"
OUT_DIR = Path(cfg["out_dir"])
DESKTOP_OUT = cfg["desktop_out"]
MOBILE_OUT = cfg["mobile_out"]
FOLD_OUT = cfg["fold_out"]
FOCUS_BEFORE_OUT = cfg["focus_before_out"]
FOCUS_DIR = Path(cfg["focus_dir"])
STATE_DIR = Path(cfg["state_dir"])

CHROMIUM_ARGS = list(cfg["chromium_args"])
TIMEOUT_MS = int(cfg["timeout_ms"])
WATCHDOG_SEC = float(cfg["watchdog_sec"])
MAX_RESPONSE_BYTES = int(cfg["max_response_bytes"])
MAX_DOM_TEXT_BYTES = int(cfg["max_dom_text_bytes"])
MAX_CONSOLE_BYTES = int(cfg["max_console_bytes"])
MAX_REDIRECT_HOPS = int(cfg["max_redirect_hops"])
ALLOWED_STATIC_EXTS = set(cfg["allowed_static_exts"])
COMPONENT_STATES = list(cfg["component_states"])

_MIME_MAP = {
    ".html": "text/html; charset=utf-8",
    ".htm": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".svg": "image/svg+xml",
    ".woff2": "font/woff2",
    ".woff": "font/woff",
    ".ttf": "font/ttf",
    ".otf": "font/otf",
    ".ico": "image/x-icon",
}

_DANGEROUS_SCHEMES_PREFIX = (
    "data:", "blob:", "ws:", "wss:", "javascript:", "vbscript:", "about:srcdoc", "ftp:",
)
_PERCENT_TRAVERSAL_RE = re.compile(
    r"(?:%2e%2e|%2e\.|\.%2e|%2f|%5c|%00|%252e|%252f|%255c|%2500)",
    re.IGNORECASE,
)
_DANGEROUS_URI_IN_ATTR_RE = re.compile(
    r"^\s*(?:about\s*:\s*srcdoc|data\s*:|blob\s*:|javascript\s*:|vbscript\s*:|ws\s*:|wss\s*:)",
    re.IGNORECASE,
)
_CTRL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]+")
_RAW_TEXT_TAGS = frozenset({"script", "style", "textarea", "title", "xmp"})
_RAW_TEXT_CLOSE_RE = {
    t: re.compile(rf"</{t}(?=[\s/>]|$)", re.IGNORECASE) for t in _RAW_TEXT_TAGS
}
_DANGEROUS_QUERY_SCHEME_RE = re.compile(
    r"(?<![a-z0-9])(?:javascript|data|vbscript|file|mailto)\s*:",
    re.IGNORECASE,
)
_PORT_DIGITS_RE = re.compile(r"^[1-9][0-9]{0,4}\Z")
_CSP_FRAME_SRC_RE = re.compile(r"(^|;)\s*frame-src\b[^;]*", re.IGNORECASE)
_CSP_OBJECT_SRC_RE = re.compile(r"(^|;)\s*object-src\b[^;]*", re.IGNORECASE)


# Hard process-group watchdog timer so hung driver/browser IPC cannot leave orphans.
def _watchdog_kill():
    try:
        sys.stderr.write("visual-craft-watchdog-timeout\n")
        sys.stderr.flush()
    except Exception:
        pass
    try:
        os.killpg(os.getpgrp(), signal.SIGKILL)
    except Exception:
        os._exit(137)


_watchdog = threading.Timer(WATCHDOG_SEC, _watchdog_kill)
_watchdog.daemon = True
_watchdog.start()


def _san(val, max_len=120):
    if val is None:
        return ""
    raw = unicodedata.normalize("NFKC", str(val))
    out = []
    for ch in raw:
        c = ord(ch)
        if unicodedata.category(ch) == "Cf":
            continue
        if ch in ("\r", "\n", "\t", "\u0085", "\u2028", "\u2029"):
            out.append(" ")
            continue
        if c < 0x20 or c == 0x7F or (0x80 <= c <= 0x9F):
            continue
        out.append(ch)
    s = " ".join("".join(out).split()).replace("<", "&lt;").replace(">", "&gt;")
    if len(s) > max_len:
        return s[: max(0, max_len - 3)] + "..."
    return s


def _norm_darwin(abs_p: Path) -> Path:
    if sys.platform == "darwin":
        parts = abs_p.parts
        if len(parts) >= 2 and parts[0] == "/" and parts[1] in ("var", "tmp", "etc"):
            alias = Path("/") / parts[1]
            priv = Path("/private") / parts[1]
            if alias.is_symlink() and alias.resolve() == priv:
                return priv.joinpath(*parts[2:])
    return abs_p


def _no_symlink_lstat_components(raw_p: Path) -> bool:
    abs_p = _norm_darwin(Path(os.path.abspath(str(raw_p))))
    parts = abs_p.parts
    if not parts:
        return False
    probe = Path(parts[0])
    for part in parts[1:]:
        probe = probe / part
        try:
            st = os.lstat(probe)
        except FileNotFoundError:
            return False
        except OSError:
            return False
        if stat.S_ISLNK(st.st_mode):
            return False
    return True


def _read_regular_nofollow(path: Path, max_bytes: int) -> bytes:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    fd = os.open(str(path), flags)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise ValueError("non-regular-file")
        if st.st_size > max_bytes:
            raise ValueError("response-too-large")
        chunks = []
        total = 0
        limit = max_bytes + 1
        while total < limit:
            chunk = os.read(fd, min(65536, limit - total))
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
            if total > max_bytes:
                raise ValueError("response-too-large")
        return b"".join(chunks)
    finally:
        os.close(fd)


def _is_dangerous_attr_uri(raw_val: str) -> bool:
    unesc = _html.unescape(raw_val or "")
    cleaned = _CTRL_CHARS_RE.sub("", unesc).lstrip()
    return bool(_DANGEROUS_URI_IN_ATTR_RE.match(cleaned))


def _parse_tag_attrs(attr_str: str):
    '''Linear-time HTML attribute parser supporting quoted, single-quoted, unquoted, and slash-separated attrs.'''
    attrs = []
    n = len(attr_str)
    i = 0
    while i < n:
        while i < n and (attr_str[i].isspace() or attr_str[i] == "/"):
            i += 1
        if i >= n:
            break
        name_start = i
        while i < n and not attr_str[i].isspace() and attr_str[i] not in ("=", "/", ">"):
            i += 1
        name = attr_str[name_start:i]
        if not name:
            i += 1
            continue
        while i < n and attr_str[i].isspace():
            i += 1
        val = None
        if i < n and attr_str[i] == "=":
            i += 1
            while i < n and attr_str[i].isspace():
                i += 1
            if i < n and attr_str[i] in ('"', "'"):
                q = attr_str[i]
                i += 1
                v_start = i
                end_q = attr_str.find(q, i)
                if end_q == -1:
                    val = attr_str[v_start:]
                    i = n
                else:
                    val = attr_str[v_start:end_q]
                    i = end_q + 1
            else:
                v_start = i
                while i < n and not attr_str[i].isspace() and attr_str[i] != ">":
                    i += 1
                val = attr_str[v_start:i]
        attrs.append((name, val))
    return attrs


def _format_start_tag(tag_name: str, attrs, self_closing: bool) -> str:
    parts = [f"<{tag_name}"]
    for k, v in attrs:
        if v is None:
            parts.append(f" {k}")
        else:
            escaped = v.replace('"', "&quot;")
            parts.append(f' {k}="{escaped}"')
    parts.append("/>" if self_closing else ">")
    return "".join(parts)


def _sanitize_html_navigation_vectors(html_bytes: bytes):
    '''Linear-time HTML sanitizer neutralizing <meta http-equiv=refresh>, <base>, and srcdoc.'''
    text = html_bytes.decode("utf-8", errors="replace")
    n = len(text)
    i = 0
    out = []
    meta_refresh_stripped = 0
    srcdoc_stripped = 0
    base_stripped = 0
    frame_src_stripped = 0
    head_injected = False
    doctype_out_idx = None
    svg_depth = 0
    math_depth = 0
    csp_meta = '<meta http-equiv="Content-Security-Policy" content="frame-src \'none\'; object-src \'none\'">'

    while i < n:
        lt = text.find("<", i)
        if lt == -1:
            out.append(text[i:])
            break
        out.append(text[i:lt])
        if text.startswith("<!--", lt):
            if text.startswith("<!-->", lt):
                out.append(text[lt:lt + 5])
                i = lt + 5
                continue
            if text.startswith("<!--->", lt):
                out.append(text[lt:lt + 6])
                i = lt + 6
                continue
            end_normal = text.find("-->", lt + 4)
            end_bang = text.find("--!>", lt + 4)
            candidates = []
            if end_normal != -1:
                candidates.append((end_normal, 3))
            if end_bang != -1:
                candidates.append((end_bang, 4))
            if not candidates:
                out.append(text[lt:])
                break
            end_c, term_len = min(candidates, key=lambda pair: pair[0])
            out.append(text[lt:end_c + term_len])
            i = end_c + term_len
            continue
        if text.startswith("<!", lt) or text.startswith("<?", lt):
            gt = text.find(">", lt + 2)
            if gt == -1:
                out.append(text[lt:])
                break
            decl = text[lt:gt + 1]
            out.append(decl)
            if doctype_out_idx is None and decl[:9].lower() == "<!doctype":
                doctype_out_idx = len(out)
            i = gt + 1
            continue
        # Parse closing tag or start tag respecting quotes inside attributes.
        if lt + 1 < n and text[lt + 1] == "/":
            gt = text.find(">", lt + 2)
            if gt == -1:
                out.append(text[lt:])
                break
            cj = lt + 2
            while cj < gt and (text[cj].isalnum() or text[cj] in ("-", "_", ":")):
                cj += 1
            close_tag = text[lt + 2:cj].lower()
            if close_tag == "svg":
                svg_depth = max(0, svg_depth - 1)
            elif close_tag == "math":
                math_depth = max(0, math_depth - 1)
            out.append(text[lt:gt + 1])
            i = gt + 1
            continue
        j = lt + 1
        while j < n and (text[j].isalnum() or text[j] in ("-", "_", ":")):
            j += 1
        tag_name = text[lt + 1:j]
        if not tag_name:
            out.append("<")
            i = lt + 1
            continue
        # Scan to matching '>' using HTML5 attribute states so quotes inside unquoted values stay literal
        # and self_closing is true iff a tag-level '/' immediately precedes '>'.
        k = j
        state = "before_attr"
        quote = None
        self_closing = False
        while k < n:
            ch = text[k]
            if state == "before_attr":
                if ch == ">":
                    break
                if ch == "/":
                    self_closing = True
                else:
                    self_closing = False
                    if not ch.isspace():
                        state = "attr_name"
            elif state == "attr_name":
                if ch == ">":
                    break
                if ch == "/":
                    self_closing = True
                    state = "before_attr"
                elif ch.isspace():
                    self_closing = False
                    state = "after_attr_name"
                elif ch == "=":
                    self_closing = False
                    state = "before_attr_val"
                else:
                    self_closing = False
            elif state == "after_attr_name":
                if ch == ">":
                    break
                if ch == "/":
                    self_closing = True
                    state = "before_attr"
                elif ch.isspace():
                    self_closing = False
                elif ch == "=":
                    self_closing = False
                    state = "before_attr_val"
                else:
                    self_closing = False
                    state = "attr_name"
            elif state == "before_attr_val":
                if ch == ">":
                    break
                self_closing = False
                if ch.isspace():
                    pass
                elif ch in ('"', "'"):
                    quote = ch
                    state = "quoted"
                else:
                    state = "unquoted"
            elif state == "quoted":
                self_closing = False
                if ch == quote:
                    quote = None
                    state = "before_attr"
            else:  # unquoted: '"' and "'" (and '/') are literal characters
                if ch == ">":
                    break
                self_closing = False
                if ch.isspace():
                    state = "before_attr"
            k += 1
        if k >= n:
            # Unclosed tag: drop dangerous meta/iframe/base fragments cleanly.
            raw_unclosed = text[lt:]
            low_t = tag_name.lower()
            if low_t in ("meta", "base") and "refresh" in raw_unclosed.lower():
                meta_refresh_stripped += 1
                break
            out.append(raw_unclosed)
            break

        inner = text[j:k]
        inner_clean = inner[:-1] if self_closing else inner
        low_tag = tag_name.lower()
        attrs = _parse_tag_attrs(inner_clean)

        if low_tag == "meta":
            is_refresh = False
            for ak, av in attrs:
                ak_norm = _html.unescape(ak).strip().lower()
                av_norm = " ".join(_html.unescape(av or "").split()).lower()
                if ak_norm == "http-equiv" and av_norm.startswith("refresh"):
                    is_refresh = True
                    break
            if is_refresh:
                meta_refresh_stripped += 1
                i = k + 1
                continue
            out.append(text[lt:k + 1])
            i = k + 1
            continue

        if low_tag == "base":
            base_stripped += 1
            i = k + 1
            continue

        modified = False
        new_attrs = []
        has_sandbox = False
        for ak, av in attrs:
            ak_norm = _html.unescape(ak).strip().lower()
            if ak_norm == "srcdoc":
                srcdoc_stripped += 1
                modified = True
                continue
            if low_tag in ("iframe", "frame") and ak_norm == "src":
                if _is_dangerous_attr_uri(av or ""):
                    frame_src_stripped += 1
                    modified = True
                    continue
            if ak_norm == "sandbox":
                has_sandbox = True
            new_attrs.append((ak, av))

        if modified and low_tag in ("iframe", "frame") and not has_sandbox:
            new_attrs.append(("sandbox", ""))

        if modified:
            out.append(_format_start_tag(tag_name, new_attrs, self_closing))
        else:
            out.append(text[lt:k + 1])

        if low_tag == "head" and not head_injected:
            out.append(csp_meta)
            head_injected = True

        in_foreign = (svg_depth + math_depth) > 0
        if low_tag == "svg" and (not in_foreign or not self_closing):
            svg_depth += 1
        elif low_tag == "math" and (not in_foreign or not self_closing):
            math_depth += 1

        # Skip raw-text/RCDATA element bodies verbatim so '<' + quote inside JS/CSS cannot swallow later tags.
        # In foreign content (<svg>/<math>), tags (e.g., <style>) are parsed normally and must not be skipped.
        if low_tag in _RAW_TEXT_TAGS and (svg_depth + math_depth) == 0:
            close_m = _RAW_TEXT_CLOSE_RE[low_tag].search(text, k + 1)
            if close_m is None:
                out.append(text[k + 1:])
                break
            close_gt = text.find(">", close_m.end())
            if close_gt == -1:
                out.append(text[k + 1:])
                break
            out.append(text[k + 1:close_gt + 1])
            i = close_gt + 1
            continue
        i = k + 1

    if not head_injected:
        if doctype_out_idx is not None:
            out.insert(doctype_out_idx, csp_meta)
        else:
            out.insert(0, csp_meta)
    sanitized = "".join(out)
    stats = {
        "meta_refresh_stripped": meta_refresh_stripped,
        "srcdoc_stripped": srcdoc_stripped,
        "base_stripped": base_stripped,
        "frame_src_stripped": frame_src_stripped,
    }
    return sanitized.encode("utf-8"), stats


def _merge_csp_frame_none(existing_csp: str) -> str:
    csp = (existing_csp or "").strip()
    if not csp:
        return "frame-src 'none'; object-src 'none'"
    if _CSP_FRAME_SRC_RE.search(csp):
        csp = _CSP_FRAME_SRC_RE.sub(r"\1 frame-src 'none'", csp)
    else:
        csp = csp.rstrip(";") + "; frame-src 'none'"
    if _CSP_OBJECT_SRC_RE.search(csp):
        csp = _CSP_OBJECT_SRC_RE.sub(r"\1 object-src 'none'", csp)
    else:
        csp = csp.rstrip(";") + "; object-src 'none'"
    return csp.lstrip("; ")


events = {
    "blocked_requests": 0,
    "blocked_samples": [],
    "ws_blocked": 0,
    "redirects_blocked": 0,
    "redirects_followed": 0,
    "oversized_blocked": 0,
    "frames_blocked": 0,
    "popups_closed": 0,
    "meta_refresh_stripped": 0,
    "srcdoc_stripped": 0,
    "base_stripped": 0,
    "frame_src_stripped": 0,
    "console_bytes": 0,
    "console_truncated": False,
    "console_count": 0,
    "console_errors": 0,
}


def _record_block(kind: str, raw_detail: str):
    events["blocked_requests"] += 1
    if len(events["blocked_samples"]) < 20:
        events["blocked_samples"].append({"kind": kind, "detail": _san(raw_detail, 120)})


# Validate target pre-launch inside subprocess as well.
if MODE == "file":
    TARGET_RAW_PATH = Path(cfg["target_raw_path"])
    if not _no_symlink_lstat_components(TARGET_RAW_PATH):
        print(json.dumps({"fatal_error": "static-target-symlink-refused", "security_events": events}))
        sys.exit(2)
    TARGET_FILE = Path(os.path.realpath(str(TARGET_RAW_PATH)))
    TARGET_DIR = TARGET_FILE.parent
    if not TARGET_FILE.is_file():
        print(json.dumps({"fatal_error": "static-target-not-file", "security_events": events}))
        sys.exit(2)
    START_URL = TARGET_FILE.as_uri()
    PINNED_PORT = None
else:
    START_URL = cfg["target_url"]
    p_start = urllib.parse.urlsplit(START_URL)
    PINNED_PORT = p_start.port
    TARGET_RAW_PATH = None
    TARGET_FILE = None
    TARGET_DIR = None


def _is_exact_pinned_origin(raw_url: str) -> bool:
    if not isinstance(raw_url, str) or not raw_url or "\\" in raw_url:
        return False
    if any(ch.isspace() or ord(ch) < 0x20 or ord(ch) == 0x7F for ch in raw_url):
        return False
    parsed = urllib.parse.urlsplit(raw_url)
    if parsed.scheme.lower() != "http":
        return False
    if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
        return False
    if "[" in parsed.netloc or "]" in parsed.netloc:
        return False
    host_p, sep, port_p = parsed.netloc.partition(":")
    if not sep or ":" in port_p:
        return False
    if host_p != "127.0.0.1":
        return False
    if not _PORT_DIGITS_RE.fullmatch(port_p):
        return False
    if int(port_p) != PINNED_PORT:
        return False
    return True


def _is_allowed_url_path_query(raw_url: str) -> bool:
    parsed = urllib.parse.urlsplit(raw_url)
    path = parsed.path or "/"
    if not path.startswith("/"):
        return False
    if _PERCENT_TRAVERSAL_RE.search(path):
        return False
    once = urllib.parse.unquote(path)
    twice = urllib.parse.unquote(once)
    for dp in (once, twice):
        if "\x00" in dp or "\\" in dp or ".." in dp.split("/"):
            return False
    if parsed.query:
        q = urllib.parse.unquote(parsed.query)
        if "\x00" in q or "@" in parsed.query or _DANGEROUS_QUERY_SCHEME_RE.search(q):
            return False
        if any(c in q for c in ("<", ">", '"', "'", "`", "\\")):
            return False
    return True


def _validate_and_read_static_file(raw_url: str):
    low_u = raw_url.strip().lower()
    if low_u.startswith(_DANGEROUS_SCHEMES_PREFIX):
        return None, None, "disallowed-scheme"
    parsed = urllib.parse.urlsplit(raw_url)
    if parsed.scheme.lower() != "file":
        return None, None, "non-file-scheme"
    if parsed.netloc not in ("",):
        return None, None, "file-netloc-refused"
    if "\x00" in raw_url or "\\" in raw_url:
        return None, None, "control-or-backslash"
    if _PERCENT_TRAVERSAL_RE.search(parsed.path):
        return None, None, "percent-encoded-traversal"

    path_once = urllib.parse.unquote(parsed.path)
    path_twice = urllib.parse.unquote(path_once)
    for dp in (path_once, path_twice):
        if "\x00" in dp or "\\" in dp:
            return None, None, "encoded-control-or-backslash"
        segs = dp.split("/")
        if ".." in segs or "." in segs:
            return None, None, "dot-segment-traversal"

    raw_cand = Path(path_once)
    if not _no_symlink_lstat_components(raw_cand):
        return None, None, "symlink-component-refused"

    try:
        real_cand = Path(os.path.realpath(str(raw_cand)))
    except OSError:
        return None, None, "realpath-error"

    is_target = (real_cand == TARGET_FILE)
    if is_target:
        if not _no_symlink_lstat_components(TARGET_RAW_PATH):
            return None, None, "target-symlink-refused"
    else:
        try:
            if os.path.commonpath([str(TARGET_DIR), str(real_cand)]) != str(TARGET_DIR):
                return None, None, "outside-target-dir"
        except ValueError:
            return None, None, "outside-target-dir"
        if real_cand == TARGET_DIR:
            return None, None, "directory-refused"
        rel_parts = real_cand.relative_to(TARGET_DIR).parts
        # Reject dotfiles / hidden segments inside target_dir.
        for seg in rel_parts:
            if not seg or seg.startswith("."):
                return None, None, "hidden-segment-refused"
        # Component-wise os.lstat on every subpath inside target_dir.
        probe = TARGET_DIR
        for seg in rel_parts:
            probe = probe / seg
            try:
                st = os.lstat(probe)
            except OSError:
                return None, None, "asset-stat-failed"
            if stat.S_ISLNK(st.st_mode):
                return None, None, "asset-symlink-refused"
        if real_cand.suffix.lower() not in ALLOWED_STATIC_EXTS:
            return None, None, "disallowed-static-ext"

    try:
        body = _read_regular_nofollow(real_cand, MAX_RESPONSE_BYTES)
    except ValueError as exc:
        if str(exc) == "response-too-large":
            events["oversized_blocked"] += 1
        return None, None, str(exc)
    except OSError:
        return None, None, "file-open-failed"

    return (real_cand, is_target, body), _MIME_MAP.get(real_cand.suffix.lower(), "application/octet-stream"), None


def _handle_route(route):
    req = route.request
    method = (req.method or "").upper()
    url = req.url or ""
    low_url = url.strip().lower()

    if method not in ("GET", "HEAD"):
        _record_block("method", f"{method} {url}")
        route.abort()
        return

    if low_url.startswith(_DANGEROUS_SCHEMES_PREFIX):
        _record_block("scheme", url)
        route.abort()
        return

    if MODE == "file":
        res_tuple, mime, err = _validate_and_read_static_file(url)
        if err is not None:
            _record_block(err, url)
            route.abort()
            return
        real_cand, is_target, body = res_tuple
        headers = {"Content-Security-Policy": "frame-src 'none'; object-src 'none'"}
        if is_target:
            body, sstats = _sanitize_html_navigation_vectors(body)
            for k, v in sstats.items():
                events[k] += v
            headers["Content-Type"] = "text/html; charset=utf-8"
        elif real_cand.suffix.lower() == ".svg":
            headers["Content-Type"] = "image/svg+xml"
        else:
            headers["Content-Type"] = mime
        route.fulfill(status=200, headers=headers, body=b"" if method == "HEAD" else body)
        return

    # MODE == "url": exact-origin pinned loopback only with redirect & Refresh guards.
    if not _is_exact_pinned_origin(url) or not _is_allowed_url_path_query(url):
        _record_block("off-origin-or-invalid", url)
        route.abort()
        return

    current_url = url
    hops = 0
    fetch_headers = {
        hk: hv for hk, hv in (req.headers or {}).items()
        if hk.lower() != "accept-encoding"
    }
    fetch_headers["Accept-Encoding"] = "identity"
    while True:
        resp = None
        try:
            if hops == 0:
                resp = route.fetch(headers=fetch_headers, max_redirects=0, timeout=TIMEOUT_MS)
            else:
                resp = route.fetch(url=current_url, headers=fetch_headers, max_redirects=0, timeout=TIMEOUT_MS)
            raw_headers = resp.headers or {}
            # Check declared Content-Length pre-body read.
            for hk, hv in raw_headers.items():
                if hk.lower() == "content-length":
                    try:
                        if int(str(hv).strip()) > MAX_RESPONSE_BYTES:
                            events["oversized_blocked"] += 1
                            _record_block("oversized-content-length", current_url)
                            route.abort()
                            return
                    except ValueError:
                        pass
            status = resp.status
            if status == 304:
                clean_304 = {}
                existing_csp_304 = ""
                for hk, hv in raw_headers.items():
                    low_k = hk.lower()
                    if low_k in ("refresh", "content-length", "content-encoding", "transfer-encoding"):
                        continue
                    if low_k == "content-security-policy":
                        existing_csp_304 = str(hv)
                        continue
                    clean_304[hk] = hv
                clean_304["Content-Security-Policy"] = _merge_csp_frame_none(existing_csp_304)
                route.fulfill(status=304, headers=clean_304, body=b"")
                return
            if 300 <= status < 400:
                loc = None
                for hk, hv in raw_headers.items():
                    if hk.lower() == "location":
                        loc = str(hv).strip()
                        break
                if not loc or any(ord(c) < 0x20 or ord(c) == 0x7F for c in loc) or "\\" in loc:
                    events["redirects_blocked"] += 1
                    _record_block("redirect-bad-location", current_url)
                    route.abort()
                    return
                if hops >= MAX_REDIRECT_HOPS:
                    events["redirects_blocked"] += 1
                    _record_block("redirect-hop-limit", current_url)
                    route.abort()
                    return
                next_url = urllib.parse.urljoin(current_url, loc)
                # Strip fragment before re-check/fetch.
                next_parts = urllib.parse.urlsplit(next_url)
                next_url = urllib.parse.urlunsplit((next_parts.scheme, next_parts.netloc, next_parts.path, next_parts.query, ""))
                if not _is_exact_pinned_origin(next_url) or not _is_allowed_url_path_query(next_url):
                    events["redirects_blocked"] += 1
                    _record_block("redirect-off-origin", next_url)
                    route.abort()
                    return
                events["redirects_followed"] += 1
                hops += 1
                current_url = next_url
                continue

            for hk, hv in raw_headers.items():
                if hk.lower() == "content-encoding":
                    enc = ("" if hv is None else str(hv)).strip().lower()
                    if enc not in ("", "identity"):
                        _record_block("compressed-content-encoding", f"{current_url}: {enc}")
                        route.abort()
                        return

            body = b"" if method == "HEAD" else resp.body()
            if len(body) > MAX_RESPONSE_BYTES:
                events["oversized_blocked"] += 1
                _record_block("oversized-body", current_url)
                route.abort()
                return

            clean_headers = {}
            existing_csp = ""
            content_type = ""
            for hk, hv in raw_headers.items():
                low_k = hk.lower()
                if low_k in ("refresh", "content-length", "content-encoding", "transfer-encoding"):
                    continue
                if low_k == "content-security-policy":
                    existing_csp = str(hv)
                    continue
                if low_k == "content-type":
                    content_type = str(hv).lower()
                clean_headers[hk] = hv

            clean_headers["Content-Security-Policy"] = _merge_csp_frame_none(existing_csp)
            if method != "HEAD" and ("html" in content_type or req.resource_type == "document"):
                body, sstats = _sanitize_html_navigation_vectors(body)
                for k, v in sstats.items():
                    events[k] += v

            route.fulfill(status=status, headers=clean_headers, body=body)
            return
        except Exception as exc:
            _record_block("fetch-error", f"{current_url}: {exc}")
            try:
                route.abort()
            except Exception:
                pass
            return
        finally:
            if resp is not None:
                try:
                    resp.dispose()
                except Exception:
                    pass


def _handle_ws(ws):
    events["ws_blocked"] += 1
    _record_block("websocket", ws.url or "ws")
    # Never call connect_to_server(): schedule non-blocking close (code 1008)
    # because Playwright 1.62 sync ws.close() inside the handler deadlocks the loop.
    try:
        loop = getattr(ws, "_loop", None)
        impl = getattr(ws, "_impl_obj", None)
        if loop is not None and impl is not None:
            loop.create_task(impl.close(code=1008, reason="blocked"))
    except Exception:
        pass


def _is_frame_url_allowed(furl: str) -> bool:
    if not furl or furl == "about:blank":
        return True
    low = furl.strip().lower()
    if low.startswith(_DANGEROUS_SCHEMES_PREFIX):
        return False
    if MODE == "file":
        return furl == START_URL
    return _is_exact_pinned_origin(furl)


def _attach_page_guards(page, main_page_ref):
    def _on_popup(p):
        events["popups_closed"] += 1
        try:
            p.close()
        except Exception:
            pass

    def _on_console(msg):
        events["console_count"] += 1
        if msg.type == "error":
            events["console_errors"] += 1
        if events["console_bytes"] >= MAX_CONSOLE_BYTES:
            events["console_truncated"] = True
            return
        try:
            txt_len = len((msg.text or "").encode("utf-8", errors="ignore"))
        except Exception:
            txt_len = 0
        if events["console_bytes"] + txt_len > MAX_CONSOLE_BYTES:
            events["console_bytes"] = MAX_CONSOLE_BYTES
            events["console_truncated"] = True
        else:
            events["console_bytes"] += txt_len

    def _check_frame(frame):
        furl = frame.url or ""
        if frame == page.main_frame:
            if furl and furl != "about:blank" and not _is_frame_url_allowed(furl):
                events["frames_blocked"] += 1
                _record_block("main-frame-violation", furl)
            return
        if not _is_frame_url_allowed(furl):
            events["frames_blocked"] += 1
            _record_block("subframe-violation", furl)
            try:
                page.evaluate(
                    "() => { for (const f of document.querySelectorAll('iframe,frame')) { f.removeAttribute('srcdoc'); f.setAttribute('sandbox',''); f.remove(); } }"
                )
            except Exception:
                pass

    page.on("popup", _on_popup)
    page.on("console", _on_console)
    page.on("frameattached", _check_frame)
    page.on("framenavigated", _check_frame)


def _new_hardened_context(browser, viewport):
    ctx = browser.new_context(
        viewport=viewport,
        service_workers="block",
        accept_downloads=False,
        bypass_csp=False,
        ignore_https_errors=False,
        java_script_enabled=ALLOW_LOCAL_JS,
    )
    ctx.set_default_timeout(TIMEOUT_MS)
    ctx.set_default_navigation_timeout(TIMEOUT_MS)
    ctx.route_web_socket("**/*", _handle_ws)
    ctx.route("**/*", _handle_route)
    primary = {"page": None}

    def _on_extra_page(p):
        if primary["page"] is not None and p != primary["page"]:
            events["popups_closed"] += 1
            try:
                p.close()
            except Exception:
                pass

    ctx.on("page", _on_extra_page)
    page = ctx.new_page()
    primary["page"] = page
    _attach_page_guards(page, primary)
    return ctx, page


def _load_page(page, url: str):
    page.goto(url, wait_until="load", timeout=TIMEOUT_MS)
    try:
        page.evaluate(
            "() => Promise.race([document.fonts ? document.fonts.ready : Promise.resolve(), new Promise(r => setTimeout(r, 2000))])"
        )
    except Exception:
        pass


_INSPECT_DOM_JS = r'''() => {
  const overflowX = document.documentElement.scrollWidth > document.documentElement.clientWidth;
  const vw = window.innerWidth;
  const els = Array.from(document.querySelectorAll('h1,h2,h3,p,button,a,section,article,div,img,svg'));
  const clipped = [];
  for (const el of els) {
    const r = el.getBoundingClientRect();
    if (r.width === 0 || r.height === 0) continue;
    if (r.right > vw + 2) {
      clipped.push({tag: el.tagName.toLowerCase(), id: String(el.id || '').slice(0, 64), right: Math.round(r.right), vw});
    }
  }
  return {overflowX, clipped: clipped.slice(0, 10)};
}'''

_CONTRAST_PROBE_JS = r'''() => {
  const parseRgba = (str) => {
    if (!str) return null;
    const m = str.match(/rgba?\(\s*([\d.]+)[,\s]+([\d.]+)[,\s]+([\d.]+)(?:[,\s/]+([\d.]+))?\s*\)/i);
    if (!m) return null;
    return [parseFloat(m[1]), parseFloat(m[2]), parseFloat(m[3]), m[4] === undefined ? 1 : parseFloat(m[4])];
  };
  const blend = (top, bot) => {
    const a = top[3] + bot[3] * (1 - top[3]);
    if (a <= 0) return [255, 255, 255, 1];
    return [
      (top[0] * top[3] + bot[0] * bot[3] * (1 - top[3])) / a,
      (top[1] * top[3] + bot[1] * bot[3] * (1 - top[3])) / a,
      (top[2] * top[3] + bot[2] * bot[3] * (1 - top[3])) / a,
      a,
    ];
  };
  const relLum = (rgb) => {
    const ch = (v) => {
      const s = v / 255;
      return s <= 0.03928 ? s / 12.92 : Math.pow((s + 0.055) / 1.055, 2.4);
    };
    return 0.2126 * ch(rgb[0]) + 0.7152 * ch(rgb[1]) + 0.0722 * ch(rgb[2]);
  };
  const ratio = (c1, c2) => {
    const l1 = relLum(c1), l2 = relLum(c2);
    return (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05);
  };
  const isHidden = (el) => {
    let cur = el;
    while (cur && cur.nodeType === 1) {
      const cs = getComputedStyle(cur);
      if (cs.display === 'none' || cs.visibility === 'hidden' || parseFloat(cs.opacity || '1') <= 0.01) return true;
      if (cur.hasAttribute('inert') || cur.getAttribute('aria-hidden') === 'true') return true;
      const r = cur.getBoundingClientRect();
      if ((cs.overflow === 'hidden' || cs.overflow === 'clip') && r.width <= 2 && r.height <= 2) return true;
      cur = cur.parentElement;
    }
    return false;
  };
  const getEffBg = (el) => {
    const layers = [];
    let cur = el;
    while (cur && cur.nodeType === 1) {
      const rgba = parseRgba(getComputedStyle(cur).backgroundColor);
      if (rgba && rgba[3] > 0) {
        layers.push(rgba);
        if (rgba[3] >= 0.999) break;
      }
      cur = cur.parentElement;
    }
    let acc = [255, 255, 255, 1];
    for (let i = layers.length - 1; i >= 0; i--) {
      acc = blend(layers[i], acc);
    }
    return acc;
  };
  const mkSel = (el) => {
    const t = el.tagName.toLowerCase();
    const id = el.id ? '#' + String(el.id).slice(0, 40) : '';
    const cls = (typeof el.className === 'string' && el.className.trim()) ? '.' + el.className.trim().split(/\s+/).slice(0, 2).join('.').slice(0, 40) : '';
    return (t + id + cls).slice(0, 80);
  };
  const skipTags = new Set(['SCRIPT','STYLE','NOSCRIPT','TEMPLATE','HEAD','META','TITLE','LINK']);
  const all = Array.from(document.querySelectorAll('body *'));
  const items = [];
  let totalChecked = 0;
  let failingCount = 0;
  let minRatio = null;
  for (const el of all) {
    if (skipTags.has(el.tagName)) continue;
    let directText = '';
    for (const n of el.childNodes) {
      if (n.nodeType === 3) directText += n.nodeValue || '';
    }
    directText = directText.trim();
    if (!directText) continue;
    const r = el.getBoundingClientRect();
    if (r.width === 0 || r.height === 0) continue;
    if (isHidden(el)) continue;
    const cs = getComputedStyle(el);
    const fgRaw = parseRgba(cs.color) || [0, 0, 0, 1];
    const bg = getEffBg(el);
    const fg = fgRaw[3] < 1 ? blend(fgRaw, bg) : fgRaw;
    const cr = Math.round(ratio(fg, bg) * 100) / 100;
    const fontSizePx = Math.round((parseFloat(cs.fontSize) || 16) * 100) / 100;
    const fontWeight = parseInt(cs.fontWeight, 10) || (cs.fontWeight === 'bold' ? 700 : 400);
    const isLarge = fontSizePx >= 24 || (fontSizePx >= 18.66 && fontWeight >= 700);
    const threshold = isLarge ? 3.0 : 4.5;
    const passes = cr >= threshold;
    totalChecked++;
    if (!passes) failingCount++;
    if (minRatio === null || cr < minRatio) minRatio = cr;
    items.push({
      tag: el.tagName.toLowerCase(),
      selector: mkSel(el),
      text_preview: directText.slice(0, 64),
      fg_rgb: [Math.round(fg[0]), Math.round(fg[1]), Math.round(fg[2])],
      bg_rgb: [Math.round(bg[0]), Math.round(bg[1]), Math.round(bg[2])],
      font_size_px: fontSizePx,
      font_weight: fontWeight,
      font_family: String(cs.fontFamily || '').slice(0, 80),
      is_large: isLarge,
      threshold,
      contrast_ratio: cr,
      passes,
    });
    if (totalChecked >= 200) break;
  }
  items.sort((a, b) => (a.passes === b.passes ? a.contrast_ratio - b.contrast_ratio : (a.passes ? 1 : -1)));
  return {total_checked: totalChecked, failing_count: failingCount, min_ratio: minRatio, items: items.slice(0, 60)};
}'''

_OCCLUSION_PROBE_JS = r'''() => {
  const mkSel = (el) => {
    const t = el.tagName.toLowerCase();
    const id = el.id ? '#' + String(el.id).slice(0, 40) : '';
    const cls = (typeof el.className === 'string' && el.className.trim()) ? '.' + el.className.trim().split(/\s+/).slice(0, 2).join('.').slice(0, 40) : '';
    return (t + id + cls).slice(0, 80);
  };
  const vw = window.innerWidth, vh = window.innerHeight;
  const targets = Array.from(document.querySelectorAll('h1,h2,h3,p,button,a[href],input:not([type="hidden"]),select,textarea,[role="button"]')).slice(0, 150);
  const occluded = [];
  const invisible = [];
  const textBoxes = [];
  let checked = 0;

  for (const el of targets) {
    const cs = getComputedStyle(el);
    if (cs.display === 'none') continue;
    const r = el.getBoundingClientRect();
    const isCtrl = ['BUTTON','A','INPUT','SELECT','TEXTAREA'].includes(el.tagName) || el.getAttribute('role') === 'button';
    if (r.width === 0 || r.height === 0) {
      if (isCtrl) invisible.push({tag: el.tagName.toLowerCase(), selector: mkSel(el), reason: 'zero-rect'});
      continue;
    }
    if (isCtrl && (cs.visibility === 'hidden' || parseFloat(cs.opacity || '1') <= 0.05)) {
      invisible.push({tag: el.tagName.toLowerCase(), selector: mkSel(el), reason: cs.visibility === 'hidden' ? 'visibility-hidden' : 'opacity-near-zero'});
      continue;
    }
    checked++;
    if (el.getAttribute('data-overlap') !== 'intended') {
      textBoxes.push({el, sel: mkSel(el), tag: el.tagName.toLowerCase(), l: r.left, t: r.top, r: r.right, b: r.bottom});
    }
    const cx = r.left + r.width / 2;
    const cy = r.top + r.height / 2;
    if (cx >= 1 && cx <= vw - 1 && cy >= 1 && cy <= vh - 1) {
      const hit = document.elementFromPoint(cx, cy);
      if (hit && hit !== el && !el.contains(hit) && !hit.contains(el)) {
        const hcs = getComputedStyle(hit);
        if (parseFloat(hcs.opacity || '1') > 0.05 && hcs.visibility !== 'hidden') {
          occluded.push({
            tag: el.tagName.toLowerCase(),
            selector: mkSel(el),
            occluded_by_tag: hit.tagName.toLowerCase(),
            occluded_by_selector: mkSel(hit),
            cx: Math.round(cx),
            cy: Math.round(cy),
          });
        }
      }
    }
  }
  const overlaps = [];
  for (let i = 0; i < textBoxes.length && overlaps.length < 30; i++) {
    const a = textBoxes[i];
    for (let j = i + 1; j < textBoxes.length && overlaps.length < 30; j++) {
      const b = textBoxes[j];
      if (a.el.contains(b.el) || b.el.contains(a.el)) continue;
      const ix = Math.min(a.r, b.r) - Math.max(a.l, b.l);
      const iy = Math.min(a.b, b.b) - Math.max(a.t, b.t);
      if (ix > 4 && iy > 4) {
        overlaps.push({a: a.sel, b: b.sel, overlap_w: Math.round(ix), overlap_h: Math.round(iy)});
      }
    }
  }
  return {
    checked_count: checked,
    occluded_count: occluded.length,
    invisible_count: invisible.length,
    overlap_count: overlaps.length,
    occluded: occluded.slice(0, 30),
    invisible: invisible.slice(0, 30),
    overlaps,
  };
}'''

_VISIBLE_COPY_JS = r'''(maxBytes) => {
  const skipTags = new Set(['SCRIPT','STYLE','NOSCRIPT','TEMPLATE','HEAD','META','TITLE','LINK']);
  const isHidden = (el) => {
    let cur = el;
    while (cur && cur.nodeType === 1) {
      const cs = getComputedStyle(cur);
      if (cs.display === 'none' || cs.visibility === 'hidden' || parseFloat(cs.opacity || '1') <= 0.05) return true;
      if (cur.hasAttribute('inert') || cur.getAttribute('aria-hidden') === 'true') return true;
      const r = cur.getBoundingClientRect();
      if (parseFloat(cs.fontSize || '16') <= 0.5) return true;
      if ((cs.overflow === 'hidden' || cs.overflow === 'clip') && (r.width <= 1 || r.height <= 1)) return true;
      if (cs.clip === 'rect(0px, 0px, 0px, 0px)' || cs.clip === 'rect(1px, 1px, 1px, 1px)') return true;
      if (cs.clipPath && cs.clipPath.includes('inset(50%)')) return true;
      if (r.right < -500 || r.left > 10000) return true;
      cur = cur.parentElement;
    }
    return false;
  };
  const blocks = [];
  const enc = new TextEncoder();
  let bytes = 0;
  let truncated = false;
  const walker = document.createTreeWalker(document.body || document.documentElement, NodeFilter.SHOW_TEXT);
  let node;
  while ((node = walker.nextNode())) {
    const p = node.parentElement;
    if (!p || skipTags.has(p.tagName)) continue;
    if (isHidden(p)) continue;
    const t = (node.nodeValue || '').replace(/\s+/g, ' ').trim();
    if (!t) continue;
    const blen = enc.encode(t).length;
    if (bytes + blen > maxBytes) {
      truncated = true;
      break;
    }
    bytes += blen;
    blocks.push(t);
  }
  return {blocks, total_chars: bytes, truncated};
}'''

_FONTS_PROBE_JS = r'''() => {
  const generics = new Set([
    'serif','sans-serif','monospace','cursive','fantasy','system-ui',
    'ui-sans-serif','ui-serif','ui-monospace','ui-rounded','-apple-system',
    'blinkmacsystemfont','segoe ui','roboto','helvetica','helvetica neue',
    'arial','times','times new roman','georgia','courier','courier new','inherit','initial',
  ]);
  const loaded = new Set();
  const failed = [];
  const unloaded = new Set();
  const normalize = (f) => String(f || '').replace(/^["']+|["']+$/g, '').trim();
  if (document.fonts) {
    for (const f of document.fonts) {
      const fam = normalize(f.family).slice(0, 80);
      if (!fam) continue;
      if (f.status === 'loaded') loaded.add(fam);
      else if (f.status === 'error') failed.push({family: fam, status: 'error'});
      else if (f.status === 'unloaded') unloaded.add(fam);
    }
  }
  const used = new Set();
  for (const el of Array.from(document.querySelectorAll('h1,h2,h3,p,button,a,span,li')).slice(0, 150)) {
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden') continue;
    const first = normalize(String(cs.fontFamily || '').split(',')[0] || '').slice(0, 80);
    if (first && !generics.has(first.toLowerCase())) used.add(first);
  }
  const loadedLower = new Set(Array.from(loaded).map(x => x.toLowerCase()));
  const missingFamilies = [];
  for (const u of used) {
    if (!loadedLower.has(u.toLowerCase())) {
      const isFailed = failed.some(x => x.family.toLowerCase() === u.toLowerCase());
      const isDeclared = isFailed || Array.from(unloaded).some(x => x.toLowerCase() === u.toLowerCase());
      if (isDeclared || used.size > 0) {
        missingFamilies.push(u);
      }
    }
  }
  return {
    loaded: Array.from(loaded).slice(0, 40),
    failed: failed.slice(0, 40),
    missing_families: missingFamilies.slice(0, 40),
    total_loaded: loaded.size,
    total_failed: failed.length,
    total_missing: missingFamilies.length,
  };
}'''

_ABOVE_THE_FOLD_JS = r'''() => {
  const vw = window.innerWidth, vh = window.innerHeight;
  const isVis = (el) => {
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden' || parseFloat(cs.opacity || '1') <= 0.05) return false;
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0;
  };
  const info = (el) => {
    if (!el) return null;
    const r = el.getBoundingClientRect();
    const fit = r.top >= -1 && r.left >= -1 && r.bottom <= vh + 1 && r.right <= vw + 1;
    return {
      tag: el.tagName.toLowerCase(),
      text: String(el.innerText || '').trim().slice(0, 80),
      top: Math.round(r.top),
      bottom: Math.round(r.bottom),
      left: Math.round(r.left),
      right: Math.round(r.right),
      in_viewport: fit,
      clipped_bottom: r.bottom > vh + 1,
      clipped_right: r.right > vw + 1,
    };
  };
  let headline = Array.from(document.querySelectorAll('h1')).find(isVis) || null;
  if (!headline) {
    headline = Array.from(document.querySelectorAll('h2,[role="heading"]')).find(isVis) || null;
  }
  const ctaCandidates = Array.from(
    document.querySelectorAll('[data-cta], button, a[role="button"], input[type="submit"], a.btn, a.button')
  ).filter(isVis);
  let cta = ctaCandidates[0] || Array.from(document.querySelectorAll('a[href]')).find(isVis) || null;
  const hInfo = info(headline);
  const cInfo = info(cta);
  return {
    viewport: {width: vw, height: vh},
    headline_found: hInfo !== null,
    headline_fit: hInfo ? hInfo.in_viewport : false,
    headline: hInfo,
    cta_found: cInfo !== null,
    cta_fit: cInfo ? cInfo.in_viewport : false,
    cta: cInfo,
  };
}'''


def _run_focus_probe(page):
    FOCUS_DIR.mkdir(parents=True, exist_ok=True)
    # Capture baseline viewport before pressing Tab.
    page.screenshot(path=FOCUS_BEFORE_OUT, full_page=False)
    interactive_count = page.evaluate(
        '''() => Array.from(document.querySelectorAll('a[href],button:not([disabled]),input:not([disabled]):not([type="hidden"]),select:not([disabled]),textarea:not([disabled]),[tabindex]:not([tabindex="-1"])')).filter(el => { const cs = getComputedStyle(el); const r = el.getBoundingClientRect(); return cs.display !== 'none' && cs.visibility !== 'hidden' && r.width > 0 && r.height > 0; }).length'''
    )
    items = []
    seen_keys = set()
    max_steps = min(max(int(interactive_count), 0), 8)
    for step in range(max_steps):
        try:
            page.keyboard.press("Tab")
        except Exception:
            break
        info = page.evaluate(
            '''() => {
              const el = document.activeElement;
              if (!el || el === document.body || el === document.documentElement) return null;
              const r = el.getBoundingClientRect();
              if (r.width === 0 || r.height === 0) return null;
              const cs = getComputedStyle(el);
              let fv = false;
              try { fv = el.matches(':focus-visible'); } catch (e) {}
              const t = el.tagName.toLowerCase();
              const id = el.id ? '#' + String(el.id).slice(0, 40) : '';
              const key = t + id + '@' + Math.round(r.left) + ',' + Math.round(r.top);
              return {
                key,
                tag: t,
                selector: (t + id).slice(0, 80),
                focus_visible_matched: fv,
                outline_style: String(cs.outlineStyle || '').slice(0, 32),
                outline_width_px: Math.round((parseFloat(cs.outlineWidth) || 0) * 100) / 100,
                outline_color: String(cs.outlineColor || '').slice(0, 48),
                box_shadow: String(cs.boxShadow || '').slice(0, 100),
                rect: {x: Math.max(0, Math.floor(r.left - 8)), y: Math.max(0, Math.floor(r.top - 8)), w: Math.min(window.innerWidth, Math.ceil(r.width + 16)), h: Math.min(window.innerHeight, Math.ceil(r.height + 16))},
              };
            }'''
        )
        if not info or info["key"] in seen_keys:
            continue
        seen_keys.add(info["key"])
        has_css_outline = (
            info["outline_style"] not in ("", "none") and info["outline_width_px"] >= 1.0
        )
        has_box_shadow = info["box_shadow"] not in ("", "none")
        rect = info["rect"]
        clip_x = max(0, min(rect["x"], 1439))
        clip_y = max(0, min(rect["y"], 899))
        clip_w = max(1, min(rect["w"], 1440 - clip_x))
        clip_h = max(1, min(rect["h"], 900 - clip_y))
        after_path = str(FOCUS_DIR / f"focus_{len(items)}.png")
        try:
            page.screenshot(
                path=after_path,
                clip={"x": clip_x, "y": clip_y, "width": clip_w, "height": clip_h},
            )
            shot_ok = True
        except Exception:
            shot_ok = False
        items.append({
            "tag": info["tag"],
            "selector": _san(info["selector"], 80),
            "focus_visible_matched": bool(info["focus_visible_matched"]),
            "outline_style": _san(info["outline_style"], 32),
            "outline_width_px": info["outline_width_px"],
            "outline_color": _san(info["outline_color"], 48),
            "box_shadow": _san(info["box_shadow"], 100),
            "has_css_indicator": bool(has_css_outline or has_box_shadow),
            "after_png": after_path if shot_ok else None,
            "clip": {"x": clip_x, "y": clip_y, "w": clip_w, "h": clip_h},
        })
        if len(items) >= 6:
            break
    missing_ind = sum(1 for it in items if not it["has_css_indicator"])
    return {
        "interactive_count": int(interactive_count),
        "tested_count": len(items),
        "missing_indicator_count": missing_ind,
        "items": items,
    }


def _run_component_states_probe(page):
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    found = []
    missing = []
    state_metrics = {}
    for st in COMPONENT_STATES:
        info = page.evaluate(
            '''(st) => {
              const sels = [
                `[data-state="${st}"]`,
                `[data-component-state="${st}"]`,
                `.state-${st}`,
              ];
              let el = null;
              for (const s of sels) {
                el = document.querySelector(s);
                if (el) break;
              }
              if (!el) return null;
              const r = el.getBoundingClientRect();
              const cs = getComputedStyle(el);
              if (r.width === 0 || r.height === 0 || cs.display === 'none') return null;
              return {
                x: Math.max(0, Math.floor(r.left)),
                y: Math.max(0, Math.floor(r.top)),
                w: Math.max(1, Math.ceil(r.width)),
                h: Math.max(1, Math.ceil(r.height)),
                color: String(cs.color || '').slice(0, 48),
                background_color: String(cs.backgroundColor || '').slice(0, 48),
                outline_style: String(cs.outlineStyle || '').slice(0, 32),
                opacity: parseFloat(cs.opacity || '1'),
                text_preview: String(el.innerText || '').trim().slice(0, 48),
              };
            }''',
            st,
        )
        if not info:
            missing.append(st)
            continue
        found.append(st)
        tile_path = str(STATE_DIR / f"state_{st}.png")
        try:
            loc = page.locator(
                f'[data-state="{st}"], [data-component-state="{st}"], .state-{st}'
            ).first
            loc.screenshot(path=tile_path, timeout=TIMEOUT_MS)
            shot_ok = True
        except Exception:
            shot_ok = False
        state_metrics[st] = {
            "width": info["w"],
            "height": info["h"],
            "color": _san(info["color"], 48),
            "background_color": _san(info["background_color"], 48),
            "outline_style": _san(info["outline_style"], 32),
            "opacity": round(info["opacity"], 3),
            "text_preview": _san(info["text_preview"], 48),
            "tile_png": tile_path if shot_ok else None,
        }
    return {
        "scope": "component",
        "expected_states": COMPONENT_STATES,
        "states_found": found,
        "states_missing": missing,
        "complete": len(missing) == 0,
        "state_metrics": state_metrics,
    }


def _compute_copy_parity(desktop_copy, mobile_copy):
    d_norm = {" ".join(x.lower().split()) for x in desktop_copy.get("blocks", []) if x.strip()}
    m_norm = {" ".join(x.lower().split()) for x in mobile_copy.get("blocks", []) if x.strip()}
    miss_m = sorted(_san(x, 120) for x in (d_norm - m_norm))
    miss_d = sorted(_san(x, 120) for x in (m_norm - d_norm))
    union_sz = len(d_norm | m_norm)
    parity = 1.0 if union_sz == 0 else round(len(d_norm & m_norm) / union_sz, 4)
    return {
        "desktop_count": len(d_norm),
        "mobile_count": len(m_norm),
        "desktop_chars": int(desktop_copy.get("total_chars", 0)),
        "mobile_chars": int(mobile_copy.get("total_chars", 0)),
        "truncated": bool(desktop_copy.get("truncated") or mobile_copy.get("truncated")),
        "missing_on_mobile_count": len(miss_m),
        "missing_on_desktop_count": len(miss_d),
        "missing_on_mobile": miss_m[:30],
        "missing_on_desktop": miss_d[:30],
        "parity_ratio": parity,
    }


result = {}
fatal_err = None
with sync_playwright() as p:
    browser = p.chromium.launch(headless=True, args=CHROMIUM_ARGS)
    ctx_d = None
    ctx_m = None
    ctx_f = None
    try:
        # 1. Desktop 1440x900
        ctx_d, page_d = _new_hardened_context(browser, {"width": 1440, "height": 900})
        _load_page(page_d, START_URL)
        dom_desktop = page_d.evaluate(_INSPECT_DOM_JS)
        contrast_probe = page_d.evaluate(_CONTRAST_PROBE_JS)
        occlusion_probe = page_d.evaluate(_OCCLUSION_PROBE_JS)
        desktop_copy = page_d.evaluate(_VISIBLE_COPY_JS, MAX_DOM_TEXT_BYTES)
        fonts_probe = page_d.evaluate(_FONTS_PROBE_JS)
        page_d.screenshot(path=DESKTOP_OUT, full_page=True)
        focus_probe = _run_focus_probe(page_d)
        component_states = _run_component_states_probe(page_d) if SCOPE == "component" else None
        ctx_d.close()
        ctx_d = None

        # 2. Mobile 390x844
        ctx_m, page_m = _new_hardened_context(browser, {"width": 390, "height": 844})
        _load_page(page_m, START_URL)
        dom_mobile = page_m.evaluate(_INSPECT_DOM_JS)
        mobile_copy = page_m.evaluate(_VISIBLE_COPY_JS, MAX_DOM_TEXT_BYTES)
        page_m.screenshot(path=MOBILE_OUT, full_page=True)
        ctx_m.close()
        ctx_m = None

        # 3. Laptop 1280x800 above-the-fold
        ctx_f, page_f = _new_hardened_context(browser, {"width": 1280, "height": 800})
        _load_page(page_f, START_URL)
        fold_probe = page_f.evaluate(_ABOVE_THE_FOLD_JS)
        page_f.screenshot(path=FOLD_OUT, full_page=False)
        ctx_f.close()
        ctx_f = None

        result = {
            "desktop": dom_desktop,
            "mobile": dom_mobile,
            "web_probes": {
                "contrast": contrast_probe,
                "focus_visible": focus_probe,
                "occlusion": occlusion_probe,
                "copy_parity": _compute_copy_parity(desktop_copy, mobile_copy),
                "fonts": fonts_probe,
                "above_the_fold": fold_probe,
            },
            "component_states": component_states,
            "security_events": events,
        }
    except Exception as exc:
        fatal_err = _san(f"{type(exc).__name__}: {exc}", 200)
    finally:
        for c in (ctx_d, ctx_m, ctx_f):
            if c is not None:
                try:
                    c.close()
                except Exception:
                    pass
        try:
            browser.close()
        except Exception:
            pass
        _watchdog.cancel()

if fatal_err is not None:
    print(json.dumps({"fatal_error": fatal_err, "security_events": events}))
    sys.exit(0)

print(json.dumps(result))
"""


def _open_contained_png_fd(raw_path: Path, allowed_dir: Path) -> Optional[int]:
    """Verify symlink-free lstat containment inside allowed_dir and open regular PNG with O_NOFOLLOW."""
    try:
        safe_base = _validate_no_symlink_components_lstat(allowed_dir)
        real_base = Path(os.path.realpath(str(safe_base)))
        safe_target = _validate_no_symlink_components_lstat(raw_path)
        real_target = Path(os.path.realpath(str(safe_target)))
        if os.path.commonpath([str(real_base), str(real_target)]) != str(real_base):
            return None
        if real_target == real_base or real_target.suffix.lower() != ".png":
            return None
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        fd = os.open(str(real_target), flags)
    except (ValueError, OSError):
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            os.close(fd)
            return None
        return fd
    except OSError:
        os.close(fd)
        return None


def _compute_focus_pixel_metrics(
    focus_before_png: Path,
    focus_probe: Dict[str, Any],
    *,
    work_dir: Optional[Path] = None,
    focus_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Enrich focus_visible items with Pillow before/after screenshot pixel diff metrics."""
    items = focus_probe.get("items") or []
    if not items or not focus_before_png.is_file():
        return focus_probe
    from PIL import Image, ImageChops

    base_allowed = work_dir if work_dir is not None else focus_before_png.parent
    tiles_allowed = focus_dir if focus_dir is not None else base_allowed
    base_fd = _open_contained_png_fd(focus_before_png, base_allowed)
    if base_fd is None:
        return focus_probe

    try:
        with os.fdopen(base_fd, "rb") as base_fh, Image.open(base_fh) as base_raw:
            base_rgb = base_raw.convert("RGB")
            for item in items:
                after_raw_p = item.pop("after_png", None)
                clip = item.pop("clip", None)
                item["changed_pixels"] = 0
                item["max_luma_delta"] = 0
                item["has_pixel_diff"] = False
                if not after_raw_p or not isinstance(clip, dict):
                    continue
                after_fd = _open_contained_png_fd(Path(after_raw_p), tiles_allowed)
                if after_fd is None:
                    continue
                try:
                    with os.fdopen(after_fd, "rb") as after_fh, Image.open(after_fh) as after_im:
                        after_rgb = after_im.convert("RGB")
                        cx, cy = int(clip["x"]), int(clip["y"])
                        cw, ch = after_rgb.width, after_rgb.height
                        before_crop = base_rgb.crop((cx, cy, cx + cw, cy + ch))
                        diff = ImageChops.difference(before_crop, after_rgb).convert("L")
                        hist = diff.histogram()
                        changed = sum(hist[10:])
                        max_delta = 0
                        for val in range(255, -1, -1):
                            if hist[val] > 0:
                                max_delta = val
                                break
                        item["changed_pixels"] = int(changed)
                        item["max_luma_delta"] = int(max_delta)
                        item["has_pixel_diff"] = bool(changed >= 12 and max_delta >= 24)
                except OSError:
                    continue
    except OSError:
        return focus_probe

    missing_both = 0
    for item in items:
        has_ind = bool(item.get("has_css_indicator") or item.get("has_pixel_diff"))
        item["has_indicator"] = has_ind
        if not has_ind:
            missing_both += 1
    focus_probe["missing_indicator_count"] = missing_both
    return focus_probe


def _stitch_component_states_sheet(
    state_info: Dict[str, Any],
    out_path: Path,
    *,
    state_dir: Optional[Path] = None,
) -> Optional[Path]:
    """Stitch up to 8 captured component state tiles into a labeled 4x2 contact sheet."""
    metrics = state_info.get("state_metrics") or {}
    if not metrics:
        return None
    from PIL import Image, ImageDraw

    tile_w, tile_h = 360, 220
    header_h = 28
    cols, rows = 4, 2
    canvas = Image.new("RGB", (tile_w * cols, (tile_h + header_h) * rows), (24, 24, 27))
    draw = ImageDraw.Draw(canvas)

    for idx, st in enumerate(COMPONENT_STATES):
        col = idx % cols
        row = idx // cols
        ox = col * tile_w
        oy = row * (tile_h + header_h)
        draw.rectangle([ox, oy, ox + tile_w - 1, oy + header_h - 1], fill=(39, 39, 42))
        entry = metrics.get(st)
        if not entry:
            draw.text((ox + 10, oy + 7), f"{st.upper()} (MISSING)", fill=(248, 113, 113))
            draw.rectangle([ox + 6, oy + header_h + 6, ox + tile_w - 7, oy + header_h + tile_h - 7], outline=(82, 82, 91))
            continue
        draw.text((ox + 10, oy + 7), st.upper(), fill=(250, 248, 245))
        tile_raw = entry.pop("tile_png", None)
        if tile_raw and state_dir is not None:
            tile_fd = _open_contained_png_fd(Path(tile_raw), state_dir)
            if tile_fd is not None:
                try:
                    with os.fdopen(tile_fd, "rb") as tile_fh, Image.open(tile_fh) as im:
                        rgb = im.convert("RGB")
                        scale = min((tile_w - 12) / max(rgb.width, 1), (tile_h - 12) / max(rgb.height, 1))
                        rw = max(1, int(round(rgb.width * scale)))
                        rh = max(1, int(round(rgb.height * scale)))
                        resized = rgb.resize((rw, rh), Image.Resampling.LANCZOS)
                        px = ox + (tile_w - rw) // 2
                        py = oy + header_h + (tile_h - rh) // 2
                        canvas.paste(resized, (px, py))
                except OSError:
                    pass

    canvas.save(out_path, format="PNG")
    return out_path


def _sanitize_security_events(raw_events: Any) -> Dict[str, Any]:
    if not isinstance(raw_events, dict):
        return {}
    return sanitize_json_tree(raw_events, max_len=160)


def _run_playwright_capture(
    *,
    mode: str,
    out_dir: Path,
    target_raw_path: Optional[Path] = None,
    target_url: Optional[str] = None,
    allow_local_js: bool = False,
    scope: str = "page",
) -> Dict[str, Any]:
    if mode not in ("file", "url"):
        return {"status": "FAIL", "runtime_capture": "error", "reason": f"Invalid mode: {mode}", "pngs": [], "dom_audit": None}
    if scope not in ("page", "component"):
        return {"status": "FAIL", "runtime_capture": "error", "reason": f"Invalid scope: {scope}", "pngs": [], "dom_audit": None}
    if mode == "file" and allow_local_js:
        return {
            "status": "FAIL",
            "runtime_capture": "error",
            "reason": "--allow-local-js is forbidden for static HTML (file://) targets",
            "pngs": [],
            "dom_audit": None,
        }

    chromium_py, config_err = _resolve_chromium_python()
    if config_err:
        return {"status": "FAIL", "runtime_capture": "error", "reason": config_err, "pngs": [], "dom_audit": None}
    if chromium_py is None:
        return {
            "status": "FAIL",
            "runtime_capture": "unavailable",
            "reason": "Playwright Chromium interpreter not configured or present",
            "pngs": [],
            "dom_audit": None,
        }

    out_resolved = validate_no_symlink_path(out_dir, must_exist=False)
    out_resolved.mkdir(parents=True, exist_ok=True)
    desktop_png = out_resolved / "desktop.png"
    mobile_png = out_resolved / "mobile.png"
    fold_png = out_resolved / "fold_1280x800.png"

    with tempfile.TemporaryDirectory(prefix="vc_pw_work_", dir=tempfile.gettempdir()) as pw_tmp:
        work_dir = Path(pw_tmp)
        focus_before = work_dir / "focus_before.png"
        focus_dir = work_dir / "focus"
        state_dir = work_dir / "states"

        cfg: Dict[str, Any] = {
            "mode": mode,
            "allow_local_js": bool(allow_local_js and mode == "url"),
            "scope": scope,
            "out_dir": str(out_resolved),
            "desktop_out": str(desktop_png),
            "mobile_out": str(mobile_png),
            "fold_out": str(fold_png),
            "focus_before_out": str(focus_before),
            "focus_dir": str(focus_dir),
            "state_dir": str(state_dir),
            "chromium_args": list(CHROMIUM_HARDENED_ARGS),
            "timeout_ms": CONTEXT_TIMEOUT_MS,
            "watchdog_sec": INTERNAL_WATCHDOG_SEC,
            "max_response_bytes": MAX_RESPONSE_BYTES,
            "max_dom_text_bytes": MAX_DOM_TEXT_BYTES,
            "max_console_bytes": MAX_CONSOLE_BYTES,
            "max_redirect_hops": MAX_REDIRECT_HOPS,
            "allowed_static_exts": list(ALLOWED_STATIC_ASSET_EXTS),
            "component_states": list(COMPONENT_STATES),
        }
        if mode == "file":
            assert target_raw_path is not None
            cfg["target_raw_path"] = os.path.abspath(str(target_raw_path))
        else:
            assert target_url is not None
            cfg["target_url"] = target_url

        pw_env: Dict[str, str] = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "TMPDIR": os.environ.get("TMPDIR", "/tmp"),
        }
        if "HOME" in os.environ:
            pw_env["HOME"] = os.environ["HOME"]
        if "PLAYWRIGHT_BROWSERS_PATH" in os.environ:
            pw_env["PLAYWRIGHT_BROWSERS_PATH"] = os.environ["PLAYWRIGHT_BROWSERS_PATH"]

        try:
            res = subprocess.run(
                [str(chromium_py), "-c", _CHROMIUM_PROBE_CODE, json.dumps(cfg)],
                shell=False,
                stdin=subprocess.DEVNULL,
                env=pw_env,
                capture_output=True,
                text=True,
                timeout=SUBPROCESS_TIMEOUT_SEC,
                start_new_session=True,
            )
        except subprocess.TimeoutExpired:
            return {
                "status": "FAIL",
                "runtime_capture": "error",
                "reason": f"Playwright render timed out (>{SUBPROCESS_TIMEOUT_SEC}s)",
                "pngs": [],
                "dom_audit": None,
            }

        if res.returncode != 0:
            err_raw = (res.stderr or res.stdout).strip()
            return {
                "status": "FAIL",
                "runtime_capture": "error",
                "reason": sanitize_untrusted_text(err_raw, max_len=240),
                "pngs": [],
                "dom_audit": None,
            }

        try:
            payload = json.loads(res.stdout.strip().splitlines()[-1])
        except (IndexError, json.JSONDecodeError) as exc:
            return {
                "status": "FAIL",
                "runtime_capture": "error",
                "reason": sanitize_untrusted_text(f"Invalid Playwright DOM audit JSON: {exc}", max_len=240),
                "pngs": [],
                "dom_audit": None,
            }

        is_dict = isinstance(payload, dict)
        if not is_dict or payload.get("fatal_error"):
            return {
                "status": "FAIL",
                "runtime_capture": "error",
                "reason": sanitize_untrusted_text(
                    payload.get("fatal_error", "invalid-payload") if is_dict else "invalid-payload",
                    max_len=240,
                ),
                "pngs": [],
                "dom_audit": None,
                "security_events": _sanitize_security_events(payload.get("security_events")) if is_dict else {},
            }

        raw_probes = payload.get("web_probes") or {}
        if isinstance(raw_probes, dict) and isinstance(raw_probes.get("focus_visible"), dict):
            raw_probes["focus_visible"] = _compute_focus_pixel_metrics(
                focus_before,
                raw_probes["focus_visible"],
                work_dir=work_dir,
                focus_dir=focus_dir,
            )

        component_states = payload.get("component_states")
        sheet_png: Optional[Path] = None
        if scope == "component" and isinstance(component_states, dict):
            sheet_png = _stitch_component_states_sheet(
                component_states,
                out_resolved / "component_states.png",
                state_dir=state_dir,
            )
            component_states["sheet_png"] = str(sheet_png) if sheet_png else None

    pngs = [str(p) for p in (desktop_png, mobile_png) if p.is_file()]
    if len(pngs) != 2:
        return {
            "status": "FAIL",
            "runtime_capture": "error",
            "reason": "Playwright failed to emit both desktop.png and mobile.png",
            "pngs": pngs,
            "dom_audit": None,
        }

    dom_audit = sanitize_json_tree(
        {"desktop": payload.get("desktop"), "mobile": payload.get("mobile")},
        max_len=120,
    )
    web_probes = sanitize_json_tree(raw_probes, max_len=160)
    sec_events = _sanitize_security_events(payload.get("security_events"))

    out_dict: Dict[str, Any] = {
        "status": "PASS",
        "runtime_capture": "playwright_chromium",
        "mode": mode,
        "js_enabled": bool(allow_local_js and mode == "url"),
        "pngs": pngs,
        "fold_png": str(fold_png) if fold_png.is_file() else None,
        "dom_audit": dom_audit,
        "web_probes": web_probes,
        "security_events": sec_events,
    }
    if component_states is not None:
        out_dict["component_states"] = sanitize_json_tree(component_states, max_len=120)
    return out_dict


def render_html_to_pngs(
    html_path: Path,
    out_dir: Path,
    *,
    scope: str = "page",
) -> Dict[str, Any]:
    """Render static local HTML with JS disabled, component-wise lstat checks, and 6 web probes."""
    raw_path = Path(os.path.abspath(str(html_path)))
    try:
        _validate_no_symlink_components_lstat(raw_path)
        validate_no_symlink_path(raw_path, must_exist=True, allowed_suffixes=HTML_SUFFIXES)
        validate_no_symlink_path(out_dir, must_exist=False)
    except (ValueError, FileNotFoundError) as exc:
        return {
            "status": "FAIL",
            "runtime_capture": "error",
            "reason": sanitize_untrusted_text(str(exc), max_len=240),
            "pngs": [],
            "dom_audit": None,
        }
    return _run_playwright_capture(
        mode="file",
        out_dir=out_dir,
        target_raw_path=raw_path,
        allow_local_js=False,
        scope=scope,
    )


def render_url_to_pngs(
    url: str,
    out_dir: Path,
    *,
    allow_local_js: bool = False,
    scope: str = "page",
) -> Dict[str, Any]:
    """Render exact-origin loopback http://127.0.0.1:PORT URL with hardened ephemeral Chromium."""
    try:
        canonical_url = validate_loopback_target_url(url)
        validate_no_symlink_path(out_dir, must_exist=False)
    except (ValueError, FileNotFoundError) as exc:
        return {
            "status": "FAIL",
            "runtime_capture": "error",
            "reason": sanitize_untrusted_text(str(exc), max_len=240),
            "pngs": [],
            "dom_audit": None,
        }
    res = _run_playwright_capture(
        mode="url",
        out_dir=out_dir,
        target_url=canonical_url,
        allow_local_js=allow_local_js,
        scope=scope,
    )
    res["target_url"] = sanitize_untrusted_text(canonical_url, max_len=240)
    return res


def _parse_fps(rate_str: Any) -> float:
    raw = str(rate_str or "").strip()
    if not raw:
        return 0.0
    if "/" in raw:
        num_s, den_s = raw.split("/", 1)
        try:
            den = float(den_s)
            return float(num_s) / den if den > 0 else 0.0
        except ValueError:
            return 0.0
    try:
        return float(raw)
    except ValueError:
        return 0.0


def probe_media(media_path: Path) -> Dict[str, Any]:
    """Probe MP4, WebM, or GIF video stream geometry and duration via ffprobe."""
    try:
        media_resolved = validate_no_symlink_path(
            media_path, must_exist=True, allowed_suffixes=MEDIA_SUFFIXES
        )
    except (ValueError, FileNotFoundError) as exc:
        return {"status": "FAIL", "error": sanitize_untrusted_text(str(exc), max_len=240)}

    ffprobe_bin = _find_binary("ffprobe")
    if not ffprobe_bin:
        return {"status": "FAIL", "error": "Required ffprobe binary not found on PATH"}

    clean_env = _clean_subprocess_env()
    try:
        res = subprocess.run(
            [
                ffprobe_bin,
                "-protocol_whitelist",
                "file",
                "-v",
                "quiet",
                "-print_format",
                "json",
                "-show_format",
                "-show_streams",
                str(media_resolved),
            ],
            shell=False,
            stdin=subprocess.DEVNULL,
            env=clean_env,
            capture_output=True,
            text=True,
            timeout=60,
        )
    except subprocess.TimeoutExpired:
        return {"status": "FAIL", "error": "ffprobe timed out (>60s)"}

    if res.returncode != 0:
        err = sanitize_untrusted_text((res.stderr or res.stdout).strip(), max_len=240)
        return {"status": "FAIL", "error": f"ffprobe failed ({res.returncode}): {err}"}

    try:
        payload = json.loads(res.stdout or "{}")
    except json.JSONDecodeError as exc:
        return {"status": "FAIL", "error": sanitize_untrusted_text(f"Invalid ffprobe JSON: {exc}", max_len=240)}

    streams = payload.get("streams") or []
    fmt = payload.get("format") or {}
    vstream = next((s for s in streams if isinstance(s, dict) and s.get("codec_type") == "video"), None)
    if vstream is None:
        return {"status": "FAIL", "error": "No video stream found in media"}

    width = int(vstream.get("width") or 0)
    height = int(vstream.get("height") or 0)
    fps = _parse_fps(vstream.get("avg_frame_rate")) or _parse_fps(vstream.get("r_frame_rate"))
    dur_raw = fmt.get("duration") if fmt.get("duration") is not None else vstream.get("duration")
    try:
        duration_sec = float(dur_raw) if dur_raw is not None else 0.0
    except (TypeError, ValueError):
        duration_sec = 0.0
    if duration_sec <= 0.0 and fps > 0.0:
        try:
            nb_frames = int(vstream.get("nb_frames") or 0)
            if nb_frames > 0:
                duration_sec = nb_frames / fps
        except (TypeError, ValueError):
            pass

    return {
        "status": "PASS",
        "media_path": str(media_resolved),
        "file_bytes": media_resolved.stat().st_size,
        "width": width,
        "height": height,
        "fps": round(fps, 3),
        "duration_sec": round(duration_sec, 3),
        "codec_name": sanitize_untrusted_text(vstream.get("codec_name"), max_len=40),
        "format_name": sanitize_untrusted_text(fmt.get("format_name"), max_len=64),
    }


def render_media_to_keyframes(
    media_path: Path,
    out_dir: Path,
    *,
    num_frames: int = 6,
    blank_stddev_floor: float = 2.0,
) -> Dict[str, Any]:
    """Extract 6 evenly spaced keyframes via ffmpeg and compose a <=1920x720 3x2 contact sheet."""
    probe = probe_media(media_path)
    if probe.get("status") != "PASS":
        return {"status": "FAIL", "error": probe.get("error", "Media probe failed"), "pngs": [], "probe": probe}

    try:
        media_resolved = validate_no_symlink_path(
            media_path, must_exist=True, allowed_suffixes=MEDIA_SUFFIXES
        )
        out_resolved = validate_no_symlink_path(out_dir, must_exist=False)
    except (ValueError, FileNotFoundError) as exc:
        return {"status": "FAIL", "error": sanitize_untrusted_text(str(exc), max_len=240), "pngs": [], "probe": probe}

    ffmpeg_bin = _find_binary("ffmpeg")
    if not ffmpeg_bin:
        return {"status": "FAIL", "error": "Required ffmpeg binary not found on PATH", "pngs": [], "probe": probe}

    out_resolved.mkdir(parents=True, exist_ok=True)
    duration_sec = max(float(probe.get("duration_sec") or 0.0), 0.1)
    fps_val = max(float(probe.get("fps") or 8.0), 1.0)
    max_seek_ts = max(duration_sec - max(0.04, 1.0 / fps_val), 0.0)
    clean_env = _clean_subprocess_env()

    frame_paths: List[Path] = []
    for idx in range(num_frames):
        ts = min(((idx + 0.5) / num_frames) * duration_sec, max_seek_ts)
        try:
            frame_out = validate_no_symlink_path(
                out_resolved / f"frame-{idx + 1}.png", must_exist=False, allowed_suffixes=(".png",)
            )
        except (ValueError, FileNotFoundError) as exc:
            return {"status": "FAIL", "error": sanitize_untrusted_text(str(exc), max_len=240), "pngs": [], "probe": probe}
        try:
            res = subprocess.run(
                [
                    ffmpeg_bin,
                    "-nostdin",
                    "-protocol_whitelist",
                    "file",
                    "-y",
                    "-v",
                    "error",
                    "-ss",
                    f"{ts:.3f}",
                    "-i",
                    str(media_resolved),
                    "-frames:v",
                    "1",
                    str(frame_out),
                ],
                shell=False,
                stdin=subprocess.DEVNULL,
                env=clean_env,
                capture_output=True,
                text=True,
                timeout=60,
            )
        except subprocess.TimeoutExpired:
            return {"status": "FAIL", "error": f"ffmpeg frame {idx + 1} extraction timed out (>60s)", "pngs": [], "probe": probe}
        if res.returncode != 0 or not frame_out.is_file():
            err = sanitize_untrusted_text((res.stderr or res.stdout).strip(), max_len=240)
            return {"status": "FAIL", "error": f"ffmpeg frame {idx + 1} extraction failed: {err}", "pngs": [], "probe": probe}
        try:
            verified_frame = validate_no_symlink_path(frame_out, must_exist=True, allowed_suffixes=(".png",))
        except (ValueError, FileNotFoundError) as exc:
            return {"status": "FAIL", "error": sanitize_untrusted_text(str(exc), max_len=240), "pngs": [], "probe": probe}
        frame_paths.append(verified_frame)

    from PIL import Image, ImageDraw, ImageStat

    try:
        sheet_path = validate_no_symlink_path(
            out_resolved / "keyframes.png", must_exist=False, allowed_suffixes=(".png",)
        )
    except (ValueError, FileNotFoundError) as exc:
        return {"status": "FAIL", "error": sanitize_untrusted_text(str(exc), max_len=240), "pngs": [], "probe": probe}

    frame_stats = []
    blank_frames = 0
    tile_w = 640
    tile_h = 360
    sheet = Image.new("RGB", (tile_w * 3, tile_h * 2), (24, 24, 27))
    draw = ImageDraw.Draw(sheet)

    for idx, fp in enumerate(frame_paths):
        with Image.open(fp) as im:
            gray = im.convert("L")
            stddev = float(ImageStat.Stat(gray).stddev[0])
            is_blank = stddev < blank_stddev_floor
            if is_blank:
                blank_frames += 1
            frame_stats.append({
                "index": idx + 1,
                "path": str(fp),
                "stddev": round(stddev, 3),
                "blank": is_blank,
            })
            rgb = im.convert("RGB")
            scale = min(tile_w / max(rgb.width, 1), tile_h / max(rgb.height, 1))
            rw = max(1, int(round(rgb.width * scale)))
            rh = max(1, int(round(rgb.height * scale)))
            resized = rgb.resize((rw, rh), Image.Resampling.LANCZOS)
            col = idx % 3
            row = idx // 3
            ox = col * tile_w + (tile_w - rw) // 2
            oy = row * tile_h + (tile_h - rh) // 2
            sheet.paste(resized, (ox, oy))
            bx = col * tile_w + 10
            by = row * tile_h + 10
            draw.rectangle([bx, by, bx + 42, by + 22], fill=(24, 24, 27))
            draw.text((bx + 8, by + 5), f"F{idx + 1}", fill=(250, 248, 245))

    sheet.save(sheet_path, format="PNG")
    return {
        "status": "PASS",
        "runtime_capture": "ffmpeg_ffprobe",
        "probe": probe,
        "frames": frame_stats,
        "blank_frames": blank_frames,
        "keyframes_sheet": str(sheet_path),
        "pngs": [str(sheet_path), *(str(p) for p in frame_paths)],
    }


RASTER_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp")
ALLOWED_RASTER_FORMATS = ["PNG", "JPEG", "WEBP"]
MAX_COMPARISON_HEIGHT = 1080
MAX_COMPARISON_WIDTH = 3840
MAX_REFERENCE_FILE_BYTES = 25 * 1024 * 1024
MAX_RASTER_PIXELS = 40_000_000
COMPARISON_HEADER_H = 36
COMPARISON_DIVIDER_W = 16


def _open_regular_image_fd(path: Path) -> int:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(str(path), flags)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise ValueError(f"Non-regular file refused: {path.name}")
        if st.st_size > MAX_REFERENCE_FILE_BYTES:
            raise ValueError(f"Image exceeds {MAX_REFERENCE_FILE_BYTES}-byte cap: {path.name}")
    except Exception:
        os.close(fd)
        raise
    return fd


def _to_rgb_composited(img: Any, bg_rgb: Tuple[int, int, int]) -> Any:
    from PIL import Image

    if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
        rgba = img.convert("RGBA")
        bg = Image.new("RGBA", rgba.size, (*bg_rgb, 255))
        return Image.alpha_composite(bg, rgba).convert("RGB")
    return img.convert("RGB")


def stitch_reference_comparison(reference_path: Path, candidate_path: Path, out_path: Path) -> Path:
    """Validate reference/candidate images and atomically stitch side-by-side REFERENCE | CANDIDATE PNG."""
    ref_resolved = validate_no_symlink_path(
        reference_path, must_exist=True, allowed_suffixes=RASTER_SUFFIXES
    )
    cand_resolved = validate_no_symlink_path(
        candidate_path, must_exist=True, allowed_suffixes=RASTER_SUFFIXES
    )
    out_resolved = validate_no_symlink_path(
        out_path, must_exist=False, allowed_suffixes=(".png",)
    )
    if out_resolved == cand_resolved or out_resolved == ref_resolved:
        raise ValueError("Comparison output path must differ from reference and candidate inputs")
    out_resolved.parent.mkdir(parents=True, exist_ok=True)

    from PIL import Image, ImageDraw, ImageOps

    old_max_pixels = Image.MAX_IMAGE_PIXELS
    Image.MAX_IMAGE_PIXELS = MAX_RASTER_PIXELS
    ref_fd = -1
    cand_fd = -1
    tmp_path: Optional[Path] = None
    try:
        ref_fd = _open_regular_image_fd(ref_resolved)
        cand_fd = _open_regular_image_fd(cand_resolved)
        with os.fdopen(ref_fd, "rb") as ref_fh, os.fdopen(cand_fd, "rb") as cand_fh:
            ref_fd = -1
            cand_fd = -1
            with Image.open(ref_fh, formats=ALLOWED_RASTER_FORMATS) as ref_raw, Image.open(
                cand_fh, formats=ALLOWED_RASTER_FORMATS
            ) as cand_raw:
                if ref_raw.width * ref_raw.height > MAX_RASTER_PIXELS or cand_raw.width * cand_raw.height > MAX_RASTER_PIXELS:
                    raise ValueError("Image pixel count exceeds safety limit")
                ref_img = _to_rgb_composited(ImageOps.exif_transpose(ref_raw), (24, 24, 27))
                cand_img = _to_rgb_composited(ImageOps.exif_transpose(cand_raw), (24, 24, 27))

        aspect_sum = (ref_img.width / max(ref_img.height, 1)) + (cand_img.width / max(cand_img.height, 1))
        if aspect_sum <= 0:
            raise ValueError("Invalid image dimensions")
        target_h = min(MAX_COMPARISON_HEIGHT, max(ref_img.height, cand_img.height, 1))
        max_content_w = max(2, MAX_COMPARISON_WIDTH - COMPARISON_DIVIDER_W)
        if target_h * aspect_sum > max_content_w:
            target_h = max(1, int(max_content_w / aspect_sum))

        ref_w = max(1, round(ref_img.width * (target_h / max(ref_img.height, 1))))
        cand_w = max(1, round(cand_img.width * (target_h / max(cand_img.height, 1))))
        if ref_w + COMPARISON_DIVIDER_W + cand_w > MAX_COMPARISON_WIDTH:
            overflow = (ref_w + COMPARISON_DIVIDER_W + cand_w) - MAX_COMPARISON_WIDTH
            if ref_w >= cand_w and ref_w > overflow:
                ref_w -= overflow
            elif cand_w > overflow:
                cand_w -= overflow
            else:
                raise ValueError("Combined comparison dimensions exceed width limit")

        ref_resized = ref_img.resize((ref_w, target_h), Image.Resampling.LANCZOS)
        cand_resized = cand_img.resize((cand_w, target_h), Image.Resampling.LANCZOS)

        canvas_w = ref_w + COMPARISON_DIVIDER_W + cand_w
        canvas_h = COMPARISON_HEADER_H + target_h
        canvas = Image.new("RGB", (canvas_w, canvas_h), (24, 24, 27))
        draw = ImageDraw.Draw(canvas)

        draw.rectangle([0, 0, ref_w - 1, COMPARISON_HEADER_H - 1], fill=(39, 39, 42))
        draw.rectangle([ref_w + COMPARISON_DIVIDER_W, 0, canvas_w - 1, COMPARISON_HEADER_H - 1], fill=(39, 39, 42))
        if ref_w >= 72:
            draw.text((12, 12), "REFERENCE", fill=(250, 248, 245))
        if cand_w >= 72:
            draw.text((ref_w + COMPARISON_DIVIDER_W + 12, 12), "CANDIDATE", fill=(250, 248, 245))

        canvas.paste(ref_resized, (0, COMPARISON_HEADER_H))
        canvas.paste(cand_resized, (ref_w + COMPARISON_DIVIDER_W, COMPARISON_HEADER_H))

        tmp_fd, tmp_name = tempfile.mkstemp(prefix=".vc_comp_", suffix=".png", dir=str(out_resolved.parent))
        tmp_path = Path(tmp_name)
        with os.fdopen(tmp_fd, "wb") as out_fh:
            canvas.save(out_fh, format="PNG")
            out_fh.flush()
            os.fsync(out_fh.fileno())
        os.chmod(tmp_path, 0o644)
        validate_no_symlink_path(out_resolved, must_exist=False, allowed_suffixes=(".png",))
        os.replace(tmp_path, out_resolved)
        tmp_path = None
    finally:
        Image.MAX_IMAGE_PIXELS = old_max_pixels
        if ref_fd >= 0:
            os.close(ref_fd)
        if cand_fd >= 0:
            os.close(cand_fd)
        if tmp_path is not None and tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
    return out_resolved


def _fail_json(msg: str) -> int:
    print(json.dumps({"status": "FAIL", "error": sanitize_untrusted_text(msg, max_len=240), "pngs": []}))
    return 1


def main() -> int:
    parser = argparse.ArgumentParser(description="Visual Craft preview renderer & hardened web probe")
    parser.add_argument("--target", help="Local file path (.pptx, .html, .htm, image, or media)")
    parser.add_argument("--url", help="Loopback-only URL (http://127.0.0.1:PORT/...)")
    parser.add_argument("--allow-local-js", action="store_true", help="Explicit JS opt-in for --url loopback app ONLY")
    parser.add_argument("--scope", choices=("page", "component"), default="page", help="Capture scope")
    parser.add_argument("--out-dir", help="Output directory for rendered PNGs")
    parser.add_argument("--reference", help="Optional reference image path to stitch side-by-side")
    parser.add_argument("--baseline-url", help="Baseline loopback URL for redesign comparison.png")
    parser.add_argument("--baseline-html", help="Baseline static HTML path for redesign comparison.png")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    if bool(args.target) == bool(args.url):
        return _fail_json("Specify exactly one of --target or --url")
    if args.baseline_url and args.baseline_html:
        return _fail_json("Specify at most one of --baseline-url or --baseline-html")
    if args.allow_local_js and not args.url:
        return _fail_json("--allow-local-js is only permitted with --url (never static HTML)")

    scratch_dir: Optional[Path] = None
    if args.out_dir:
        try:
            out_dir = validate_no_symlink_path(Path(args.out_dir), must_exist=False)
            out_dir.mkdir(parents=True, exist_ok=True)
        except (ValueError, FileNotFoundError) as exc:
            return _fail_json(f"Invalid --out-dir: {exc}")
    elif args.url or args.baseline_url or args.baseline_html:
        try:
            scratch_dir = create_ephemeral_scratch_dir(
                Path(os.environ.get("VISUAL_CRAFT_SCRATCH_ROOT", str(Path.cwd())))
            )
            out_dir = scratch_dir
        except (ValueError, FileNotFoundError, OSError) as exc:
            return _fail_json(f"Failed creating ephemeral scratch dir: {exc}")
    else:
        return _fail_json("--out-dir is required for --target captures")

    ref_resolved: Optional[Path] = None
    if args.reference:
        try:
            ref_resolved = validate_no_symlink_path(
                Path(args.reference), must_exist=True, allowed_suffixes=RASTER_SUFFIXES
            )
        except (ValueError, FileNotFoundError) as exc:
            return _fail_json(f"Invalid --reference: {exc}")

    if args.url:
        result = render_url_to_pngs(
            args.url,
            out_dir,
            allow_local_js=args.allow_local_js,
            scope=args.scope,
        )
    else:
        raw_target_path = Path(os.path.abspath(str(args.target)))
        try:
            _validate_no_symlink_components_lstat(raw_target_path)
            target = validate_no_symlink_path(raw_target_path, must_exist=True)
        except (ValueError, FileNotFoundError) as exc:
            return _fail_json(f"Invalid --target: {exc}")
        if not target.is_file():
            return _fail_json(f"Target is not a regular file: {target}")

        suffix = target.suffix.lower()
        if suffix == ".pptx":
            result = render_pptx_to_pngs(target, out_dir)
        elif suffix in HTML_SUFFIXES:
            result = render_html_to_pngs(raw_target_path, out_dir, scope=args.scope)
        elif suffix in MEDIA_SUFFIXES:
            result = render_media_to_keyframes(target, out_dir)
        elif suffix in RASTER_SUFFIXES and ref_resolved is not None:
            result = {
                "status": "PASS",
                "runtime_capture": "raster_passthrough",
                "pngs": [str(target)],
            }
        else:
            safe_suffix = sanitize_untrusted_text(suffix, max_len=40)
            result = {"status": "FAIL", "error": f"Unsupported format: {safe_suffix}", "pngs": []}

    # Redesign baseline capture & comparison.png in mode-0700 .visual-craft-scratch/.
    if (args.baseline_url or args.baseline_html) and result.get("status") == "PASS" and result.get("pngs"):
        try:
            if scratch_dir is None:
                scratch_dir = create_ephemeral_scratch_dir(out_dir)
            base_out = scratch_dir / "baseline"
            base_out.mkdir(parents=True, exist_ok=True)
            if args.baseline_url:
                base_res = render_url_to_pngs(args.baseline_url, base_out, allow_local_js=args.allow_local_js, scope="page")
            else:
                base_raw = Path(os.path.abspath(str(args.baseline_html)))
                base_res = render_html_to_pngs(base_raw, base_out, scope="page")

            if base_res.get("status") != "PASS" or not base_res.get("pngs"):
                result = {
                    "status": "FAIL",
                    "error": sanitize_untrusted_text(
                        f"Baseline capture failed: {base_res.get('reason') or base_res.get('error') or 'unknown'}",
                        max_len=240,
                    ),
                    "pngs": [],
                    "scratch_dir": str(scratch_dir),
                }
            else:
                from PIL import Image

                comp_path = stitch_reference_comparison(
                    Path(base_res["pngs"][0]),
                    Path(result["pngs"][0]),
                    scratch_dir / "comparison.png",
                )
                result["comparison_png"] = str(comp_path)
                result["scratch_dir"] = str(scratch_dir)
                result["baseline_capture"] = {
                    "status": "PASS",
                    "mode": base_res.get("mode"),
                    "security_events": base_res.get("security_events"),
                }
                result["pngs"] = [str(comp_path), *result["pngs"]]
        except (ValueError, FileNotFoundError, OSError, MemoryError) as exc:
            result = {
                "status": "FAIL",
                "error": sanitize_untrusted_text(f"Baseline comparison failed: {exc}", max_len=240),
                "pngs": [],
            }
    elif ref_resolved is not None and result.get("status") == "PASS" and result.get("pngs"):
        from PIL import Image

        try:
            comparison_path = stitch_reference_comparison(
                ref_resolved,
                Path(result["pngs"][0]),
                out_dir / "comparison.png",
            )
            result["comparison_png"] = str(comparison_path)
            result["reference_path"] = str(ref_resolved)
            result["pngs"] = [str(comparison_path), *result["pngs"]]
        except (ValueError, FileNotFoundError, OSError, Image.DecompressionBombError, MemoryError) as exc:
            result = {
                "status": "FAIL",
                "error": sanitize_untrusted_text(f"Reference stitching failed: {exc}", max_len=240),
                "pngs": [],
            }

    if scratch_dir is not None and "scratch_dir" not in result:
        result["scratch_dir"] = str(scratch_dir)

    print(json.dumps(result, indent=2))
    return 0 if result.get("status") == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
