#!/usr/bin/env python3
"""Shared path-safety, sanitization, OOXML validation, SSRF, and Canvas State controls."""

from __future__ import annotations

import argparse
import ipaddress
import json
import math
import os
import posixpath
import re
import select
import socket
import socketserver
import stat
import subprocess
import sys
import tempfile
import threading
import unicodedata
import urllib.parse
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

BREAKOUT_RE = re.compile(
    r"(?:---|<!--|-->|(?:^|\s)\.\.\.(?=\s|$)|"
    r"<\s*/?\s*(?:script|iframe|frame|object|embed|applet|base|meta|link|style|svg|img|system|developer|tool_call|rendered_preview_paths|untrusted_[a-z0-9_]*)\b[^>\n]*>?|"
    r"(?:on[a-z_]+|srcdoc)\s*=|(?:java|vb)script\s*:|data\s*:\s*(?:text/html|image/svg\+xml))",
    re.IGNORECASE,
)

_SCHEME_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:")
_CGNAT_NET = ipaddress.ip_network("100.64.0.0/10")
DENIED_DEMBRANDT_HOSTS = frozenset({"saasui.design", "dribbble.com"})
_IPV6_DISALLOWED_NETS = (
    ipaddress.ip_network("64:ff9b::/96"),
    ipaddress.ip_network("64:ff9b:1::/48"),
    ipaddress.ip_network("2002::/16"),
    ipaddress.ip_network("2001::/32"),
    ipaddress.ip_network("::/96"),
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


def _is_disallowed_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip_obj, ipaddress.IPv6Address):
        if ip_obj.ipv4_mapped is not None:
            ip_obj = ip_obj.ipv4_mapped
        elif any(ip_obj in net for net in _IPV6_DISALLOWED_NETS):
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
    if isinstance(ip_obj, ipaddress.IPv4Address) and ip_obj in _CGNAT_NET:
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
) -> Dict[str, Any]:
    """Advance Canvas State deterministically enforcing modality/mode max_renders, weakest_dimension, rollback, and resets_used<1."""
    if v1_status not in ("PASS", "WARN_ESCALATE_V2", "FAIL"):
        raise ValueError(f"Invalid v1_status: {v1_status!r}")
    if v2_verdict is not None and v2_verdict not in ("APPROVE", "PUSHBACK"):
        raise ValueError(f"Invalid v2_verdict: {v2_verdict!r}")
    if mode is not None and mode not in ("one-shot", "deep"):
        raise ValueError(f"Invalid mode: {mode!r}")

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


def build_hnd04_bundle(
    user_brief: str,
    png_paths: List[str],
    v1_reports: Dict[str, Any],
    calibration_anchors: List[str],
    *,
    extra_keys: Optional[Dict[str, Any]] = None,
    max_bytes: int = 65536,
) -> str:
    """Assemble strictly the 4-item HND-04 V2 input contract with StruQ XML fences."""
    if extra_keys:
        raise ValueError(
            f"HND-04 isolation violation: prohibited extra inputs {sorted(extra_keys.keys())}"
        )
    if not png_paths:
        raise ValueError("HND-04 requires at least one rendered preview image path")

    safe_pngs: List[str] = []
    for p in png_paths:
        resolved_img = validate_no_symlink_path(
            Path(str(p)),
            must_exist=True,
            allowed_suffixes=(".png", ".jpg", ".jpeg", ".webp"),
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


def run_dembrandt_extract(url: str) -> str:
    """Validate public HTTPS URL, enforce gallery denylist and CONNECT-443 SSRF proxy, run dembrandt with minimal env."""
    safe_url = validate_public_https_url(url)
    host = (urllib.parse.urlparse(safe_url).hostname or "").rstrip(".").lower()
    if _is_denied_host(host, DENIED_DEMBRANDT_HOSTS):
        raise ValueError(f"Gallery/aggregator host blocked from token extraction: {host}")
    server, thread, port = start_ssrf_proxy(denied_hosts=DENIED_DEMBRANDT_HOSTS)
    proxy_url = f"http://127.0.0.1:{port}"
    with tempfile.TemporaryDirectory(prefix="vc_dembrandt_") as home_tmp:
        path_parts = [os.environ.get("PATH", ""), "/usr/local/bin", "/usr/bin", "/bin"]
        if sys.platform == "darwin":
            path_parts.insert(1, "/opt/homebrew/bin")
        env: Dict[str, str] = {
            "PATH": os.pathsep.join(p for p in path_parts if p),
            "HOME": home_tmp,
            "TMPDIR": home_tmp,
            "HTTP_PROXY": proxy_url,
            "HTTPS_PROXY": proxy_url,
            "ALL_PROXY": proxy_url,
            "http_proxy": proxy_url,
            "https_proxy": proxy_url,
            "all_proxy": proxy_url,
            "NO_PROXY": "",
            "no_proxy": "",
        }
        try:
            res = subprocess.run(
                ["npx", "--yes", "--ignore-scripts", "--package=dembrandt@0.4.2", "dembrandt", safe_url, "--json"],
                shell=False,
                stdin=subprocess.DEVNULL,
                env=env,
                capture_output=True,
                text=True,
                timeout=45,
            )
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2.0)
    if res.returncode != 0:
        err = sanitize_untrusted_text(res.stderr or f"exit {res.returncode}", max_len=300)
        raise RuntimeError(f"dembrandt extraction failed: {err}")
    clean_out = sanitize_untrusted_text(res.stdout, max_len=12000)
    return f"<untrusted_design_md>\n{clean_out}\n</untrusted_design_md>"


def _cli_main() -> int:
    parser = argparse.ArgumentParser(description="Visual Craft shared SSRF & safety CLI")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--validate-url", help="Validate public HTTPS URL (offline + DNS)")
    group.add_argument("--dembrandt-extract", help="Run pinned dembrandt against validated HTTPS URL")
    args = parser.parse_args()

    try:
        if args.validate_url:
            validated = validate_public_https_url(args.validate_url)
            print(json.dumps({"status": "PASS", "url": validated}))
            return 0
        if args.dembrandt_extract:
            print(run_dembrandt_extract(args.dembrandt_extract))
            return 0
    except (ValueError, RuntimeError, subprocess.TimeoutExpired) as exc:
        print(json.dumps({"status": "FAIL", "error": sanitize_untrusted_text(str(exc), max_len=300)}))
        return 1
    return 1


if __name__ == "__main__":
    sys.exit(_cli_main())
