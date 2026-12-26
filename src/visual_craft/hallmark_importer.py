#!/usr/bin/env python3
"""Optional pinned, fail-closed importer for MIT-licensed Hallmark theme assets.

Design & security contract:
  - Pins upstream Nutlope/hallmark strictly to COMMIT.
  - Loads per-file SHA-256 manifest exclusively from local package resources
    via importlib.resources (never from archive or --from-dir).
  - Fetches exclusively via http.client.HTTPSConnection("codeload.github.com", 443)
    with TLS 1.2+, certificate/hostname verification, monotonic connect/read
    deadline, zero redirect following (all 3xx refused), identity Content-Encoding
    only, strict Content-Length validation, and incremental 25 MiB socket-stream cap.
  - Streams tar.gz strictly through a bounded zlib gzip reader (no concatenated
    streams, 50 MiB uncompressed cap, 20:1 compression ratio cap) and
    tarfile.open(..., mode="r|") + tf.extractfile() against the exact local
    manifest allowlist (exact hallmark-<COMMIT>/ prefix, max 200 members,
    rejecting symlinks, hardlinks, FIFOs, devices, extras, duplicates,
    NFC/NFD APFS case-collisions, and path traversal).
  - --from-dir uses dir_fd-relative O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC
    traversal and O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC + fstat S_ISREG
    bounded reads with identical manifest allowlist and NFC/NFD collision checks.
  - Verifies raw bytes against the local SHA-256 manifest via hmac.compare_digest
    strictly BEFORE Pillow verification/metadata-stripping re-encode or .md
    sanitization.
  - Installs outputs atomically from a mode-0700 same-filesystem staging directory
    using O_CREAT | O_EXCL | O_NOFOLLOW mode-0600 file writes and rollback-safe
    directory rename.
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import http.client
import importlib.resources
import io
import json
import os
import re
import secrets
import shutil
import ssl
import stat
import sys
import tarfile
import tempfile
import threading
import time
import unicodedata
import warnings
import zlib
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from PIL import Image

from visual_craft.vc_common import (
    _parse_strict_json,
    _strip_cf_and_tags,
    _validate_no_symlink_components_lstat,
    sanitize_untrusted_text,
)

# ---------------------------------------------------------------------------
# Pinned upstream source & hard security limits
# ---------------------------------------------------------------------------

SOURCE_REPO = "Nutlope/hallmark"
COMMIT = "04977e15f3dfd6ee4b74c887dac3eb52665d6c92"
ALLOWED_HOST = "codeload.github.com"
ALLOWED_PORT = 443
ARCHIVE_PATH = f"/Nutlope/hallmark/tar.gz/{COMMIT}"
ARCHIVE_PREFIX = f"hallmark-{COMMIT}/"
MANIFEST_RESOURCE_PATH = "data/hallmark-sha256-manifest.json"
MANIFEST_SCHEMA_VERSION = "1.0"

EXPECTED_THEME_COUNT = 50
MAX_COMPRESSED_BYTES = 25 * 1024 * 1024  # 26,214,400 bytes
MAX_UNCOMPRESSED_BYTES = 50 * 1024 * 1024  # 52,428,800 bytes
MAX_MEMBERS = 200
MAX_COMPRESSION_RATIO = 20.0
RATIO_CHECK_MIN_BYTES = 64 * 1024  # Avoid false positives on tiny tar headers
MAX_MANIFEST_BYTES = 256 * 1024
MAX_SINGLE_RECIPE_BYTES = 64 * 1024
MAX_SINGLE_IMAGE_BYTES = 5 * 1024 * 1024
MAX_IMAGE_PIXELS = 4_000_000

DEFAULT_TIMEOUT_SEC = 30.0
MAX_TIMEOUT_SEC = 120.0
CHUNK_SIZE = 65536
ALLOWED_IMAGE_FORMATS = ("PNG", "JPEG")
_ALLOWED_IMG_SUFFIXES = (".jpg", ".jpeg", ".png")
_ALLOWED_RECIPE_SUFFIXES = (".md",)
_ALLOWED_MANIFEST_DIRS = ("hallmark-themes", "taste-deck")

_HEX64_RE = re.compile(r"^[0-9a-f]{64}\Z")
_DIGITS_RE = re.compile(r"^[0-9]+\Z")
_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,47}\Z")
_REL_PATH_RE = re.compile(r"^(?:hallmark-themes/[a-z0-9][a-z0-9-]{0,47}\.md|taste-deck/hm-[a-z0-9][a-z0-9-]{0,47}\.(?:jpg|jpeg|png))\Z")

_RECIPE_EXTERNAL_STYLESHEET_RE = re.compile(
    r"(?:<\s*link\b|fonts\.googleapis\.com|fonts\.gstatic\.com|@import\s+url\s*\()",
    re.IGNORECASE,
)
_RECIPE_MULTILINE_BREAKOUT_RE = re.compile(
    r"(?:<\s*/?\s*(?:untrusted_[a-z0-9_]*|script|iframe|frame|object|embed|applet|base|meta|link|style|svg|img|system|developer|tool_call|rendered_preview_paths)\b[\s\S]*?>|"
    r"<!--[\s\S]*?-->|"
    r"<!--[\s\S]*$|"
    r"<\s*/?\s*(?:untrusted_[a-z0-9_]*|script|iframe|frame|object|embed|applet|base|meta|link|style|svg|img|system|developer|tool_call|rendered_preview_paths)\b[\s\S]*$)",
    re.IGNORECASE,
)

_PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
_JPEG_MAGIC = b"\xff\xd8\xff"

_PILLOW_PIXEL_LOCK = threading.Lock()
_SAFE_DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)
_SAFE_FILE_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | getattr(os, "O_CLOEXEC", 0)
_SAFE_WRITE_FLAGS = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)


class ImportSecurityError(ValueError):
    """Raised whenever an import violates a security, integrity, or contract check."""


def _default_dest_dir() -> Path:
    xdg = os.environ.get("XDG_DATA_HOME", "").strip()
    if xdg and os.path.isabs(xdg):
        return Path(xdg) / "visual-craft" / "hallmark"
    return Path.home() / ".local" / "share" / "visual-craft" / "hallmark"


def _collision_key(rel_path: str) -> str:
    """Canonical NFC-normalized case-folded collision key for APFS parity."""
    return unicodedata.normalize("NFC", rel_path).casefold()


def _validate_rel_path_syntax(rel_path: str) -> str:
    """Reject traversal, backslashes, NUL, control chars, whitespace, absolute paths, and bad syntax."""
    if not isinstance(rel_path, str) or not rel_path:
        raise ImportSecurityError("Empty or non-string relative path rejected")
    if "\x00" in rel_path or "\\" in rel_path:
        raise ImportSecurityError("NUL byte or backslash in path rejected")
    if rel_path != rel_path.strip():
        raise ImportSecurityError("Leading or trailing whitespace in path rejected")
    if rel_path.startswith("/") or rel_path.endswith("/"):
        raise ImportSecurityError("Absolute or trailing-slash relative path rejected")
    for ch in rel_path:
        code = ord(ch)
        if code < 0x20 or code == 0x7F or (0x80 <= code <= 0x9F):
            raise ImportSecurityError("Control character in path rejected")
        if unicodedata.category(ch) == "Cf" or 0xE0000 <= code <= 0xE007F:
            raise ImportSecurityError("Format/tag character in path rejected")
    parts = rel_path.split("/")
    for part in parts:
        if not part or part in (".", ".."):
            raise ImportSecurityError("Empty, '.', or '..' path segment rejected")
        if part != part.strip():
            raise ImportSecurityError("Whitespace-padded path segment rejected")
        if ":" in part:
            raise ImportSecurityError("Colon in path segment rejected")
    return rel_path


# ---------------------------------------------------------------------------
# Local-only manifest loading via importlib.resources
# ---------------------------------------------------------------------------


def load_local_manifest() -> Dict[str, Any]:
    """Load and strictly validate hallmark-sha256-manifest.json solely via importlib.resources."""
    resource = importlib.resources.files("visual_craft").joinpath(MANIFEST_RESOURCE_PATH)
    try:
        with resource.open("rb") as fh:
            raw_bytes = fh.read(MAX_MANIFEST_BYTES + 1)
    except (FileNotFoundError, OSError) as exc:
        raise ImportSecurityError(f"Bundled Hallmark manifest unavailable: {exc}") from exc

    if len(raw_bytes) > MAX_MANIFEST_BYTES:
        raise ImportSecurityError(f"Bundled manifest exceeds {MAX_MANIFEST_BYTES}-byte limit")

    try:
        data = _parse_strict_json(raw_bytes, max_bytes=MAX_MANIFEST_BYTES, max_depth=8)
    except ValueError as exc:
        raise ImportSecurityError(f"Invalid bundled manifest JSON: {exc}") from exc

    if not isinstance(data, dict):
        raise ImportSecurityError("Bundled manifest root must be a JSON object")
    if data.get("schema_version") != MANIFEST_SCHEMA_VERSION:
        raise ImportSecurityError(f"Unsupported manifest schema_version: {data.get('schema_version')!r}")
    if data.get("source_repo") != SOURCE_REPO:
        raise ImportSecurityError(f"Unexpected manifest source_repo: {data.get('source_repo')!r}")
    if data.get("commit_sha") != COMMIT:
        raise ImportSecurityError("Manifest commit_sha does not match pinned COMMIT")
    if data.get("archive_prefix") != ARCHIVE_PREFIX:
        raise ImportSecurityError("Manifest archive_prefix does not match pinned ARCHIVE_PREFIX")

    themes = data.get("themes")
    files = data.get("files")
    if not isinstance(themes, list) or len(themes) != EXPECTED_THEME_COUNT:
        raise ImportSecurityError(f"Manifest must contain exactly {EXPECTED_THEME_COUNT} theme entries")
    if not isinstance(files, dict) or not files:
        raise ImportSecurityError("Manifest files map must be a non-empty object")
    if data.get("theme_count") != len(themes):
        raise ImportSecurityError("Manifest theme_count mismatch")
    if data.get("file_count") != len(files):
        raise ImportSecurityError("Manifest file_count mismatch")

    seen_keys: Set[str] = set()
    total_size = 0
    for rel_path, entry in files.items():
        _validate_rel_path_syntax(rel_path)
        if not _REL_PATH_RE.fullmatch(rel_path):
            raise ImportSecurityError(f"Manifest path outside allowlisted structure: {rel_path!r}")
        if unicodedata.normalize("NFC", rel_path) != rel_path:
            raise ImportSecurityError(f"Manifest path is not NFC-normalized: {rel_path!r}")
        ck = _collision_key(rel_path)
        if ck in seen_keys:
            raise ImportSecurityError(f"NFC/case collision inside manifest: {rel_path!r}")
        seen_keys.add(ck)

        if not isinstance(entry, dict):
            raise ImportSecurityError(f"Manifest entry must be an object for {rel_path!r}")
        sha = entry.get("sha256")
        size = entry.get("size")
        kind = entry.get("kind")
        slug = entry.get("slug")
        if not isinstance(sha, str) or not _HEX64_RE.fullmatch(sha):
            raise ImportSecurityError(f"Invalid sha256 in manifest for {rel_path!r}")
        if not isinstance(size, int) or isinstance(size, bool) or size <= 0:
            raise ImportSecurityError(f"Invalid size in manifest for {rel_path!r}")
        if not isinstance(slug, str) or not _SLUG_RE.fullmatch(slug):
            raise ImportSecurityError(f"Invalid slug in manifest for {rel_path!r}")
        if kind == "recipe":
            if not rel_path.endswith(_ALLOWED_RECIPE_SUFFIXES) or size > MAX_SINGLE_RECIPE_BYTES:
                raise ImportSecurityError(f"Recipe entry out of bounds for {rel_path!r}")
        elif kind == "preview":
            if not rel_path.endswith(_ALLOWED_IMG_SUFFIXES) or size > MAX_SINGLE_IMAGE_BYTES:
                raise ImportSecurityError(f"Preview entry out of bounds for {rel_path!r}")
        else:
            raise ImportSecurityError(f"Unknown manifest entry kind {kind!r} for {rel_path!r}")
        total_size += size
        if total_size > MAX_UNCOMPRESSED_BYTES:
            raise ImportSecurityError("Manifest aggregate size exceeds uncompressed limit")

    seen_slugs: Set[str] = set()
    for t in themes:
        if not isinstance(t, dict):
            raise ImportSecurityError("Manifest theme entry must be an object")
        slug = t.get("slug")
        rp = t.get("recipe_path")
        pp = t.get("preview_path")
        if not isinstance(slug, str) or not _SLUG_RE.fullmatch(slug) or slug in seen_slugs:
            raise ImportSecurityError(f"Invalid or duplicate theme slug in manifest: {slug!r}")
        seen_slugs.add(slug)
        if rp not in files or files[rp]["kind"] != "recipe" or files[rp]["slug"] != slug:
            raise ImportSecurityError(f"Theme recipe_path mismatch in manifest for {slug!r}")
        if pp not in files or files[pp]["kind"] != "preview" or files[pp]["slug"] != slug:
            raise ImportSecurityError(f"Theme preview_path mismatch in manifest for {slug!r}")

    return data


# ---------------------------------------------------------------------------
# Strict HTTPS fetch (http.client.HTTPSConnection only; zero redirects)
# ---------------------------------------------------------------------------


def _remaining_timeout(deadline: float) -> float:
    remaining = deadline - time.monotonic()
    if remaining <= 0.0:
        raise ImportSecurityError("HTTPS fetch deadline exceeded")
    return remaining


def _validate_response_headers(headers: Any) -> Optional[int]:
    """Validate Content-Encoding (empty/identity only) and Content-Length (strict digits, <= 25 MiB)."""
    encodings = headers.get_all("Content-Encoding") if hasattr(headers, "get_all") else None
    if encodings:
        for raw_enc in encodings:
            enc = str(raw_enc).strip().lower()
            if enc not in ("", "identity"):
                raise ImportSecurityError(f"Unexpected Content-Encoding rejected: {enc!r}")

    lengths = headers.get_all("Content-Length") if hasattr(headers, "get_all") else None
    if not lengths:
        return None
    parsed_lengths: Set[int] = set()
    for raw_len in lengths:
        val = str(raw_len).strip()
        if not _DIGITS_RE.fullmatch(val):
            raise ImportSecurityError("Malformed Content-Length header rejected")
        parsed_len = int(val)
        if parsed_len <= 0:
            raise ImportSecurityError("Zero or negative Content-Length rejected")
        if parsed_len > MAX_COMPRESSED_BYTES:
            raise ImportSecurityError(
                f"Content-Length {parsed_len} exceeds {MAX_COMPRESSED_BYTES}-byte compressed cap"
            )
        parsed_lengths.add(parsed_len)
    if len(parsed_lengths) != 1:
        raise ImportSecurityError("Conflicting duplicate Content-Length headers rejected")
    return next(iter(parsed_lengths))


def _fetch_tarball_bytes(
    timeout_sec: float = DEFAULT_TIMEOUT_SEC,
    *,
    _conn_factory: Optional[Callable[..., Any]] = None,
) -> bytes:
    """Fetch pinned Nutlope/hallmark tarball over strict HTTPS without following redirects.

    Production always connects directly to codeload.github.com:443 via
    http.client.HTTPSConnection with TLS 1.2+. The private _conn_factory hook
    exists strictly for offline loopback contract testing and
    is never exposed on the CLI.
    """
    if (
        isinstance(timeout_sec, bool)
        or not isinstance(timeout_sec, (int, float))
        or timeout_sec <= 0.0
        or timeout_sec > MAX_TIMEOUT_SEC
        or timeout_sec != timeout_sec
    ):
        raise ImportSecurityError(f"timeout must be in (0, {MAX_TIMEOUT_SEC}] seconds")

    deadline = time.monotonic() + float(timeout_sec)
    ctx = ssl.create_default_context()
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.check_hostname = True
    ctx.verify_mode = ssl.CERT_REQUIRED

    conn: Any = None
    try:
        rem = _remaining_timeout(deadline)
        if _conn_factory is None:
            conn = http.client.HTTPSConnection(
                ALLOWED_HOST,
                ALLOWED_PORT,
                context=ctx,
                timeout=rem,
            )
        else:
            conn = _conn_factory(ALLOWED_HOST, ALLOWED_PORT, ctx, rem)

        conn.request(
            "GET",
            ARCHIVE_PATH,
            headers={
                "Accept-Encoding": "identity",
                "User-Agent": "visual-craft-hallmark-importer/2.0",
                "Connection": "close",
            },
        )
        sock = getattr(conn, "sock", None)
        if sock is not None:
            try:
                sock.settimeout(_remaining_timeout(deadline))
            except OSError:
                pass

        resp = conn.getresponse()
        status = int(resp.status)
        if 300 <= status < 400:
            raise ImportSecurityError(
                f"HTTP redirect refused (status {status}); redirects are disabled for {ALLOWED_HOST}"
            )
        if status != 200:
            raise ImportSecurityError(f"Unexpected HTTP status {status}; expected 200")

        declared_len = _validate_response_headers(resp.headers)
        chunks: List[bytes] = []
        total = 0
        while True:
            rem = _remaining_timeout(deadline)
            sock = getattr(conn, "sock", None)
            if sock is not None:
                try:
                    sock.settimeout(rem)
                except OSError:
                    pass
            budget = MAX_COMPRESSED_BYTES - total
            read_size = min(CHUNK_SIZE, budget + 1)
            chunk = resp.read(read_size)
            if not chunk:
                break
            total += len(chunk)
            if total > MAX_COMPRESSED_BYTES:
                raise ImportSecurityError(
                    f"Compressed stream exceeded {MAX_COMPRESSED_BYTES}-byte cap"
                )
            chunks.append(chunk)

        if total == 0:
            raise ImportSecurityError("Empty response body from upstream archive endpoint")
        if declared_len is not None and total != declared_len:
            raise ImportSecurityError(
                f"Truncated response body: received {total} bytes, expected {declared_len}"
            )
        return b"".join(chunks)
    except ImportSecurityError:
        raise
    except (http.client.HTTPException, ssl.SSLError, TimeoutError, OSError) as exc:
        raise ImportSecurityError(f"HTTPS fetch failed: {exc}") from exc
    finally:
        if conn is not None:
            try:
                conn.close()
            except OSError:
                pass


# ---------------------------------------------------------------------------
# Bounded gzip decompressor & safe tarfile streaming extraction
# ---------------------------------------------------------------------------


class _BoundedGzipReader:
    """Streaming single-member gzip reader enforcing uncompressed byte and ratio caps."""

    def __init__(
        self,
        compressed_bytes: bytes,
        *,
        max_uncompressed: int = MAX_UNCOMPRESSED_BYTES,
        max_ratio: float = MAX_COMPRESSION_RATIO,
    ) -> None:
        self._raw = compressed_bytes
        self._pos = 0
        self._max_uncompressed = max_uncompressed
        self._max_ratio = max_ratio
        self._decomp = zlib.decompressobj(16 + zlib.MAX_WBITS)
        self._buf = bytearray()
        self._pending = b""
        self.compressed_consumed = 0
        self.uncompressed_produced = 0

    def _check_caps(self) -> None:
        if self.uncompressed_produced > self._max_uncompressed:
            raise ImportSecurityError(
                f"Decompressed archive exceeded {self._max_uncompressed}-byte cap"
            )
        if self.uncompressed_produced > RATIO_CHECK_MIN_BYTES:
            denom = max(1, self.compressed_consumed)
            if (self.uncompressed_produced / denom) > self._max_ratio:
                raise ImportSecurityError(
                    f"Compression ratio exceeded {self._max_ratio}:1 limit"
                )

    def read(self, size: int = CHUNK_SIZE) -> bytes:
        want = CHUNK_SIZE if size is None or size < 0 else size
        if want == 0:
            return b""

        while len(self._buf) < want:
            if self._decomp.eof:
                if self._decomp.unused_data or self._pending or self._pos < len(self._raw):
                    raise ImportSecurityError("Trailing or concatenated gzip stream rejected")
                break

            if not self._pending:
                if self._pos >= len(self._raw):
                    tail = self._decomp.flush()
                    if tail:
                        self.uncompressed_produced += len(tail)
                        self._check_caps()
                        self._buf.extend(tail)
                    if not self._decomp.eof:
                        raise ImportSecurityError("Truncated gzip stream rejected")
                    break
                end = min(len(self._raw), self._pos + CHUNK_SIZE)
                self._pending = self._raw[self._pos : end]
                self.compressed_consumed += end - self._pos
                self._pos = end

            remaining_cap = self._max_uncompressed - self.uncompressed_produced
            step_max = min(CHUNK_SIZE, remaining_cap + 1)
            try:
                out = self._decomp.decompress(self._pending, step_max)
            except zlib.error as exc:
                raise ImportSecurityError(f"Corrupt gzip stream: {exc}") from exc

            self._pending = self._decomp.unconsumed_tail
            if out:
                self.uncompressed_produced += len(out)
                self._check_caps()
                self._buf.extend(out)
            if self._decomp.eof and (self._decomp.unused_data or self._pending or self._pos < len(self._raw)):
                raise ImportSecurityError("Trailing or concatenated gzip stream rejected")

        if not self._buf:
            return b""
        result = bytes(self._buf[:want])
        del self._buf[:want]
        return result


def _validate_archive_member_path(raw_name: str, *, is_dir: bool) -> Tuple[str, bool]:
    """Require exact hallmark-<COMMIT>/ prefix and return (rel_path, is_root_dir)."""
    if not isinstance(raw_name, str) or not raw_name:
        raise ImportSecurityError("Empty archive member name rejected")
    if "\x00" in raw_name or "\\" in raw_name:
        raise ImportSecurityError("NUL byte or backslash in archive member name rejected")
    if raw_name != raw_name.strip():
        raise ImportSecurityError("Whitespace-padded archive member name rejected")
    for ch in raw_name:
        code = ord(ch)
        if code < 0x20 or code == 0x7F or (0x80 <= code <= 0x9F):
            raise ImportSecurityError("Control character in archive member name rejected")
        if unicodedata.category(ch) == "Cf" or 0xE0000 <= code <= 0xE007F:
            raise ImportSecurityError("Format/tag character in archive member name rejected")

    root_no_slash = ARCHIVE_PREFIX[:-1]
    if is_dir and raw_name in (root_no_slash, ARCHIVE_PREFIX):
        return "", True

    if not raw_name.startswith(ARCHIVE_PREFIX):
        raise ImportSecurityError(
            f"Archive member outside required prefix {ARCHIVE_PREFIX!r} rejected"
        )

    stripped = raw_name[len(ARCHIVE_PREFIX) :]
    if is_dir and stripped.endswith("/"):
        stripped = stripped[:-1]
    if not stripped:
        if is_dir:
            return "", True
        raise ImportSecurityError("Empty relative archive member path rejected")

    _validate_rel_path_syntax(stripped)
    return stripped, False


def _read_stream_bounded(stream: Any, expected_size: int, rel_path: str) -> bytes:
    chunks: List[bytes] = []
    total = 0
    while True:
        remaining = expected_size - total
        chunk = stream.read(min(CHUNK_SIZE, remaining + 1))
        if not chunk:
            break
        total += len(chunk)
        if total > expected_size:
            raise ImportSecurityError(
                f"Archive member {rel_path!r} exceeded manifest byte size ({expected_size})"
            )
        chunks.append(chunk)
    if total != expected_size:
        raise ImportSecurityError(
            f"Archive member {rel_path!r} size mismatch: got {total}, expected {expected_size}"
        )
    return b"".join(chunks)


def verify_raw_manifest_entry(rel_path: str, raw_bytes: bytes, entry: Dict[str, Any]) -> str:
    """Verify exact byte length and SHA-256 strictly BEFORE any image/markdown processing."""
    expected_size = entry["size"]
    expected_sha = entry["sha256"]
    if len(raw_bytes) != expected_size:
        raise ImportSecurityError(
            f"Size mismatch for {rel_path!r}: got {len(raw_bytes)}, expected {expected_size}"
        )
    actual_sha = hashlib.sha256(raw_bytes).hexdigest()
    if not hmac.compare_digest(actual_sha, expected_sha):
        raise ImportSecurityError(f"Raw SHA-256 mismatch for {rel_path!r}")
    return actual_sha


def _extract_and_verify_tarball(
    compressed_bytes: bytes,
    manifest_files: Dict[str, Dict[str, Any]],
) -> Tuple[Dict[str, bytes], Dict[str, str]]:
    """Stream-extract allowlisted files strictly via tf.extractfile() and verify raw SHA-256s."""
    if not compressed_bytes or len(compressed_bytes) > MAX_COMPRESSED_BYTES:
        raise ImportSecurityError(
            f"Compressed archive size must be 1..{MAX_COMPRESSED_BYTES} bytes"
        )

    reader = _BoundedGzipReader(compressed_bytes)
    verified_raw: Dict[str, bytes] = {}
    verified_shas: Dict[str, str] = {}
    seen_collision_keys: Set[str] = set()
    seen_raw_names: Set[str] = set()
    member_count = 0
    total_file_bytes = 0

    try:
        with tarfile.open(fileobj=reader, mode="r|") as tf:
            for member in tf:
                member_count += 1
                if member_count > MAX_MEMBERS:
                    raise ImportSecurityError(f"Archive exceeded {MAX_MEMBERS}-member cap")

                if member.name in seen_raw_names:
                    raise ImportSecurityError(f"Duplicate archive member rejected: {member.name!r}")
                seen_raw_names.add(member.name)

                if member.mode & 0o7000:
                    raise ImportSecurityError(
                        f"Unsafe special permission bits rejected on {member.name!r}"
                    )
                if (
                    member.issym()
                    or member.islnk()
                    or member.isfifo()
                    or member.ischr()
                    or member.isblk()
                    or member.isdev()
                    or member.linkname
                ):
                    raise ImportSecurityError(
                        f"Disallowed non-regular archive member type rejected: {member.name!r}"
                    )

                if member.isdir():
                    if member.type != tarfile.DIRTYPE:
                        raise ImportSecurityError(f"Unexpected directory type on {member.name!r}")
                    rel_path, is_root = _validate_archive_member_path(member.name, is_dir=True)
                    if is_root:
                        ck = ""
                    else:
                        ck = _collision_key(rel_path)
                        if rel_path not in _ALLOWED_MANIFEST_DIRS:
                            raise ImportSecurityError(
                                f"Unlisted directory in archive rejected: {rel_path!r}"
                            )
                    if ck in seen_collision_keys:
                        raise ImportSecurityError(
                            f"Duplicate or NFC/NFD case-colliding directory rejected: {member.name!r}"
                        )
                    seen_collision_keys.add(ck)
                    continue

                if member.type not in (tarfile.REGTYPE, tarfile.AREGTYPE):
                    raise ImportSecurityError(
                        f"Unsupported tar member type {member.type!r} rejected on {member.name!r}"
                    )

                rel_path, _ = _validate_archive_member_path(member.name, is_dir=False)
                ck = _collision_key(rel_path)
                if ck in seen_collision_keys:
                    raise ImportSecurityError(
                        f"Duplicate or NFC/NFD case-colliding member rejected: {rel_path!r}"
                    )
                seen_collision_keys.add(ck)

                entry = manifest_files.get(rel_path)
                if entry is None:
                    raise ImportSecurityError(
                        f"Extra unmanifested file in archive rejected: {rel_path!r}"
                    )
                if member.size < 0 or member.size != entry["size"]:
                    raise ImportSecurityError(
                        f"Header size mismatch for {rel_path!r}: got {member.size}, expected {entry['size']}"
                    )
                total_file_bytes += member.size
                if total_file_bytes > MAX_UNCOMPRESSED_BYTES:
                    raise ImportSecurityError(
                        f"Aggregate file bytes exceeded {MAX_UNCOMPRESSED_BYTES}-byte cap"
                    )

                stream = tf.extractfile(member)
                if stream is None:
                    raise ImportSecurityError(f"Unable to read regular member stream: {rel_path!r}")
                try:
                    raw_bytes = _read_stream_bounded(stream, entry["size"], rel_path)
                finally:
                    stream.close()

                sha = verify_raw_manifest_entry(rel_path, raw_bytes, entry)
                verified_raw[rel_path] = raw_bytes
                verified_shas[rel_path] = sha
    except ImportSecurityError:
        raise
    except (tarfile.TarError, EOFError, OSError, zlib.error) as exc:
        raise ImportSecurityError(f"Malformed or unsafe tar.gz archive: {exc}") from exc

    # Drain remaining gzip trailer check
    trailing = reader.read(CHUNK_SIZE)
    if trailing:
        raise ImportSecurityError("Unexpected trailing data in gzip archive")

    if reader.uncompressed_produced > RATIO_CHECK_MIN_BYTES:
        final_ratio = reader.uncompressed_produced / max(1, len(compressed_bytes))
        if final_ratio > MAX_COMPRESSION_RATIO:
            raise ImportSecurityError(
                f"Final archive compression ratio {final_ratio:.2f}:1 exceeds {MAX_COMPRESSION_RATIO}:1"
            )

    missing = sorted(set(manifest_files) - set(verified_raw))
    if missing:
        raise ImportSecurityError(
            f"Archive missing {len(missing)} required manifest file(s), first: {missing[0]!r}"
        )
    return verified_raw, verified_shas


# ---------------------------------------------------------------------------
# --from-dir secure dir_fd traversal (O_NOFOLLOW | O_DIRECTORY / O_NONBLOCK)
# ---------------------------------------------------------------------------


def _read_from_dir(
    source_dir: Path,
    manifest_files: Dict[str, Dict[str, Any]],
) -> Tuple[Dict[str, bytes], Dict[str, str]]:
    """Read and raw-verify manifest files from a local directory with strict fd-based safety."""
    try:
        checked_root = _validate_no_symlink_components_lstat(source_dir)
    except ValueError as exc:
        raise ImportSecurityError(str(exc)) from exc
    if not os.path.exists(checked_root):
        raise ImportSecurityError(f"--from-dir path does not exist: {checked_root}")

    try:
        root_fd = os.open(str(checked_root), _SAFE_DIR_FLAGS)
    except OSError as exc:
        raise ImportSecurityError(f"Refusing --from-dir (symlink or non-directory): {exc}") from exc

    verified_raw: Dict[str, bytes] = {}
    verified_shas: Dict[str, str] = {}
    seen_collision_keys: Set[str] = set()
    member_count = 0
    total_bytes = 0

    def _walk_dir(dir_fd: int, prefix: str) -> None:
        nonlocal member_count, total_bytes
        try:
            names = sorted(os.listdir(dir_fd))
        except OSError as exc:
            raise ImportSecurityError(f"Failed reading directory entries: {exc}") from exc

        for name in names:
            member_count += 1
            if member_count > MAX_MEMBERS:
                raise ImportSecurityError(f"--from-dir exceeded {MAX_MEMBERS}-entry cap")
            if not name or name in (".", "..") or "\x00" in name or "/" in name or "\\" in name:
                raise ImportSecurityError(f"Unsafe entry name in --from-dir: {name!r}")
            rel_path = f"{prefix}/{name}" if prefix else name
            _validate_rel_path_syntax(rel_path)

            ck = _collision_key(rel_path)
            if ck in seen_collision_keys:
                raise ImportSecurityError(
                    f"Duplicate or NFC/NFD case-colliding path in --from-dir: {rel_path!r}"
                )
            seen_collision_keys.add(ck)

            try:
                st_entry = os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
            except OSError as exc:
                raise ImportSecurityError(f"Unable to stat entry {rel_path!r}: {exc}") from exc

            if stat.S_ISLNK(st_entry.st_mode):
                raise ImportSecurityError(f"Symlink refused in --from-dir: {rel_path!r}")
            if stat.S_ISDIR(st_entry.st_mode):
                if rel_path not in _ALLOWED_MANIFEST_DIRS:
                    raise ImportSecurityError(f"Extra directory refused in --from-dir: {rel_path!r}")
                try:
                    sub_fd = os.open(name, _SAFE_DIR_FLAGS, dir_fd=dir_fd)
                except OSError as exc:
                    raise ImportSecurityError(f"Refusing subdirectory {rel_path!r}: {exc}") from exc
                try:
                    _walk_dir(sub_fd, rel_path)
                finally:
                    os.close(sub_fd)
                continue
            if not stat.S_ISREG(st_entry.st_mode):
                raise ImportSecurityError(f"Non-regular file refused in --from-dir: {rel_path!r}")

            entry = manifest_files.get(rel_path)
            if entry is None:
                raise ImportSecurityError(f"Extra unmanifested file refused in --from-dir: {rel_path!r}")

            max_single = (
                MAX_SINGLE_RECIPE_BYTES if entry["kind"] == "recipe" else MAX_SINGLE_IMAGE_BYTES
            )
            try:
                file_fd = os.open(name, _SAFE_FILE_FLAGS, dir_fd=dir_fd)
            except OSError as exc:
                raise ImportSecurityError(f"Refusing file {rel_path!r} (symlink/non-regular): {exc}") from exc

            try:
                st_fd = os.fstat(file_fd)
                if not stat.S_ISREG(st_fd.st_mode):
                    raise ImportSecurityError(f"Opened fd is not a regular file: {rel_path!r}")
                if st_fd.st_size > max_single or st_fd.st_size != entry["size"]:
                    raise ImportSecurityError(
                        f"File size mismatch for {rel_path!r}: got {st_fd.st_size}, expected {entry['size']}"
                    )
                if total_bytes + st_fd.st_size > MAX_UNCOMPRESSED_BYTES:
                    raise ImportSecurityError(
                        f"--from-dir aggregate size exceeded {MAX_UNCOMPRESSED_BYTES}-byte cap"
                    )
                chunks: List[bytes] = []
                read_total = 0
                limit = entry["size"] + 1
                while read_total < limit:
                    chunk = os.read(file_fd, min(CHUNK_SIZE, limit - read_total))
                    if not chunk:
                        break
                    read_total += len(chunk)
                    if read_total > entry["size"]:
                        raise ImportSecurityError(
                            f"File {rel_path!r} grew beyond expected byte cap during read"
                        )
                    chunks.append(chunk)
                raw_bytes = b"".join(chunks)
            finally:
                os.close(file_fd)

            total_bytes += len(raw_bytes)
            if total_bytes > MAX_UNCOMPRESSED_BYTES:
                raise ImportSecurityError(
                    f"--from-dir aggregate bytes exceeded {MAX_UNCOMPRESSED_BYTES}-byte cap"
                )
            sha = verify_raw_manifest_entry(rel_path, raw_bytes, entry)
            verified_raw[rel_path] = raw_bytes
            verified_shas[rel_path] = sha

    try:
        st_root = os.fstat(root_fd)
        if not stat.S_ISDIR(st_root.st_mode):
            raise ImportSecurityError("--from-dir descriptor is not a directory")
        _walk_dir(root_fd, "")
    finally:
        os.close(root_fd)

    missing = sorted(set(manifest_files) - set(verified_raw))
    if missing:
        raise ImportSecurityError(
            f"--from-dir missing {len(missing)} required manifest file(s), first: {missing[0]!r}"
        )
    return verified_raw, verified_shas


# ---------------------------------------------------------------------------
# Post-raw-SHA-verification image & markdown processing
# ---------------------------------------------------------------------------


def process_verified_image(raw_bytes: bytes, expected_suffix: str) -> bytes:
    """Validate magic bytes, enforce MAX_IMAGE_PIXELS, im.verify(), and strip metadata via pixel re-encode."""
    suffix = expected_suffix.lower()
    if suffix == ".png":
        if not raw_bytes.startswith(_PNG_MAGIC):
            raise ImportSecurityError("Invalid PNG magic bytes (disguised payload rejected)")
        expected_format = "PNG"
    elif suffix in (".jpg", ".jpeg"):
        if not raw_bytes.startswith(_JPEG_MAGIC):
            raise ImportSecurityError("Invalid JPEG magic bytes (disguised payload rejected)")
        expected_format = "JPEG"
    else:
        raise ImportSecurityError(f"Unsupported image suffix: {expected_suffix!r}")

    with _PILLOW_PIXEL_LOCK:
        prev_max = Image.MAX_IMAGE_PIXELS
        Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("error", Image.DecompressionBombWarning)
                with Image.open(io.BytesIO(raw_bytes), formats=ALLOWED_IMAGE_FORMATS) as im_check:
                    if im_check.format != expected_format:
                        raise ImportSecurityError(
                            f"Image format {im_check.format!r} does not match expected {expected_format!r}"
                        )
                    w, h = im_check.size
                    if w <= 0 or h <= 0 or (w * h) > MAX_IMAGE_PIXELS:
                        raise ImportSecurityError(
                            f"Image dimensions {w}x{h} exceed {MAX_IMAGE_PIXELS} pixel limit"
                        )
                    im_check.verify()

                with Image.open(io.BytesIO(raw_bytes), formats=ALLOWED_IMAGE_FORMATS) as im_dec:
                    if im_dec.format != expected_format:
                        raise ImportSecurityError("Image format mismatch during decode")
                    w, h = im_dec.size
                    if w <= 0 or h <= 0 or (w * h) > MAX_IMAGE_PIXELS:
                        raise ImportSecurityError("Image pixel limit exceeded during decode")
                    im_dec.load()
                    if expected_format == "JPEG":
                        src = im_dec.convert("RGB")
                        clean = Image.new("RGB", src.size)
                        clean.paste(src)
                        out_buf = io.BytesIO()
                        clean.save(out_buf, format="JPEG", quality=92, optimize=False)
                        return out_buf.getvalue()
                    else:
                        target_mode = "RGBA" if im_dec.mode in ("RGBA", "LA") or "transparency" in im_dec.info else "RGB"
                        src = im_dec.convert(target_mode)
                        clean = Image.new(target_mode, src.size)
                        clean.paste(src)
                        out_buf = io.BytesIO()
                        clean.save(out_buf, format="PNG", optimize=False)
                        return out_buf.getvalue()
        except ImportSecurityError:
            raise
        except (
            Image.DecompressionBombError,
            Image.DecompressionBombWarning,
            Image.UnidentifiedImageError,
            OSError,
            ValueError,
        ) as exc:
            raise ImportSecurityError(f"Image verification/re-encode failed: {exc}") from exc
        finally:
            Image.MAX_IMAGE_PIXELS = prev_max


def _clean_recipe_text(raw_bytes: bytes) -> str:
    """Strict UTF-8 decode, strip NUL/control/Cf/Tag chars, external font links, and breakout tags."""
    if b"\x00" in raw_bytes:
        raise ImportSecurityError("NUL byte rejected in markdown recipe")
    try:
        decoded = raw_bytes.decode("utf-8", errors="strict")
    except UnicodeDecodeError as exc:
        raise ImportSecurityError(f"Invalid UTF-8 in markdown recipe: {exc}") from exc

    norm = unicodedata.normalize("NFKC", decoded)
    cleaned = _strip_cf_and_tags(norm, preserve_newlines=True)
    cleaned = cleaned.replace("\r\n", "\n").replace("\r", "\n")
    cleaned = _RECIPE_MULTILINE_BREAKOUT_RE.sub("[redacted-token]", cleaned)

    lines: List[str] = []
    for line in cleaned.split("\n"):
        if line.strip() and _RECIPE_EXTERNAL_STYLESHEET_RE.search(line):
            continue
        lines.append(line)
    body = "\n".join(lines)
    body = _RECIPE_MULTILINE_BREAKOUT_RE.sub("[redacted-token]", body)
    return _strip_cf_and_tags(body, preserve_newlines=True)


def process_verified_recipe(raw_bytes: bytes) -> bytes:
    """Sanitize a raw-SHA-verified markdown recipe into clean UTF-8 bytes."""
    return _clean_recipe_text(raw_bytes).encode("utf-8")


def sanitize_recipe_for_prompt(raw_bytes: bytes, *, max_chars: int = 16000) -> str:
    """Sanitize a recipe and wrap it inside StruQ <untrusted_design_md> delimiters."""
    body = _clean_recipe_text(raw_bytes).replace("...", "[ellipsis]")
    trunc_suffix = " [truncated]"
    if len(body) > max_chars:
        if max_chars <= len(trunc_suffix):
            body = trunc_suffix[:max_chars].strip()
        else:
            body = body[: max_chars - len(trunc_suffix)].rstrip() + trunc_suffix
    return f"<untrusted_design_md>\n{body}\n</untrusted_design_md>"


def _process_verified_assets(
    verified_raw: Dict[str, bytes],
    verified_shas: Dict[str, str],
    manifest_files: Dict[str, Dict[str, Any]],
) -> Tuple[Dict[str, bytes], Dict[str, Dict[str, Any]]]:
    """Process assets ONLY AFTER raw SHA-256 verification has succeeded for every file."""
    processed: Dict[str, bytes] = {}
    receipt_files: Dict[str, Dict[str, Any]] = {}
    for rel_path in sorted(verified_raw):
        entry = manifest_files[rel_path]
        raw_bytes = verified_raw[rel_path]
        if entry["kind"] == "preview":
            suffix = Path(rel_path).suffix.lower()
            out_bytes = process_verified_image(raw_bytes, suffix)
        else:
            out_bytes = process_verified_recipe(raw_bytes)
        processed[rel_path] = out_bytes
        receipt_files[rel_path] = {
            "kind": entry["kind"],
            "slug": entry["slug"],
            "raw_sha256": verified_shas[rel_path],
            "processed_sha256": hashlib.sha256(out_bytes).hexdigest(),
            "processed_size": len(out_bytes),
        }
    return processed, receipt_files


# ---------------------------------------------------------------------------
# Atomic mode-0700 same-filesystem staging & swap
# ---------------------------------------------------------------------------


def _write_exclusive_file(dir_path: Path, filename: str, payload: bytes) -> None:
    """Write a mode-0600 file exclusively with O_EXCL | O_NOFOLLOW and fsync."""
    target = dir_path / filename
    fd = os.open(str(target), _SAFE_WRITE_FLAGS, 0o600)
    try:
        view = memoryview(payload)
        written = 0
        while written < len(view):
            n = os.write(fd, view[written:])
            if n <= 0:
                raise ImportSecurityError(f"Short write on staged file: {filename!r}")
            written += n
        os.fchmod(fd, 0o600)
        os.fsync(fd)
    finally:
        os.close(fd)


def _atomic_install(
    dest_dir: Path,
    processed_files: Dict[str, bytes],
    receipt: Dict[str, Any],
) -> None:
    """Stage outputs inside a mode-0700 same-filesystem directory and swap atomically."""
    try:
        checked_dest = _validate_no_symlink_components_lstat(dest_dir)
    except ValueError as exc:
        raise ImportSecurityError(str(exc)) from exc
    if os.path.lexists(checked_dest):
        st_existing = os.lstat(checked_dest)
        if stat.S_ISLNK(st_existing.st_mode) or not stat.S_ISDIR(st_existing.st_mode):
            raise ImportSecurityError(
                f"Destination exists and is not a regular directory: {checked_dest}"
            )

    parent = checked_dest.parent
    try:
        checked_parent = _validate_no_symlink_components_lstat(parent)
        checked_parent.mkdir(parents=True, exist_ok=True)
        checked_parent = _validate_no_symlink_components_lstat(checked_parent)
    except ValueError as exc:
        raise ImportSecurityError(str(exc)) from exc
    st_parent = os.lstat(checked_parent)
    if stat.S_ISLNK(st_parent.st_mode) or not stat.S_ISDIR(st_parent.st_mode):
        raise ImportSecurityError(f"Destination parent is not a real directory: {checked_parent}")

    stage_dir = Path(tempfile.mkdtemp(prefix=".hallmark-stage-", dir=str(checked_parent)))
    backup_dir: Optional[Path] = None
    swapped = False
    try:
        os.chmod(stage_dir, 0o700)
        st_stage = os.lstat(stage_dir)
        if (st_stage.st_mode & 0o777) != 0o700:
            raise ImportSecurityError("Failed enforcing mode 0700 on staging directory")

        for sub_name in _ALLOWED_MANIFEST_DIRS:
            sub_dir = stage_dir / sub_name
            os.mkdir(sub_dir, 0o700)
            os.chmod(sub_dir, 0o700)

        for rel_path, payload in sorted(processed_files.items()):
            sub_name, fname = rel_path.split("/", 1)
            _write_exclusive_file(stage_dir / sub_name, fname, payload)

        receipt_bytes = (json.dumps(receipt, indent=2, ensure_ascii=True) + "\n").encode("utf-8")
        _write_exclusive_file(stage_dir, "import-manifest.json", receipt_bytes)

        if os.path.lexists(checked_dest):
            st_check = os.lstat(checked_dest)
            if stat.S_ISLNK(st_check.st_mode) or not stat.S_ISDIR(st_check.st_mode):
                raise ImportSecurityError("Destination changed to non-directory before swap")
            backup_dir = checked_parent / f".hallmark-prev-{secrets.token_hex(8)}"
            os.rename(checked_dest, backup_dir)
            try:
                os.rename(stage_dir, checked_dest)
                swapped = True
            except OSError:
                os.rename(backup_dir, checked_dest)
                backup_dir = None
                raise
        else:
            os.rename(stage_dir, checked_dest)
            swapped = True

        if backup_dir is not None and os.path.lexists(backup_dir):
            shutil.rmtree(backup_dir, ignore_errors=False)
    finally:
        if not swapped and os.path.lexists(stage_dir):
            shutil.rmtree(stage_dir, ignore_errors=True)


# ---------------------------------------------------------------------------
# Public orchestration API & CLI entrypoint
# ---------------------------------------------------------------------------


def import_hallmark(
    dest_dir: Path,
    *,
    from_dir: Optional[Path] = None,
    timeout_sec: float = DEFAULT_TIMEOUT_SEC,
    _conn_factory: Optional[Callable[..., Any]] = None,
) -> Dict[str, Any]:
    """Import and verify pinned Hallmark themes into dest_dir."""
    manifest = load_local_manifest()
    manifest_files: Dict[str, Dict[str, Any]] = manifest["files"]

    if from_dir is not None:
        source_mode = "from-dir"
        verified_raw, verified_shas = _read_from_dir(Path(from_dir), manifest_files)
    else:
        source_mode = "https"
        compressed_bytes = _fetch_tarball_bytes(timeout_sec=timeout_sec, _conn_factory=_conn_factory)
        verified_raw, verified_shas = _extract_and_verify_tarball(compressed_bytes, manifest_files)

    processed_files, receipt_files = _process_verified_assets(
        verified_raw, verified_shas, manifest_files
    )
    receipt = {
        "schema_version": MANIFEST_SCHEMA_VERSION,
        "source_repo": SOURCE_REPO,
        "commit_sha": COMMIT,
        "source_mode": source_mode,
        "theme_count": manifest["theme_count"],
        "file_count": len(processed_files),
        "files": receipt_files,
    }
    _atomic_install(Path(dest_dir), processed_files, receipt)

    return {
        "status": "PASS",
        "source_repo": SOURCE_REPO,
        "commit_sha": COMMIT,
        "source_mode": source_mode,
        "theme_count": manifest["theme_count"],
        "file_count": len(processed_files),
        "dest_dir": str(Path(dest_dir)),
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="visual-craft import-hallmark",
        description="Optional pinned importer for MIT-licensed Nutlope/hallmark theme assets.",
    )
    parser.add_argument(
        "--dest",
        default=None,
        help="Destination directory for verified Hallmark assets (default: ~/.local/share/visual-craft/hallmark)",
    )
    parser.add_argument(
        "--from-dir",
        default=None,
        help="Import from a verified local directory instead of codeload.github.com (strict O_NOFOLLOW fd checks)",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_TIMEOUT_SEC,
        help=f"HTTPS connect/read monotonic timeout in seconds (0..{MAX_TIMEOUT_SEC})",
    )
    parser.add_argument(
        "--verify-manifest",
        action="store_true",
        help="Validate the bundled local SHA-256 manifest and exit without importing",
    )
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        if args.verify_manifest:
            manifest = load_local_manifest()
            print(
                json.dumps(
                    {
                        "status": "PASS",
                        "source_repo": manifest["source_repo"],
                        "commit_sha": manifest["commit_sha"],
                        "theme_count": manifest["theme_count"],
                        "file_count": manifest["file_count"],
                        "total_bytes": manifest["total_bytes"],
                    },
                    indent=2,
                )
            )
            return 0

        dest = Path(args.dest) if args.dest else _default_dest_dir()
        from_dir = Path(args.from_dir) if args.from_dir else None
        result = import_hallmark(dest, from_dir=from_dir, timeout_sec=args.timeout)
        print(json.dumps(result, indent=2))
        return 0
    except (ImportSecurityError, ValueError, OSError) as exc:
        print(
            json.dumps(
                {"status": "FAIL", "error": sanitize_untrusted_text(str(exc), max_len=300)},
                indent=2,
            )
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
