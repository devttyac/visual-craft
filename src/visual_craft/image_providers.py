#!/usr/bin/env python3
"""Pluggable raster image providers for Visual Craft.

Providers:
  - gemini: Direct Google Gemini Interactions API via GEMINI_API_KEY env var.
  - http-proxy: Loopback-only local HTTP proxy (e.g., corporate or personal key proxy).
  - mock: Deterministic local image generator for offline CI and testing.

All network providers bypass ambient HTTP proxy environment variables, refuse
HTTP 3xx redirects, enforce strict size/magic-byte validation, and never log
API keys or raw upstream response bodies.
"""

from __future__ import annotations

import abc
import argparse
import base64
import binascii
import hashlib
import io
import json
import os
import stat
import sys
import tempfile
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from PIL import Image, ImageDraw

from visual_craft import vc_common

GEMINI_INTERACTIONS_URL = "https://generativelanguage.googleapis.com/v1beta/interactions"
DEFAULT_GEMINI_MODEL = "gemini-nano-banana-2.1"
GEMINI_API_REVISION = "2026-05-20"
MAX_PROMPT_CHARS = 4000
MAX_RESPONSE_JSON_BYTES = 20 * 1024 * 1024
MAX_DECODED_IMAGE_BYTES = 14 * 1024 * 1024
ALLOWED_ASPECT_RATIOS = ("1:1", "3:4", "4:3", "9:16", "16:9")
ALLOWED_IMAGE_SIZES = ("1K", "2K")
MIME_TO_SUFFIXES: Dict[str, Tuple[str, ...]] = {
    "image/png": (".png",),
    "image/jpeg": (".jpg", ".jpeg"),
    "image/webp": (".webp",),
}
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "localhost"})
ASPECT_DIMENSIONS: Dict[Tuple[str, str], Tuple[int, int]] = {
    ("1:1", "1K"): (1024, 1024),
    ("3:4", "1K"): (768, 1024),
    ("4:3", "1K"): (1024, 768),
    ("9:16", "1K"): (576, 1024),
    ("16:9", "1K"): (1024, 576),
    ("1:1", "2K"): (1536, 1536),
    ("3:4", "2K"): (1152, 1536),
    ("4:3", "2K"): (1536, 1152),
    ("9:16", "2K"): (864, 1536),
    ("16:9", "2K"): (1536, 864),
}


def _fail_json(message: str, code: str = "client-error") -> int:
    safe_msg = vc_common.sanitize_untrusted_text(message, max_len=300)
    sys.stdout.write(json.dumps({"status": "FAIL", "code": code, "error": safe_msg}, indent=2) + "\n")
    return 1


def verify_magic_bytes(img_bytes: bytes, mime_type: str) -> bool:
    """Verify binary header matches the declared raster image MIME type."""
    if mime_type == "image/png":
        return img_bytes.startswith(b"\x89PNG\r\n\x1a\n")
    if mime_type == "image/jpeg":
        return img_bytes.startswith(b"\xff\xd8\xff")
    if mime_type == "image/webp":
        return len(img_bytes) >= 12 and img_bytes[:4] == b"RIFF" and img_bytes[8:12] == b"WEBP"
    return False


def extract_image_block(payload: Dict[str, Any]) -> Tuple[str, Optional[str]]:
    """Extract base64 image data and optional mime_type from an Interactions response."""
    out_img = payload.get("output_image")
    if isinstance(out_img, dict) and isinstance(out_img.get("data"), str):
        mt = out_img.get("mime_type")
        return out_img["data"], mt if isinstance(mt, str) else None

    outputs = payload.get("outputs")
    if isinstance(outputs, list):
        for item in reversed(outputs):
            if isinstance(item, dict) and item.get("type") == "image" and isinstance(item.get("data"), str):
                mt = item.get("mime_type")
                return item["data"], mt if isinstance(mt, str) else None

    steps = payload.get("steps")
    if isinstance(steps, list):
        for step in reversed(steps[:32]):
            if not isinstance(step, dict) or step.get("type") != "model_output":
                continue
            content = step.get("content")
            if not isinstance(content, list):
                continue
            for part in reversed(content[:32]):
                if isinstance(part, dict) and part.get("type") == "image" and isinstance(part.get("data"), str):
                    mt = part.get("mime_type")
                    if mt is not None and not isinstance(mt, str):
                        raise ValueError("Invalid mime_type in image output part")
                    return part["data"], mt

    raise ValueError("Missing generated image data block in provider response")


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Fail closed on all HTTP 3xx redirects so prompts and keys never leave target host."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def validate_prompt(prompt: str) -> str:
    """Enforce bounded prompt length and reject NUL, control, Cf, and surrogate chars."""
    if not isinstance(prompt, str) or not prompt.strip():
        raise ValueError("Prompt must be a non-empty string")
    if len(prompt) > MAX_PROMPT_CHARS:
        raise ValueError(f"Prompt exceeds {MAX_PROMPT_CHARS} character limit")
    for ch in prompt:
        code = ord(ch)
        if (
            code == 0
            or (code < 32 and ch not in ("\n", "\t"))
            or code == 127
            or (0x80 <= code <= 0x9F)
            or code in (0x2028, 0x2029)
            or (0xD800 <= code <= 0xDFFF)
            or unicodedata.category(ch) == "Cf"
        ):
            raise ValueError("Prompt contains forbidden control character")
    return prompt


