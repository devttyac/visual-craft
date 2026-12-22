#!/usr/bin/env python3
"""Render preview PNGs for .pptx (soffice + pdftoppm) and .html (optional Chromium).

Uses argv-only subprocess calls (shell=False, timeout=60). Never fabricates
screenshots when headless Chromium is unavailable or sandbox-blocked.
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
from typing import Any, Dict, Optional, Tuple

from visual_craft.vc_common import (
    get_default_allowed_roots,
    sanitize_json_tree,
    sanitize_untrusted_text,
    validate_no_symlink_path,
    validate_pptx_archive,
)

MEDIA_SUFFIXES = (".mp4", ".webm", ".gif")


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
        return {"status": "FAIL", "error": str(exc), "pngs": []}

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
            resolved = validate_no_symlink_path(Path(env_py), must_exist=True, allowed_roots=exec_roots)
            return resolved, None
        except (ValueError, FileNotFoundError) as exc:
            return None, f"Configured VISUAL_CRAFT_CHROMIUM_PY invalid: {exc}"
    if importlib.util.find_spec("playwright") is not None:
        return Path(sys.executable), None
    return None, None


def render_html_to_pngs(html_path: Path, out_dir: Path) -> Dict[str, Any]:
    try:
        html_resolved = validate_no_symlink_path(
            html_path, must_exist=True, allowed_suffixes=(".html", ".htm")
        )
        out_resolved = validate_no_symlink_path(out_dir, must_exist=False)
    except (ValueError, FileNotFoundError) as exc:
        return {"status": "FAIL", "runtime_capture": "error", "reason": str(exc), "pngs": [], "dom_audit": None}

    out_resolved.mkdir(parents=True, exist_ok=True)
    chromium_py, config_err = _resolve_chromium_python()
    if config_err:
        return {
            "status": "FAIL",
            "runtime_capture": "error",
            "reason": config_err,
            "pngs": [],
            "dom_audit": None,
        }
    if chromium_py is None:
        return {
            "status": "FAIL",
            "runtime_capture": "unavailable",
            "reason": "Playwright Chromium interpreter not configured or present",
            "pngs": [],
            "dom_audit": None,
        }

    desktop_png = out_resolved / "desktop.png"
    mobile_png = out_resolved / "mobile.png"
    probe_code = """
import json, os, sys, urllib.parse
from pathlib import Path
from playwright.sync_api import sync_playwright

target_file = Path(sys.argv[1]).resolve()
target_dir = target_file.parent.resolve()
html_uri = target_file.as_uri()
desktop_out = sys.argv[2]
mobile_out = sys.argv[3]

def _no_symlink_raw(raw_p: Path) -> bool:
    abs_p = Path(os.path.abspath(str(raw_p)))
    parts = abs_p.parts
    if sys.platform == "darwin" and len(parts) >= 2 and parts[0] == "/" and parts[1] in ("var", "tmp", "etc"):
        alias = Path("/") / parts[1]
        priv = Path("/private") / parts[1]
        if alias.is_symlink() and alias.resolve() == priv:
            abs_p = priv.joinpath(*parts[2:])
            parts = abs_p.parts
    probe = Path(parts[0])
    for part in parts[1:]:
        probe = probe / part
        if probe.is_symlink():
            return False
    return True

ALLOWED_STATIC_SUFFIXES = (".css", ".png", ".jpg", ".jpeg", ".webp", ".gif", ".woff", ".woff2", ".ttf", ".otf")

def block_external(route):
    url = route.request.url
    if url == html_uri:
        route.continue_()
        return
    if getattr(route.request, "resource_type", "") in ("iframe", "frame", "object", "embed", "script"):
        route.abort()
        return
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme == "file" and parsed.netloc in ("", "localhost"):
        raw_candidate = Path(urllib.parse.unquote(parsed.path))
        if raw_candidate.name.startswith(".") or not _no_symlink_raw(raw_candidate):
            route.abort()
            return
        try:
            candidate = raw_candidate.resolve(strict=True)
        except OSError:
            route.abort()
            return
        if candidate == target_file or (
            candidate.is_relative_to(target_dir)
            and not candidate.name.startswith(".")
            and candidate.suffix.lower() in ALLOWED_STATIC_SUFFIXES
        ):
            route.continue_()
            return
    route.abort()

def inspect_dom(page):
    return page.evaluate('''() => {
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
    }''')

