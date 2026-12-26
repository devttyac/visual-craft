#!/usr/bin/env python3
"""Unified CLI entrypoint for visual-craft.

Subcommands:
  sample        Sample a non-repetitive visual direction from style catalog
  check-ledger  Check artifact SHA-256 / dHash / axes against style ledger
  record        Append verified artifact entry to style ledger
  compliance    Run V1 design compliance gate (OKLCH/WCAG/rejected patterns)
  audit         Run V1 rendered perception & geometry audit
  render        Render preview PNGs or 6-frame keyframe contact sheets (optional --reference)
  image         Generate a raster image via pluggable provider
  remotion      Install or render compositions in optional Remotion workspace
  feedback      Record/summarize human taste feedback and promotion candidates
  taste-quiz       Run zero-token 2-minute local A/B taste tournament
  monthly-check    Run standby monthly health & judge-calibration drift check
  starter-packs    List validated, sanitized starter style packs
  import-hallmark  Optional local importer for MIT-licensed Hallmark themes
"""

from __future__ import annotations

import argparse
import importlib
import json
import sys
from contextlib import contextmanager
from typing import Callable, Iterator, List, Optional

from visual_craft import (
    __version__,
    design_compliance_gate,
    image_providers,
    remotion_runner,
    render_capture,
    style_ledger,
    taste_feedback,
    taste_tournament,
    visual_craft_monthly_check,
    visual_perception_audit,
)


@contextmanager
def _patched_argv(prog: str, args: List[str]) -> Iterator[None]:
    prev = sys.argv
    sys.argv = [prog, *args]
    try:
        yield
    finally:
        sys.argv = prev


def _dispatch(prog: str, fn: Callable[[], int], args: List[str]) -> int:
    with _patched_argv(prog, args):
        return int(fn())


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="visual-craft",
        description="Closed-loop visual quality, design compliance, and style diversity CLI.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="subcommand", required=True)

    sub.add_parser("sample", add_help=False, help="Sample a non-repetitive visual direction")
    sub.add_parser("check-ledger", add_help=False, help="Check artifact & axes against style ledger")
    sub.add_parser("record", add_help=False, help="Append verified artifact entry to style ledger")
    sub.add_parser("compliance", add_help=False, help="Run V1 design compliance gate")
    sub.add_parser("audit", add_help=False, help="Run V1 visual perception audit")
    sub.add_parser("render", add_help=False, help="Render preview PNGs or media keyframes")
    sub.add_parser("image", add_help=False, help="Generate raster image via pluggable provider")
    sub.add_parser("remotion", add_help=False, help="Manage optional Remotion workspace")
    sub.add_parser("feedback", add_help=False, help="Record/summarize human taste feedback")
    sub.add_parser("taste-quiz", add_help=False, help="Run zero-token local A/B taste tournament")
    sub.add_parser("monthly-check", add_help=False, help="Run standby monthly health & drift check")
    sub.add_parser("starter-packs", add_help=False, help="List validated starter style packs")
    sub.add_parser(
        "import-hallmark",
        add_help=False,
        help="Optional local importer for MIT-licensed Hallmark themes",
    )

    raw_args = list(sys.argv[1:] if argv is None else argv)
    ns, rest = parser.parse_known_args(raw_args)
    cmd = ns.subcommand

    if cmd == "sample":
        return _dispatch("visual-craft sample", style_ledger.main, ["sample", *rest])
    if cmd == "check-ledger":
        return _dispatch("visual-craft check-ledger", style_ledger.main, ["check", *rest])
    if cmd == "record":
        return _dispatch("visual-craft record", style_ledger.main, ["record", *rest])
    if cmd == "compliance":
        return _dispatch("visual-craft compliance", design_compliance_gate.main, rest)
    if cmd == "audit":
        return _dispatch("visual-craft audit", visual_perception_audit.main, rest)
    if cmd == "render":
        return _dispatch("visual-craft render", render_capture.main, rest)
    if cmd == "image":
        return image_providers.main(rest)
    if cmd == "remotion":
        return _dispatch("visual-craft remotion", remotion_runner.main, rest)
    if cmd == "feedback":
        return _dispatch("visual-craft feedback", lambda: taste_feedback.main(rest), [])
    if cmd == "taste-quiz":
        return _dispatch("visual-craft taste-quiz", lambda: taste_tournament.main(rest), [])
    if cmd == "monthly-check":
        return _dispatch("visual-craft monthly-check", lambda: visual_craft_monthly_check.main(rest), [])
    if cmd == "starter-packs":
        return _dispatch("visual-craft starter-packs", style_ledger.main, ["starter-packs", *rest])
    if cmd == "import-hallmark":
        try:
            importer = importlib.import_module("visual_craft.hallmark_importer")
        except ModuleNotFoundError:
            print(
                json.dumps(
                    {
                        "status": "FAIL",
                        "error": "Optional module visual_craft.hallmark_importer is not installed in this build.",
                    },
                    indent=2,
                )
            )
            return 1
        return _dispatch("visual-craft import-hallmark", lambda: importer.main(rest), [])

    parser.error(f"Unknown subcommand: {cmd}")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
