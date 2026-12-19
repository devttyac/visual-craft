#!/usr/bin/env python3
"""Append-only style ledger, probabilistic direction sampler, and reuse checker.

Exit codes:
  0  PASS
  1  FAIL (exact SHA-256 or near-identical dHash reuse, or invalid input/corrupt ledger)
  2  WARN_ESCALATE_V2 (composition axis overlap >= 75% outside locked brand family)
"""

from __future__ import annotations

import argparse
import datetime as dt
import fcntl
import hashlib
import json
import os
import random
import secrets
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import yaml
from PIL import Image

from visual_craft.vc_common import sanitize_json_tree, sanitize_untrusted_text, validate_no_symlink_path

DATA_DIR = Path(__file__).resolve().parent / "data"
DEFAULT_CATALOG = DATA_DIR / "style-catalog.yaml"


def get_default_ledger() -> Path:
    """Return ledger path from VISUAL_CRAFT_LEDGER_PATH or cwd/.visual-craft/."""
    env_ledger = os.environ.get("VISUAL_CRAFT_LEDGER_PATH", "").strip()
    if env_ledger:
        return Path(env_ledger)
    return Path.cwd() / ".visual-craft" / "creative-style-ledger.jsonl"


DEFAULT_LEDGER = get_default_ledger()
MODALITY_CHOICES = ["ui", "deck", "html_viz", "collateral", "image", "gif", "video"]
PREVIEW_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp")
LOOKBACK_COUNT = 5
SIMILARITY_WARN_THRESHOLD = 0.75
DHASH_MAX_DISTANCE = 4
MAX_LEDGER_BYTES = 20 * 1024 * 1024
MAX_CATALOG_BYTES = 2 * 1024 * 1024


def compute_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def compute_dhash(image_path: Path) -> str:
    """Compute 64-bit 8x8 difference hash (dHash) returned as 16-char hex."""
    with Image.open(image_path) as img:
        gray = img.convert("L").resize((9, 8), Image.Resampling.LANCZOS)
        get_data = getattr(gray, "get_flattened_data", None)
        pixels = list(get_data()) if callable(get_data) else list(gray.getdata())
    bits = 0
    for row in range(8):
        offset = row * 9
        for col in range(8):
            bits = (bits << 1) | (1 if pixels[offset + col] > pixels[offset + col + 1] else 0)
    return f"{bits:016x}"


def hamming_distance_hex(hex_a: str, hex_b: str) -> int:
    return (int(hex_a, 16) ^ int(hex_b, 16)).bit_count()


def read_ledger(ledger_path: Path) -> List[Dict[str, Any]]:
    if not ledger_path.exists():
        return []
    if ledger_path.stat().st_size > MAX_LEDGER_BYTES:
        raise ValueError(f"Ledger exceeds {MAX_LEDGER_BYTES}-byte limit")
    entries: List[Dict[str, Any]] = []
    with ledger_path.open("r", encoding="utf-8") as fh:
        for lineno, raw in enumerate(fh, start=1):
            line = raw.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"Corrupt ledger JSONL at line {lineno}: {exc.msg}") from exc
            if not isinstance(obj, dict):
                raise ValueError(f"Corrupt ledger entry at line {lineno}: expected JSON object")
            entries.append(obj)
    return entries


def append_ledger(ledger_path: Path, entry: Dict[str, Any]) -> None:
    resolved_ledger = validate_no_symlink_path(ledger_path, must_exist=False)
    resolved_ledger.parent.mkdir(parents=True, exist_ok=True)
    flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(str(resolved_ledger), flags, 0o600)
    try:
        os.fchmod(fd, 0o600)
        fcntl.flock(fd, fcntl.LOCK_EX)
        with os.fdopen(fd, "a+", encoding="utf-8") as fh:
            fd = -1  # ownership transferred to file object
            fh.seek(0)
            existing = fh.read()
            for lineno, raw in enumerate(existing.splitlines(), start=1):
                if raw.strip():
                    json.loads(raw)
            fh.seek(0, os.SEEK_END)
            fh.write(json.dumps(entry, sort_keys=True) + "\n")
            fh.flush()
            os.fsync(fh.fileno())
    finally:
        if fd >= 0:
            os.close(fd)


def _fail_json(msg: str) -> int:
    print(json.dumps({"status": "FAIL", "error": sanitize_untrusted_text(msg, max_len=240)}))
    return 1


