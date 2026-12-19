#!/usr/bin/env python3
"""Safe wrapper for isolated Remotion install and headless Chromium rendering.

Enforces lockfile presence, `--ignore-scripts`, minimal subprocess env, symlink-validated
compositor execute bits, validated output paths, validated composition IDs, and Chromium
localhost-only proxy egress blocking.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import stat
import subprocess
import sys
from pathlib import Path
from typing import List, Optional

from visual_craft.vc_common import get_default_allowed_roots, sanitize_untrusted_text, validate_no_symlink_path

COMP_ID_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,63}$")
COMPOSITOR_BINS = ("remotion", "ffmpeg", "ffprobe")


def get_remotion_dir() -> Path:
    """Return Remotion workspace directory from VISUAL_CRAFT_REMOTION_DIR or cwd/remotion."""
    env_dir = os.environ.get("VISUAL_CRAFT_REMOTION_DIR", "").strip()
    if env_dir:
        return Path(env_dir)
    return Path.cwd() / "remotion"


def _browser_allowed_roots() -> tuple[Path, ...]:
    candidates = [
        Path.home() / "Library/Caches/ms-playwright",
        Path.home() / ".cache/ms-playwright",
        Path("/Applications"),
        Path("/opt/homebrew"),
        Path("/usr"),
        *get_default_allowed_roots(),
    ]
    roots = []
    for root in candidates:
        if root.exists():
            roots.append(root.resolve())
    return tuple(roots)


def _clean_subprocess_env() -> dict[str, str]:
    path_parts = [os.environ.get("PATH", ""), "/usr/local/bin", "/usr/bin", "/bin"]
    if sys.platform == "darwin":
        path_parts.insert(1, "/opt/homebrew/bin")
    env: dict[str, str] = {"PATH": os.pathsep.join(p for p in path_parts if p)}
    for keep in ("HOME", "TMPDIR", "PLAYWRIGHT_BROWSERS_PATH", "XDG_CACHE_HOME"):
        if keep in os.environ:
            env[keep] = os.environ[keep]
    return env


def _discover_browser_executable() -> Optional[Path]:
    allowed_roots = _browser_allowed_roots()
    env_bin = os.environ.get("VISUAL_CRAFT_REMOTION_BROWSER", "").strip()
    if env_bin:
        try:
            resolved = validate_no_symlink_path(
                Path(env_bin), must_exist=True, allowed_roots=allowed_roots
            )
            return resolved if resolved.is_file() else None
        except (ValueError, FileNotFoundError):
            return None
    if importlib.util.find_spec("playwright") is not None:
        res = subprocess.run(
            [
                sys.executable,
                "-c",
                "from playwright.sync_api import sync_playwright; p = sync_playwright().start(); print(p.chromium.executable_path); p.stop()",
            ],
            shell=False,
            stdin=subprocess.DEVNULL,
            env=_clean_subprocess_env(),
            capture_output=True,
            text=True,
            timeout=15,
        )
        if res.returncode == 0:
            candidate = res.stdout.strip().splitlines()[0] if res.stdout.strip() else ""
            if candidate:
                try:
                    resolved = validate_no_symlink_path(
                        Path(candidate), must_exist=True, allowed_roots=allowed_roots
                    )
                    if resolved.is_file():
                        return resolved
                except (ValueError, FileNotFoundError):
                    pass
    cache_globs = [
        (
            Path.home() / "Library/Caches/ms-playwright",
            "chromium-*/chrome-mac-arm64/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing",
        ),
        (
            Path.home() / "Library/Caches/ms-playwright",
            "chromium-*/chrome-mac/Chromium.app/Contents/MacOS/Chromium",
        ),
        (
            Path.home() / ".cache/ms-playwright",
            "chromium-*/chrome-linux/chrome",
        ),
    ]
    for base, pattern in cache_globs:
        if base.is_dir():
            matches = sorted(base.glob(pattern))
            for match in reversed(matches):
                try:
                    resolved = validate_no_symlink_path(
                        match, must_exist=True, allowed_roots=allowed_roots
                    )
                    if resolved.is_file():
                        return resolved
                except (ValueError, FileNotFoundError):
                    continue
    return None


def _ensure_compositor_exec_bits(remotion_dir: Path) -> List[str]:
    fixed: List[str] = []
    try:
        remotion_nm = validate_no_symlink_path(
            remotion_dir / "node_modules/@remotion",
            must_exist=True,
            allowed_roots=(remotion_dir,),
        )
    except (ValueError, FileNotFoundError):
        return fixed
    for comp_dir in sorted(remotion_nm.glob("compositor-*")):
        try:
            safe_comp = validate_no_symlink_path(comp_dir, must_exist=True, allowed_roots=(remotion_dir,))
        except (ValueError, FileNotFoundError):
            continue
        for name in COMPOSITOR_BINS:
            try:
                target = validate_no_symlink_path(
                    safe_comp / name, must_exist=True, allowed_roots=(remotion_dir,)
                )
            except (ValueError, FileNotFoundError):
                continue
            if target.is_file():
                mode = target.stat().st_mode
                if not (mode & stat.S_IXUSR):
                    target.chmod(mode | stat.S_IXUSR)
                    fixed.append(str(target))
    return fixed


def cmd_install(args: argparse.Namespace) -> int:
    try:
        base_dir = Path(args.remotion_dir) if getattr(args, "remotion_dir", None) else get_remotion_dir()
        remotion_dir = validate_no_symlink_path(base_dir, must_exist=True)
        lockfile = validate_no_symlink_path(remotion_dir / "package-lock.json", must_exist=True, allowed_suffixes=(".json",))
    except (ValueError, FileNotFoundError) as exc:
        print(json.dumps({"status": "FAIL", "error": sanitize_untrusted_text(str(exc), max_len=240)}))
        return 1
    if args.dry_run:
        print(json.dumps({"status": "PASS", "dry_run": True, "remotion_dir": str(remotion_dir), "lockfile": str(lockfile)}))
        return 0
    try:
        res = subprocess.run(
            ["npm", "--prefix", str(remotion_dir), "ci", "--ignore-scripts"],
            shell=False,
            stdin=subprocess.DEVNULL,
            env=_clean_subprocess_env(),
            capture_output=True,
            text=True,
            timeout=120,
        )
    except (subprocess.TimeoutExpired, FileNotFoundError) as exc:
        print(json.dumps({"status": "FAIL", "error": sanitize_untrusted_text(str(exc), max_len=240)}))
        return 1
    if res.returncode != 0:
        print(json.dumps({"status": "FAIL", "error": sanitize_untrusted_text(res.stderr or res.stdout, max_len=240)}))
        return 1
    fixed = _ensure_compositor_exec_bits(remotion_dir)
    print(json.dumps({"status": "PASS", "chmod_fixed": fixed, "lockfile": str(lockfile)}))
    return 0


def cmd_render(args: argparse.Namespace) -> int:
    if not COMP_ID_RE.match(args.composition):
        print(json.dumps({"status": "FAIL", "error": f"Invalid composition id: {sanitize_untrusted_text(args.composition, 40)}"}))
        return 1
    try:
        base_dir = Path(args.remotion_dir) if getattr(args, "remotion_dir", None) else get_remotion_dir()
        remotion_dir = validate_no_symlink_path(base_dir, must_exist=True)
        validate_no_symlink_path(remotion_dir / "package-lock.json", must_exist=True, allowed_suffixes=(".json",))
        out_path = validate_no_symlink_path(Path(args.out), must_exist=False, allowed_suffixes=(".mp4", ".webm"))
    except (ValueError, FileNotFoundError) as exc:
        print(json.dumps({"status": "FAIL", "error": sanitize_untrusted_text(str(exc), max_len=240)}))
        return 1

    browser = _discover_browser_executable()
    if browser is None:
        print(json.dumps({"status": "FAIL", "error": "Playwright Chrome for Testing executable not found"}))
        return 1

    cmd = [
        "npm",
        "--prefix",
        str(remotion_dir),
        "run",
        "render",
        "--",
        "src/index.ts",
        args.composition,
        str(out_path),
        "--chrome-mode=chrome-for-testing",
        "--browser-executable",
        str(browser),
        "--chromium-options=--proxy-server=http://127.0.0.1:9",
        "--chromium-options=--proxy-bypass-list=127.0.0.1,localhost",
        "--log=error",
    ]
    if args.dry_run:
        print(json.dumps({"status": "PASS", "dry_run": True, "cmd": cmd}))
        return 0

    _ensure_compositor_exec_bits(remotion_dir)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        res = subprocess.run(
            cmd,
            shell=False,
            stdin=subprocess.DEVNULL,
            env=_clean_subprocess_env(),
            capture_output=True,
            text=True,
            timeout=180,
        )
    except (subprocess.TimeoutExpired, FileNotFoundError) as exc:
        print(json.dumps({"status": "FAIL", "error": sanitize_untrusted_text(str(exc), max_len=240)}))
        return 1
    if res.returncode != 0 or not out_path.is_file():
        print(json.dumps({"status": "FAIL", "error": sanitize_untrusted_text(res.stderr or res.stdout, max_len=240)}))
        return 1
    print(json.dumps({"status": "PASS", "out": str(out_path), "file_bytes": out_path.stat().st_size}))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Safe isolated Remotion runner")
    sub = parser.add_subparsers(dest="command", required=True)

    p_inst = sub.add_parser("install", help="Run npm ci --ignore-scripts and fix compositor perms")
    p_inst.add_argument("--remotion-dir", default=None, help="Override Remotion workspace directory")
    p_inst.add_argument("--dry-run", action="store_true")

    p_ren = sub.add_parser("render", help="Render composition cleanly with localhost-only Chromium egress")
    p_ren.add_argument("--composition", required=True)
    p_ren.add_argument("--out", required=True)
    p_ren.add_argument("--remotion-dir", default=None, help="Override Remotion workspace directory")
    p_ren.add_argument("--dry-run", action="store_true")

    args = parser.parse_args()
    if args.command == "install":
        return cmd_install(args)
    return cmd_render(args)


if __name__ == "__main__":
    sys.exit(main())