def validate_loopback_proxy_url(url: str) -> str:
    """Strictly allow only loopback http:// URLs without userinfo, fragments, or whitespace."""
    raw = (url or "").strip()
    if not raw or raw.startswith("-") or any(c.isspace() for c in raw):
        raise ValueError("Invalid proxy URL format")
    parsed = urllib.parse.urlsplit(raw)
    if parsed.scheme.lower() != "http":
        raise ValueError(f"http-proxy provider requires http:// loopback URL, got {parsed.scheme!r}")
    if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
        raise ValueError("Proxy URL userinfo refused")
    if parsed.fragment:
        raise ValueError("Proxy URL fragment refused")
    host = (parsed.hostname or "").strip().lower()
    if host not in LOOPBACK_HOSTS:
        raise ValueError(f"Non-loopback proxy host refused: {host!r}")
    if parsed.port is None or not (1 <= parsed.port <= 65535):
        raise ValueError("Proxy URL must specify a valid port (1..65535)")
    return raw


def _atomic_write_image(target: Path, data: bytes) -> None:
    tmp_path: Optional[Path] = None
    fd = -1
    try:
        fd, raw_tmp = tempfile.mkstemp(dir=str(target.parent), prefix=".vc_img_", suffix=".tmp")
        tmp_path = Path(raw_tmp)
        with os.fdopen(fd, "wb") as fh:
            fd = -1
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp_path, 0o644)
        os.replace(tmp_path, target)
        tmp_path = None
    finally:
        if fd >= 0:
            try:
                os.close(fd)
            except OSError:
                pass
        if tmp_path is not None and tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