def cmd_sample(args: argparse.Namespace) -> int:
    try:
        catalog_path = validate_no_symlink_path(Path(args.catalog), must_exist=True, allowed_suffixes=(".yaml", ".yml"))
        ledger_path = validate_no_symlink_path(Path(args.ledger), must_exist=False)
    except (ValueError, FileNotFoundError) as exc:
        return _fail_json(str(exc))

    if catalog_path.stat().st_size > MAX_CATALOG_BYTES:
        return _fail_json(f"Catalog exceeds {MAX_CATALOG_BYTES}-byte limit")
    catalog = yaml.safe_load(catalog_path.read_text(encoding="utf-8"))
    modalities = catalog.get("modalities", {}) if isinstance(catalog, dict) else {}
    if args.modality not in modalities:
        return _fail_json(f"Unknown modality: {args.modality}")

    try:
        recent = read_ledger(ledger_path)[-LOOKBACK_COUNT:]
    except ValueError as exc:
        return _fail_json(str(exc))

    seed = args.seed if args.seed is not None else secrets.SystemRandom().randrange(1, 2**31)
    rng = random.Random(seed)

    axes_spec: Dict[str, List[str]] = modalities[args.modality]
    chosen: Dict[str, str] = {}
    for axis_name, candidates in axes_spec.items():
        if not candidates:
            continue
        counts = {c: 0 for c in candidates}
        for row in recent:
            row_axes = row.get("axes") or {}
            val = row_axes.get(axis_name)
            if val in counts:
                counts[val] += 1
        weights = [1.0 / (1.0 + counts[c] * 2.0) for c in candidates]
        chosen[axis_name] = rng.choices(candidates, weights=weights, k=1)[0]

    out = {
        "status": "PASS",
        "seed": seed,
        "modality": args.modality,
        "brand_family": sanitize_untrusted_text(args.brand_family, max_len=64) if args.brand_family else None,
        "axes": sanitize_json_tree(chosen, max_len=80),
        "lookback_entries": len(recent),
    }
    print(json.dumps(out, indent=2))
    return 0


def _load_axes(axes_arg: str) -> Dict[str, Any]:
    candidate_path = Path(axes_arg)
    if axes_arg.startswith("{"):
        data = json.loads(axes_arg)
    elif candidate_path.exists() or candidate_path.is_symlink():
        safe_axes_path = validate_no_symlink_path(
            candidate_path, must_exist=True, allowed_suffixes=(".json",)
        )
        data = json.loads(safe_axes_path.read_text(encoding="utf-8"))
    else:
        data = json.loads(axes_arg)
    if not isinstance(data, dict):
        raise ValueError("axes-json must decode to a JSON object")
    return data


def cmd_check(args: argparse.Namespace) -> int:
    try:
        artifact_path = validate_no_symlink_path(Path(args.artifact), must_exist=True)
        ledger_path = validate_no_symlink_path(Path(args.ledger), must_exist=False)
        axes = _load_axes(args.axes_json)
        entries = read_ledger(ledger_path)
    except (ValueError, FileNotFoundError, json.JSONDecodeError) as exc:
        return _fail_json(str(exc))

    artifact_sha = compute_sha256(artifact_path)
    preview_dhash: Optional[str] = None
    if args.preview:
        try:
            preview_path = validate_no_symlink_path(
                Path(args.preview), must_exist=True, allowed_suffixes=PREVIEW_SUFFIXES
            )
            preview_dhash = compute_dhash(preview_path)
        except (ValueError, FileNotFoundError, OSError) as exc:
            return _fail_json(str(exc))

    findings: List[Dict[str, Any]] = []
    warnings: List[Dict[str, Any]] = []

    for idx, row in enumerate(entries):
        safe_matched_id = sanitize_untrusted_text(row.get("artifact_id"), max_len=120)
        if row.get("sha256") == artifact_sha:
            findings.append({
                "code": "exact-asset-reuse",
                "severity": "HARD_FAIL",
                "matched_entry_index": idx,
                "matched_artifact_id": safe_matched_id,
                "sha256": artifact_sha,
            })
        elif preview_dhash and row.get("dhash"):
            try:
                dist = hamming_distance_hex(preview_dhash, str(row["dhash"]))
            except ValueError as exc:
                return _fail_json(f"Corrupt ledger dhash at entry {idx}: {exc}")
            if dist <= DHASH_MAX_DISTANCE:
                findings.append({
                    "code": "near-identical-preview-reuse",
                    "severity": "HARD_FAIL",
                    "matched_entry_index": idx,
                    "matched_artifact_id": safe_matched_id,
                    "dhash_distance": dist,
                })

    if not findings and axes:
        recent = entries[-LOOKBACK_COUNT:]
        for idx, row in enumerate(recent):
            if args.brand_family and row.get("brand_family") == args.brand_family:
                continue
            row_axes = row.get("axes") or {}
            shared_keys = [k for k in axes if k in row_axes]
            if not shared_keys:
                continue
            matches = sum(1 for k in shared_keys if axes[k] == row_axes[k])
            ratio = matches / len(shared_keys)
            if ratio >= SIMILARITY_WARN_THRESHOLD:
                warnings.append({
                    "code": "composition-axis-similarity",
                    "severity": "WARN_ESCALATE_V2",
                    "overlap_ratio": round(ratio, 3),
                    "matched_artifact_id": sanitize_untrusted_text(row.get("artifact_id"), max_len=120),
                    "matched_axes": [
                        sanitize_untrusted_text(k, max_len=80)
                        for k in shared_keys if axes[k] == row_axes[k]
                    ],
                })

    if findings:
        print(json.dumps({
            "status": "FAIL",
            "sha256": artifact_sha,
            "dhash": preview_dhash,
            "findings": findings,
            "warnings": warnings,
        }, indent=2))
        return 1
    if warnings:
        print(json.dumps({
            "status": "WARN_ESCALATE_V2",
            "sha256": artifact_sha,
            "dhash": preview_dhash,
            "findings": [],
            "warnings": warnings,
        }, indent=2))
        return 2
    print(json.dumps({
        "status": "PASS",
        "sha256": artifact_sha,
        "dhash": preview_dhash,
        "findings": [],
        "warnings": [],
    }, indent=2))
    return 0


