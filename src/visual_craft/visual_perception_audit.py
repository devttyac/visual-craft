#!/usr/bin/env python3
"""Deterministic V1 rendered perception & structural geometry audit.

Exit codes:
  0  PASS
  1  FAIL (off-slide bounds, unmarked overlap, text clipping/overflow, blank slide, or missing media dims)
"""

from __future__ import annotations

import argparse
import html.parser
import json
import re
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from PIL import Image, ImageStat
from pptx import Presentation

from visual_craft.render_capture import probe_media, render_html_to_pngs, render_media_to_keyframes, render_pptx_to_pngs
from visual_craft.vc_common import sanitize_untrusted_text, validate_no_symlink_path, validate_pptx_archive

IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp")
MEDIA_SUFFIXES = (".mp4", ".webm", ".gif")
MAX_IMAGE_BYTES = 15 * 1024 * 1024
MAX_GIF_BYTES = 15 * 1024 * 1024
MAX_VIDEO_BYTES = 50 * 1024 * 1024
MIN_IMAGE_SHORT_EDGE = 512
MIN_NONBLANK_STDDEV = 2.0
MAX_GIF_DURATION_SEC = 15.0
MAX_VIDEO_DURATION_SEC = 60.0
MIN_MEDIA_FPS = 8.0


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
            sname = sanitize_untrusted_text(getattr(shape, "name", f"shape-{shape.shape_id}"), max_len=80)

            if left < 0 or top < 0 or right > sw or bottom > sh:
                findings.append({
                    "code": "pptx-off-slide-shape",
                    "slide": s_idx,
                    "shape": sname,
                    "bounds_emu": [left, top, right, bottom],
                    "slide_emu": [sw, sh],
                })

            has_text = bool(shape.has_text_frame and (shape.text_frame.text or "").strip())
            # Text capacity overflow heuristic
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
            "detail": sanitize_untrusted_text(render_res.get("error"), max_len=200),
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
            safe_src = sanitize_untrusted_text(attr_map.get("src", ""), max_len=160)
            if "alt" not in attr_map:
                self.img_issues.append({"code": "html-img-missing-alt", "src": safe_src})
            style = attr_map.get("style", "")
            has_dims = ("width" in attr_map and "height" in attr_map) or ("aspect-ratio" in style)
            if not has_dims:
                self.img_issues.append({"code": "html-img-missing-dimensions", "src": safe_src})


def audit_html_perception(html_path: Path, preview_dir: Path) -> Dict[str, Any]:
    size = html_path.stat().st_size
    if size > 10 * 1024 * 1024:
        raise ValueError(f"HTML file exceeds 10 MiB limit ({size} bytes)")
    text = html_path.read_text(encoding="utf-8")
    parser = _HtmlMediaParser()
    parser.feed(text)
    findings: List[Dict[str, Any]] = list(parser.img_issues)

    # Static horizontal overflow hazard: fixed width > 420px without max-width or responsive media query
    for m in re.finditer(r"(?<![a-z-])width\s*:\s*(\d{4,})px", text, re.IGNORECASE):
        px = int(m.group(1))
        if px > 1200 and "max-width" not in text:
            findings.append({
                "code": "html-fixed-overflow-width",
                "width_px": px,
            })

    render_res = render_html_to_pngs(html_path, preview_dir)
    if render_res.get("status") != "PASS":
        findings.append({
            "code": "html-render-failure",
            "detail": sanitize_untrusted_text(render_res.get("reason"), max_len=200),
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
                    "tag": sanitize_untrusted_text(clip.get("tag"), max_len=24),
                    "id": sanitize_untrusted_text(clip.get("id"), max_len=64),
                    "right": clip.get("right"),
                    "vw": clip.get("vw"),
                })

    return {
        "status": "FAIL" if findings else "PASS",
        "findings": findings,
        "pngs": render_res.get("pngs", []),
        "runtime_dom_check": runtime_mode,
        "runtime_reason": (
            sanitize_untrusted_text(render_res.get("reason"), max_len=240)
            if render_res.get("reason")
            else None
        ),
        "intended_overlaps_annotated": parser.intended_overlap_count,
    }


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

    width = 0
    height = 0
    stddev = 0.0
    try:
        with Image.open(resolved) as img:
            width, height = img.size
            gray = img.convert("L")
            stddev = float(ImageStat.Stat(gray).stddev[0])
    except (OSError, ValueError) as exc:
        findings.append({
            "code": "image-unreadable",
            "detail": sanitize_untrusted_text(str(exc), max_len=200),
        })
        return {"status": "FAIL", "findings": findings, "pngs": [], "image_metrics": None}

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
                "detail": sanitize_untrusted_text(probe.get("error"), max_len=240),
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
            "detail": sanitize_untrusted_text(capture.get("error"), max_len=240),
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


def main() -> int:
    parser = argparse.ArgumentParser(description="Visual Craft V1 Visual Perception Audit")
    parser.add_argument("--target", required=True)
    parser.add_argument("--preview-dir", default=None)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    cleanup_tmp = None
    try:
        target = validate_no_symlink_path(
            Path(args.target),
            must_exist=True,
            allowed_suffixes=(".pptx", ".html", ".htm", *IMAGE_SUFFIXES, *MEDIA_SUFFIXES),
        )
        if args.preview_dir:
            preview_dir = validate_no_symlink_path(Path(args.preview_dir), must_exist=False)
            preview_dir.mkdir(parents=True, exist_ok=True)
        else:
            cleanup_tmp = tempfile.TemporaryDirectory(prefix="vc_audit_")
            preview_dir = Path(cleanup_tmp.name)

        suffix = target.suffix.lower()
        if suffix == ".pptx":
            report = audit_pptx_perception(target, preview_dir)
        elif suffix in (".html", ".htm"):
            report = audit_html_perception(target, preview_dir)
        elif suffix in IMAGE_SUFFIXES:
            report = audit_image_perception(target)
        else:
            report = audit_media_perception(target, preview_dir)
        report["target"] = sanitize_untrusted_text(str(target), max_len=400)
        if isinstance(report.get("pngs"), list):
            report["pngs"] = [sanitize_untrusted_text(str(p), max_len=400) for p in report["pngs"]]
        print(json.dumps(report, indent=2))
        return 0 if report.get("status") == "PASS" else 1
    except (ValueError, FileNotFoundError) as exc:
        print(json.dumps({"status": "FAIL", "error": sanitize_untrusted_text(str(exc), max_len=200)}))
        return 1
    finally:
        if cleanup_tmp is not None:
            cleanup_tmp.cleanup()


if __name__ == "__main__":
    sys.exit(main())