def _decode_and_verify(payload: Dict[str, Any], requested_mime: str) -> bytes:
    b64_data, resp_mime = extract_image_block(payload)
    if resp_mime is not None and resp_mime != requested_mime:
        raise ValueError(f"Response mime_type {resp_mime} does not match requested {requested_mime}")
    try:
        img_bytes = base64.b64decode(b64_data, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError("Invalid base64 image data") from exc
    if len(img_bytes) == 0 or len(img_bytes) > MAX_DECODED_IMAGE_BYTES:
        raise ValueError(f"Decoded image size out of bounds (1..{MAX_DECODED_IMAGE_BYTES} bytes)")
    if not verify_magic_bytes(img_bytes, requested_mime):
        raise ValueError(f"Decoded image magic bytes do not match {requested_mime}")
    return img_bytes


class ImageProvider(abc.ABC):
    """Abstract interface for pluggable raster image generation backends."""

    name: str

    @abc.abstractmethod
    def generate(
        self,
        *,
        prompt: str,
        aspect_ratio: str,
        image_size: str,
        mime_type: str,
        timeout: int,
    ) -> bytes:
        """Return verified raw image bytes matching mime_type."""


ALLOWED_GEMINI_HOSTS = frozenset({"generativelanguage.googleapis.com"})


class GeminiDirectProvider(ImageProvider):
    """Direct Google Gemini Interactions API provider using GEMINI_API_KEY.

    For untrusted multi-agent environments, prefer HttpProxyProvider so provider
    API keys are never placed in the agent process environment.
    """

    name = "gemini"

    def __init__(
        self,
        *,
        model: Optional[str] = None,
        endpoint: str = GEMINI_INTERACTIONS_URL,
        allow_custom_endpoint: bool = False,
    ) -> None:
        self.model = (model or os.environ.get("VISUAL_CRAFT_GEMINI_MODEL", "") or DEFAULT_GEMINI_MODEL).strip()
        validated = vc_common.validate_public_https_url(endpoint)
        host = (urllib.parse.urlsplit(validated).hostname or "").strip().lower()
        if not allow_custom_endpoint and host not in ALLOWED_GEMINI_HOSTS:
            raise ValueError(f"Disallowed Gemini API host: {host!r}")
        self.endpoint = validated

    def generate(
        self,
        *,
        prompt: str,
        aspect_ratio: str,
        image_size: str,
        mime_type: str,
        timeout: int,
    ) -> bytes:
        api_key = os.environ.get("GEMINI_API_KEY", "").strip()
        if not api_key:
            raise RuntimeError("GEMINI_API_KEY environment variable is not set")

        req_body = json.dumps(
            {
                "model": self.model,
                "input": prompt,
                "response_format": {
                    "type": "image",
                    "mime_type": mime_type,
                    "aspect_ratio": aspect_ratio,
                    "image_size": image_size,
                },
            },
            separators=(",", ":"),
        ).encode("utf-8")

        req = urllib.request.Request(
            self.endpoint,
            data=req_body,
            headers={
                "Content-Type": "application/json",
                "x-goog-api-key": api_key,
                "Api-Revision": GEMINI_API_REVISION,
            },
            method="POST",
        )
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirectHandler())
        try:
            with opener.open(req, timeout=timeout) as resp:
                status = getattr(resp, "status", 200)
                if status != 200:
                    raise RuntimeError(f"Gemini API returned HTTP {status}")
                raw_json = resp.read(MAX_RESPONSE_JSON_BYTES + 1)
        except urllib.error.HTTPError as exc:
            raise RuntimeError(f"Gemini API HTTP {exc.code}") from None
        except (urllib.error.URLError, OSError) as exc:
            raise RuntimeError(f"Gemini API connection error: {type(exc).__name__}") from None

        if len(raw_json) > MAX_RESPONSE_JSON_BYTES:
            raise ValueError("Gemini API response exceeds 20 MiB cap")
        try:
            payload = json.loads(raw_json.decode("utf-8"))
        except (UnicodeDecodeError, ValueError, RecursionError) as exc:
            raise ValueError("Invalid JSON response from Gemini API") from exc
        if not isinstance(payload, dict):
            raise ValueError("Unexpected non-object JSON response from Gemini API")
        return _decode_and_verify(payload, mime_type)


class HttpProxyProvider(ImageProvider):
    """Loopback-only HTTP proxy provider for zero-agent-key-exposure deployments.

    Note: ``localhost`` relies on OS host resolution (``/etc/hosts``); prefer
    numeric loopback literals (``127.0.0.1`` or ``::1``) in hardened setups.
    """

    name = "http-proxy"

    def __init__(self, *, proxy_url: Optional[str] = None) -> None:
        raw_url = (proxy_url or os.environ.get("VISUAL_CRAFT_IMAGE_PROXY_URL", "")).strip()
        if not raw_url:
            raise ValueError(
                "http-proxy provider requires --proxy-url or VISUAL_CRAFT_IMAGE_PROXY_URL"
            )
        self.proxy_url = validate_loopback_proxy_url(raw_url)

    def generate(
        self,
        *,
        prompt: str,
        aspect_ratio: str,
        image_size: str,
        mime_type: str,
        timeout: int,
    ) -> bytes:
        req_body = json.dumps(
            {
                "prompt": prompt,
                "aspect_ratio": aspect_ratio,
                "image_size": image_size,
                "mime_type": mime_type,
            },
            separators=(",", ":"),
        ).encode("utf-8")

        req = urllib.request.Request(
            self.proxy_url,
            data=req_body,
            headers={
                "Content-Type": "application/json",
                "X-Timeout": str(timeout),
            },
            method="POST",
        )
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirectHandler())
        try:
            with opener.open(req, timeout=timeout) as resp:
                status = getattr(resp, "status", 200)
                if status != 200:
                    raise RuntimeError(f"Proxy returned HTTP {status}")
                raw_json = resp.read(MAX_RESPONSE_JSON_BYTES + 1)
        except urllib.error.HTTPError as exc:
            raise RuntimeError(f"Proxy HTTP {exc.code}") from None
        except (urllib.error.URLError, OSError) as exc:
            raise RuntimeError(f"Proxy connection error: {type(exc).__name__}") from None

        if len(raw_json) > MAX_RESPONSE_JSON_BYTES:
            raise ValueError("Proxy response exceeds 20 MiB cap")
        try:
            payload = json.loads(raw_json.decode("utf-8"))
        except (UnicodeDecodeError, ValueError, RecursionError) as exc:
            raise ValueError("Invalid JSON response from proxy") from exc
        if not isinstance(payload, dict):
            raise ValueError("Unexpected non-object JSON response from proxy")
        return _decode_and_verify(payload, mime_type)