def cmd_record(args: argparse.Namespace) -> int:
    try:
        artifact_path = validate_no_symlink_path(Path(args.artifact), must_exist=True)
        ledger_path = validate_no_symlink_path(Path(args.ledger), must_exist=False)
        axes = _load_axes(args.axes_json)
    except (ValueError, FileNotFoundError, json.JSONDecodeError) as exc:
        return _fail_json(str(exc))

    preview_dhash: Optional[str] = None
    if args.preview:
        try:
            preview_path = validate_no_symlink_path(
                Path(args.preview), must_exist=True, allowed_suffixes=PREVIEW_SUFFIXES
            )
            preview_dhash = compute_dhash(preview_path)
        except (ValueError, FileNotFoundError, OSError) as exc:
            return _fail_json(str(exc))

    safe_axes = sanitize_json_tree(axes, max_len=80)
    safe_brand = sanitize_untrusted_text(args.brand_family, max_len=64) if args.brand_family else None
    entry = {
        "ts": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "artifact_id": sanitize_untrusted_text(args.artifact_id or artifact_path.name, max_len=120),
        "sha256": compute_sha256(artifact_path),
        "dhash": preview_dhash,
        "brand_family": safe_brand,
        "seed": args.seed,
        "axes": safe_axes,
    }
    if getattr(args, "modality", None):
        entry["modality"] = args.modality
    try:
        append_ledger(ledger_path, entry)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        return _fail_json(str(exc))
    print(json.dumps({"status": "PASS", "recorded": entry}, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Visual Craft probabilistic style ledger")
    sub = parser.add_subparsers(dest="command", required=True)
    default_ledger = str(get_default_ledger())

    p_sample = sub.add_parser("sample", help="Sample a non-repetitive visual direction")
    p_sample.add_argument("--modality", required=True, choices=MODALITY_CHOICES)
    p_sample.add_argument("--catalog", default=str(DEFAULT_CATALOG))
    p_sample.add_argument("--ledger", default=default_ledger)
    p_sample.add_argument("--brand-family", default=None)
    p_sample.add_argument("--seed", type=int, default=None, help="Reserved for tests/diagnostics")

    p_check = sub.add_parser("check", help="Check artifact & axes against style ledger")
    p_check.add_argument("--artifact", required=True)
    p_check.add_argument("--preview", default=None)
    p_check.add_argument("--modality", default=None, choices=MODALITY_CHOICES)
    p_check.add_argument("--axes-json", required=True)
    p_check.add_argument("--brand-family", default=None)
    p_check.add_argument("--ledger", default=default_ledger)

    p_record = sub.add_parser("record", help="Append verified artifact entry to ledger")
    p_record.add_argument("--artifact", required=True)
    p_record.add_argument("--artifact-id", default=None)
    p_record.add_argument("--preview", default=None)
    p_record.add_argument("--modality", default=None, choices=MODALITY_CHOICES)
    p_record.add_argument("--axes-json", required=True)
    p_record.add_argument("--brand-family", default=None)
    p_record.add_argument("--seed", type=int, default=None)
    p_record.add_argument("--ledger", default=default_ledger)

    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    if args.command == "sample":
        return cmd_sample(args)
    if args.command == "check":
        return cmd_check(args)
    if args.command == "record":
        return cmd_record(args)
    return 1


if __name__ == "__main__":
    sys.exit(main())