with sync_playwright() as p:
    browser = p.chromium.launch(headless=True)
    try:
        ctx_d = browser.new_context(viewport={"width": 1440, "height": 900}, java_script_enabled=False)
        page_d = ctx_d.new_page()
        page_d.route("**/*", block_external)
        page_d.goto(html_uri, wait_until="load", timeout=15000)
        dom_desktop = inspect_dom(page_d)
        page_d.screenshot(path=desktop_out, full_page=True)
        ctx_d.close()

        ctx_m = browser.new_context(viewport={"width": 390, "height": 844}, java_script_enabled=False)
        page_m = ctx_m.new_page()
        page_m.route("**/*", block_external)
        page_m.goto(html_uri, wait_until="load", timeout=15000)
        dom_mobile = inspect_dom(page_m)
        page_m.screenshot(path=mobile_out, full_page=True)
        ctx_m.close()
        print(json.dumps({"desktop": dom_desktop, "mobile": dom_mobile}))
    finally:
        browser.close()
"""
    clean_env = _clean_subprocess_env()
    if "HOME" in os.environ:
        clean_env["HOME"] = os.environ["HOME"]
    if "PLAYWRIGHT_BROWSERS_PATH" in os.environ:
        clean_env["PLAYWRIGHT_BROWSERS_PATH"] = os.environ["PLAYWRIGHT_BROWSERS_PATH"]
    try:
        res = subprocess.run(
            [str(chromium_py), "-c", probe_code, str(html_resolved), str(desktop_png), str(mobile_png)],
            shell=False,
            stdin=subprocess.DEVNULL,
            env=clean_env,
            capture_output=True,
            text=True,
            timeout=60,
        )
    except subprocess.TimeoutExpired:
        return {
            "status": "FAIL",
            "runtime_capture": "error",
            "reason": "Playwright render timed out (>60s)",
            "pngs": [],
            "dom_audit": None,
        }

    if res.returncode != 0:
        return {
            "status": "FAIL",
            "runtime_capture": "error",
            "reason": sanitize_untrusted_text((res.stderr or res.stdout).strip(), max_len=240),
            "pngs": [],
            "dom_audit": None,
        }

    try:
        dom_audit = sanitize_json_tree(json.loads(res.stdout.strip().splitlines()[-1]), max_len=120)
    except (IndexError, json.JSONDecodeError) as exc:
        return {
            "status": "FAIL",
            "runtime_capture": "error",
            "reason": f"Invalid Playwright DOM audit JSON: {exc}",
            "pngs": [],
            "dom_audit": None,
        }

    pngs = [str(p) for p in (desktop_png, mobile_png) if p.is_file()]
    if len(pngs) != 2:
        return {
            "status": "FAIL",
            "runtime_capture": "error",
            "reason": "Playwright failed to emit both desktop.png and mobile.png",
            "pngs": pngs,
            "dom_audit": dom_audit,
        }
    return {
        "status": "PASS",
        "runtime_capture": "playwright_chromium",
        "pngs": pngs,
        "dom_audit": dom_audit,
    }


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

    frame_paths: list[Path] = []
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


def main() -> int:
    parser = argparse.ArgumentParser(description="Visual Craft preview renderer")
    parser.add_argument("--target", required=True)
    parser.add_argument("--out-dir", required=True)
    parser.add_argument("--reference", help="Optional reference image path to stitch side-by-side")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    try:
        target = validate_no_symlink_path(Path(args.target), must_exist=True)
    except (ValueError, FileNotFoundError) as exc:
        print(json.dumps({"status": "FAIL", "error": sanitize_untrusted_text(f"Invalid --target: {exc}", max_len=240), "pngs": []}))
        return 1

    out_dir = Path(args.out_dir)
    if not target.is_file():
        print(json.dumps({"status": "FAIL", "error": sanitize_untrusted_text(f"Target is not a regular file: {target}", max_len=240), "pngs": []}))
        return 1

    ref_resolved: Optional[Path] = None
    if args.reference:
        try:
            ref_resolved = validate_no_symlink_path(
                Path(args.reference), must_exist=True, allowed_suffixes=RASTER_SUFFIXES
            )
        except (ValueError, FileNotFoundError) as exc:
            print(json.dumps({"status": "FAIL", "error": sanitize_untrusted_text(f"Invalid --reference: {exc}", max_len=240), "pngs": []}))
            return 1

    suffix = target.suffix.lower()
    if suffix == ".pptx":
        result = render_pptx_to_pngs(target, out_dir)
    elif suffix in (".html", ".htm"):
        result = render_html_to_pngs(target, out_dir)
    elif suffix in MEDIA_SUFFIXES:
        result = render_media_to_keyframes(target, out_dir)
    elif suffix in RASTER_SUFFIXES and ref_resolved is not None:
        result = {
            "status": "PASS",
            "runtime_capture": "raster_passthrough",
            "pngs": [str(target)],
        }
    else:
        result = {"status": "FAIL", "error": f"Unsupported format: {suffix}", "pngs": []}

    if ref_resolved is not None and result.get("status") == "PASS" and result.get("pngs"):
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

    print(json.dumps(result, indent=2))
    return 0 if result.get("status") == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