class MockImageProvider(ImageProvider):
    """Offline deterministic image provider for CI and harness verification."""

    name = "mock"

    def generate(
        self,
        *,
        prompt: str,
        aspect_ratio: str,
        image_size: str,
        mime_type: str,
        timeout: int,
    ) -> bytes:
        del timeout  # unused offline
        width, height = ASPECT_DIMENSIONS.get((aspect_ratio, image_size), (1024, 576))
        digest = hashlib.sha256(f"{prompt}|{aspect_ratio}|{image_size}".encode("utf-8")).digest()
        base_rgb = (24 + digest[0] % 40, 48 + digest[1] % 60, 72 + digest[2] % 60)
        accent_rgb = (180 + digest[3] % 55, 130 + digest[4] % 65, 80 + digest[5] % 70)

        img = Image.new("RGB", (width, height), base_rgb)
        draw = ImageDraw.Draw(img)
        step = max(32, min(width, height) // 12)
        for x in range(0, width, step):
            draw.line([(x, 0), (x, height)], fill=(base_rgb[0] + 18, base_rgb[1] + 18, base_rgb[2] + 18), width=1)
        for y in range(0, height, step):
            draw.line([(0, y), (width, y)], fill=(base_rgb[0] + 18, base_rgb[1] + 18, base_rgb[2] + 18), width=1)

        margin_x = width // 10
        margin_y = height // 8
        draw.rectangle(
            [margin_x, margin_y, width - margin_x, height - margin_y],
            outline=accent_rgb,
            width=4,
        )
        draw.rectangle(
            [margin_x * 2, height // 2 - 24, margin_x * 2 + (width // 3), height // 2 + 24],
            fill=accent_rgb,
        )

        buf = io.BytesIO()
        pil_format = {"image/png": "PNG", "image/jpeg": "JPEG", "image/webp": "WEBP"}[mime_type]
        img.save(buf, format=pil_format)
        data = buf.getvalue()
        if not verify_magic_bytes(data, mime_type):
            raise ValueError(f"Generated mock image failed magic byte check for {mime_type}")
        return data


PROVIDER_NAMES = ("gemini", "http-proxy", "mock")


def get_provider(
    name: str,
    *,
    proxy_url: Optional[str] = None,
    model: Optional[str] = None,
) -> ImageProvider:
    """Instantiate a registered image provider by name."""
    key = (name or "").strip().lower()
    if key == "gemini":
        return GeminiDirectProvider(model=model)
    if key == "http-proxy":
        return HttpProxyProvider(proxy_url=proxy_url)
    if key == "mock":
        return MockImageProvider()
    raise ValueError(f"Unknown image provider {name!r}; expected one of {PROVIDER_NAMES}")


def generate_image(
    *,
    prompt: str,
    output_path: Path,
    provider_name: str = "gemini",
    proxy_url: Optional[str] = None,
    model: Optional[str] = None,
    aspect_ratio: str = "16:9",
    image_size: str = "1K",
    mime_type: str = "image/png",
    timeout: int = 120,
    allowed_roots: Optional[Tuple[Path, ...]] = None,
) -> Dict[str, Any]:
    """Validate inputs, generate via selected provider, verify bytes, and write atomically."""
    validate_prompt(prompt)
    if aspect_ratio not in ALLOWED_ASPECT_RATIOS:
        raise ValueError(f"Invalid aspect_ratio: {aspect_ratio}")
    if image_size not in ALLOWED_IMAGE_SIZES:
        raise ValueError(f"Invalid image_size: {image_size}")
    if mime_type not in MIME_TO_SUFFIXES:
        raise ValueError(f"Invalid mime_type: {mime_type}")
    if not (1 <= timeout <= 300):
        raise ValueError("Timeout must be between 1 and 300 seconds")

    roots = vc_common.get_default_allowed_roots() if allowed_roots is None else allowed_roots
    resolved_out = vc_common.validate_no_symlink_path(
        output_path,
        must_exist=False,
        allowed_suffixes=MIME_TO_SUFFIXES[mime_type],
        allowed_roots=roots,
    )
    if not resolved_out.parent.exists() or not resolved_out.parent.is_dir():
        raise ValueError(f"Output parent directory does not exist: {resolved_out.parent}")
    if resolved_out.parent.is_symlink():
        raise ValueError(f"Output parent directory cannot be a symlink: {resolved_out.parent}")

    provider = get_provider(provider_name, proxy_url=proxy_url, model=model)
    img_bytes = provider.generate(
        prompt=prompt,
        aspect_ratio=aspect_ratio,
        image_size=image_size,
        mime_type=mime_type,
        timeout=timeout,
    )

    if len(img_bytes) == 0 or len(img_bytes) > MAX_DECODED_IMAGE_BYTES:
        raise ValueError(f"Image size out of bounds (1..{MAX_DECODED_IMAGE_BYTES} bytes)")
    if not verify_magic_bytes(img_bytes, mime_type):
        raise ValueError(f"Image magic bytes do not match {mime_type}")

    # Re-validate parent directory immediately before atomic write to close TOCTOU window.
    vc_common.validate_no_symlink_path(
        output_path,
        must_exist=False,
        allowed_suffixes=MIME_TO_SUFFIXES[mime_type],
        allowed_roots=roots,
    )
    if not resolved_out.parent.exists() or not resolved_out.parent.is_dir() or resolved_out.parent.is_symlink():
        raise ValueError(f"Output parent directory invalid before write: {resolved_out.parent}")

    _atomic_write_image(resolved_out, img_bytes)
    digest = hashlib.sha256(img_bytes).hexdigest()
    return {
        "status": "ok",
        "provider": provider.name,
        "path": str(resolved_out),
        "sha256": digest,
        "bytes": len(img_bytes),
        "mime_type": mime_type,
        "aspect_ratio": aspect_ratio,
        "image_size": image_size,
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Generate a raster image using a pluggable provider (gemini, http-proxy, mock)."
    )
    src = parser.add_mutually_exclusive_group(required=True)
    src.add_argument("--prompt", help="Image prompt text (1..4000 chars)")
    src.add_argument("--prompt-file", help="Path to UTF-8 text file containing prompt")
    parser.add_argument("--output", required=True, help="Target output image path (.png/.jpg/.jpeg/.webp)")
    parser.add_argument("--provider", default="gemini", choices=PROVIDER_NAMES)
    parser.add_argument("--proxy-url", default=None, help="Loopback http:// URL for http-proxy provider")
    parser.add_argument("--model", default=None, help="Model override for gemini provider")
    parser.add_argument("--aspect-ratio", default="16:9", choices=ALLOWED_ASPECT_RATIOS)
    parser.add_argument("--image-size", default="1K", choices=ALLOWED_IMAGE_SIZES)
    parser.add_argument("--mime-type", default="image/png", choices=tuple(MIME_TO_SUFFIXES.keys()))
    parser.add_argument("--timeout", type=int, default=120)
    parser.add_argument("--json", action="store_true", help="Emit JSON receipt (always enabled)")
    args = parser.parse_args(argv)

    try:
        if args.prompt_file:
            p_path = vc_common.validate_no_symlink_path(
                Path(args.prompt_file),
                must_exist=True,
                allowed_suffixes=(".txt", ".md"),
            )
            max_bytes = MAX_PROMPT_CHARS * 4
            open_flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
            fd = os.open(str(p_path), open_flags)
            try:
                st = os.fstat(fd)
                if not stat.S_ISREG(st.st_mode):
                    raise ValueError("Prompt file must be a regular file")
                if st.st_size > max_bytes:
                    raise ValueError(f"Prompt file exceeds {max_bytes} byte limit")
                with os.fdopen(fd, "rb") as fh:
                    fd = -1
                    raw_prompt = fh.read(max_bytes + 1)
            finally:
                if fd >= 0:
                    try:
                        os.close(fd)
                    except OSError:
                        pass
            if len(raw_prompt) > max_bytes:
                raise ValueError(f"Prompt file exceeds {max_bytes} byte limit")
            prompt = raw_prompt.decode("utf-8")
        else:
            prompt = args.prompt

        receipt = generate_image(
            prompt=prompt,
            output_path=Path(args.output),
            provider_name=args.provider,
            proxy_url=args.proxy_url,
            model=args.model,
            aspect_ratio=args.aspect_ratio,
            image_size=args.image_size,
            mime_type=args.mime_type,
            timeout=args.timeout,
        )
    except FileNotFoundError as exc:
        return _fail_json(str(exc), code="not-found")
    except (UnicodeDecodeError, OSError) as exc:
        return _fail_json(str(exc), code="io-error")
    except ValueError as exc:
        return _fail_json(str(exc), code="validation-error")
    except RuntimeError as exc:
        return _fail_json(str(exc), code="provider-error")

    sys.stdout.write(json.dumps(receipt, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
