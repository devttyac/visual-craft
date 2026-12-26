#!/usr/bin/env python3
"""Append-only style ledger, probabilistic direction sampler, and reuse checker.

Exit codes:
  0  PASS
  1  FAIL (exact SHA-256 or near-identical dHash reuse, or invalid input/corrupt ledger)
  2  WARN_ESCALATE_V2 (composition axis overlap >= 75% outside locked brand family)
"""

from __future__ import annotations

import argparse
import collections.abc
import datetime as dt
import fcntl
import hashlib
import json
import math
import os
import random
import re
import secrets
import stat
import sys
import unicodedata
from pathlib import Path
from typing import Any, Dict, FrozenSet, List, Optional, Tuple

import yaml
from PIL import Image

from visual_craft.vc_common import (
    _parse_strict_json,
    _strip_cf_and_tags,
    sanitize_json_tree,
    sanitize_untrusted_text,
    validate_no_symlink_path,
)

DATA_DIR = Path(__file__).resolve().parent / "data"
DEFAULT_CATALOG = DATA_DIR / "style-catalog.yaml"


def get_default_hallmark_index() -> Optional[Path]:
    """Return optional Hallmark index path from VISUAL_CRAFT_HALLMARK_INDEX if configured."""
    env_idx = os.environ.get("VISUAL_CRAFT_HALLMARK_INDEX", "").strip()
    if env_idx:
        return Path(env_idx)
    return None


def get_default_ledger() -> Path:
    """Return ledger path from VISUAL_CRAFT_LEDGER_PATH or cwd/.visual-craft/."""
    env_ledger = os.environ.get("VISUAL_CRAFT_LEDGER_PATH", "").strip()
    if env_ledger:
        return Path(env_ledger)
    return Path.cwd() / ".visual-craft" / "creative-style-ledger.jsonl"


DEFAULT_HALLMARK_INDEX: Optional[Path] = get_default_hallmark_index()
DEFAULT_LEDGER = get_default_ledger()
MODALITY_CHOICES = ["ui", "deck", "html_viz", "collateral", "image", "gif", "video"]
PREVIEW_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp")
LOOKBACK_COUNT = 5
SIMILARITY_WARN_THRESHOLD = 0.75
DHASH_MAX_DISTANCE = 4
MAX_CATALOG_BYTES = 262144
MAX_INDEX_BYTES = 262144
MAX_YAML_DEPTH = 8
MAX_YAML_NODES = 2048
MAX_JSON_DEPTH = 8
MAX_HND01_PROSE_LEN = 400
MAX_HND01_KEY_LEN = 120
_YAML_MERGE_TAG = "tag:yaml.org,2002:merge"
HALLMARK_SLUG_RE = re.compile(r"\A[a-z0-9][a-z0-9-]{0,63}\Z")
_STARTER_PACK_STR_FIELDS = (
    "id",
    "name",
    "polarity",
    "description",
    "mood",
    "surface_rules",
    "surface_elevation",
    "typography_notes",
)
_STARTER_PACK_LIST_FIELDS = ("variation_dials", "do_nots", "modalities", "hallmark_refs")


def _read_regular_bounded_bytes(
    path: Path,
    *,
    max_bytes: int,
    allowed_suffixes: Optional[Tuple[str, ...]] = None,
    allowed_roots: Optional[Tuple[Path, ...]] = None,
) -> bytes:
    """Open regular non-symlink file with O_NOFOLLOW|O_NONBLOCK, fstat S_ISREG, and bounded read."""
    resolved = validate_no_symlink_path(
        path, must_exist=True, allowed_suffixes=allowed_suffixes, allowed_roots=allowed_roots
    )
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    fd = os.open(str(resolved), flags)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise ValueError(f"Non-regular file refused: {resolved.name}")
        if st.st_size > max_bytes:
            raise ValueError(f"File {resolved.name} exceeds {max_bytes}-byte cap")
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
                raise ValueError(f"File {resolved.name} exceeds {max_bytes}-byte cap")
        return b"".join(chunks)
    finally:
        os.close(fd)


class _HardenedCatalogLoader(yaml.SafeLoader):
    """SafeLoader subclass blocking aliases, anchors, merge keys/tags, duplicate keys, deep nesting, and node floods."""

    def __init__(self, stream: Any) -> None:
        super().__init__(stream)
        self._node_count = 0
        self._depth = 0

    def compose_node(self, parent: Any, index: Any) -> Any:
        if self.check_event(yaml.AliasEvent):
            raise ValueError("YAML aliases are disallowed in style catalog")
        event = self.peek_event()
        if getattr(event, "anchor", None) is not None:
            raise ValueError("YAML anchors are disallowed in style catalog")
        if getattr(event, "tag", None) == _YAML_MERGE_TAG:
            raise ValueError("YAML merge tag is disallowed in style catalog")
        self._node_count += 1
        if self._node_count > MAX_YAML_NODES:
            raise ValueError(f"YAML node count exceeds limit {MAX_YAML_NODES}")
        self._depth += 1
        if self._depth > MAX_YAML_DEPTH:
            raise ValueError(f"YAML nesting depth exceeds limit {MAX_YAML_DEPTH}")
        try:
            return super().compose_node(parent, index)
        finally:
            self._depth -= 1

    def construct_mapping(self, node: Any, deep: bool = False) -> Dict[Any, Any]:
        if not isinstance(node, yaml.MappingNode):
            raise ValueError(f"Expected YAML mapping node, found {getattr(node, 'id', type(node).__name__)}")
        mapping: Dict[Any, Any] = {}
        for key_node, value_node in node.value:
            if getattr(key_node, "tag", None) == _YAML_MERGE_TAG:
                raise ValueError("YAML merge tag is disallowed in style catalog")
            if isinstance(key_node, yaml.ScalarNode) and key_node.value == "<<":
                raise ValueError("YAML merge key '<<' is disallowed in style catalog")
            key = self.construct_object(key_node, deep=deep)
            if not isinstance(key, collections.abc.Hashable):
                raise ValueError("Unhashable YAML mapping key is disallowed in style catalog")
            if key == "<<":
                raise ValueError("YAML merge key '<<' is disallowed in style catalog")
            if key in mapping:
                raise ValueError(f"Duplicate YAML mapping key rejected: {key!r}")
            mapping[key] = self.construct_object(value_node, deep=deep)
        return mapping


def sanitize_hnd01_text(val: Any, max_len: int = MAX_HND01_PROSE_LEN) -> str:
    """NFKC-normalize, strip Cf/Unicode Tag/control chars, neutralize delimiters, escape angle brackets, and cap."""
    if val is None:
        return ""
    norm = unicodedata.normalize("NFKC", str(val))
    stripped = _strip_cf_and_tags(norm, preserve_newlines=False)
    cleaned = sanitize_untrusted_text(stripped, max_len=max_len)
    return _strip_cf_and_tags(cleaned, preserve_newlines=False)


def sanitize_hnd01_value(obj: Any, *, max_len: int = MAX_HND01_PROSE_LEN, _depth: int = 0) -> Any:
    """Recursively sanitize every string leaf and dict key entering HND-01."""
    if _depth > MAX_YAML_DEPTH:
        raise ValueError(f"HND-01 value nesting depth exceeds limit {MAX_YAML_DEPTH}")
    if obj is None or isinstance(obj, bool) or isinstance(obj, int):
        return obj
    if isinstance(obj, float):
        if not math.isfinite(obj):
            raise ValueError("Non-finite float refused in HND-01 output")
        return obj
    if isinstance(obj, str):
        return sanitize_hnd01_text(obj, max_len=max_len)
    if isinstance(obj, (list, tuple)):
        return [sanitize_hnd01_value(item, max_len=max_len, _depth=_depth + 1) for item in obj]
    if isinstance(obj, dict):
        out: Dict[str, Any] = {}
        for k, v in obj.items():
            safe_k = sanitize_hnd01_text(str(k), max_len=MAX_HND01_KEY_LEN)
            if safe_k in out:
                raise ValueError(f"Duplicate sanitized HND-01 key rejected: {safe_k!r}")
            out[safe_k] = sanitize_hnd01_value(v, max_len=max_len, _depth=_depth + 1)
        return out
    return sanitize_hnd01_text(obj, max_len=max_len)


def load_hallmark_slug_allowlist(
    index_path: Optional[Path] = None,
    *,
    allowed_roots: Optional[Tuple[Path, ...]] = None,
) -> FrozenSet[str]:
    effective_index = index_path if index_path is not None else get_default_hallmark_index()
    if effective_index is None:
        raise ValueError("Hallmark index.json path is required (pass --hallmark-index or set VISUAL_CRAFT_HALLMARK_INDEX)")
    index_path = effective_index
    """Load and validate Hallmark theme slug allowlist from index.json with strict JSON hooks."""
    raw_bytes = _read_regular_bounded_bytes(
        Path(index_path),
        max_bytes=MAX_INDEX_BYTES,
        allowed_suffixes=(".json",),
        allowed_roots=allowed_roots,
    )
    data = _parse_strict_json(raw_bytes, max_bytes=MAX_INDEX_BYTES, max_depth=MAX_JSON_DEPTH)
    if not isinstance(data, dict) or not isinstance(data.get("themes"), list):
        raise ValueError("Hallmark index.json must decode to an object with a themes list")
    slugs = set()
    for entry in data["themes"]:
        if not isinstance(entry, dict):
            raise ValueError("Invalid theme entry in Hallmark index.json")
        slug = entry.get("slug")
        if not isinstance(slug, str) or not HALLMARK_SLUG_RE.fullmatch(slug):
            raise ValueError(f"Invalid Hallmark slug in index.json: {slug!r}")
        if slug in slugs:
            raise ValueError(f"Duplicate Hallmark slug in index.json: {slug!r}")
        slugs.add(slug)
    if not slugs:
        raise ValueError("Hallmark index.json contains no valid theme slugs")
    return frozenset(slugs)


def parse_catalog_yaml(raw_bytes: bytes) -> Dict[str, Any]:
    """Parse catalog YAML strictly with _HardenedCatalogLoader."""
    if len(raw_bytes) > MAX_CATALOG_BYTES:
        raise ValueError(f"Catalog exceeds {MAX_CATALOG_BYTES}-byte cap")
    try:
        text = raw_bytes.decode("utf-8", errors="strict")
    except UnicodeDecodeError as exc:
        raise ValueError(f"Invalid UTF-8 in style catalog: {exc}") from exc
    if not text.strip():
        raise ValueError("Style catalog YAML is empty")
    try:
        data = yaml.load(text, Loader=_HardenedCatalogLoader)
    except RecursionError as exc:
        raise ValueError("YAML nesting exceeded recursion limit") from exc
    except yaml.YAMLError as exc:
        raise ValueError(f"Invalid YAML in style catalog: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError("Style catalog must decode to a YAML mapping")
    return data


def _validate_and_sanitize_starter_packs(
    raw_packs: Any,
    allowed_slugs: Optional[FrozenSet[str]],
) -> List[Dict[str, Any]]:
    if not isinstance(raw_packs, list):
        raise ValueError("starter_packs must be a YAML list")
    seen_ids = set()
    sanitized_packs: List[Dict[str, Any]] = []
    for pack in raw_packs:
        if not isinstance(pack, dict):
            raise ValueError("Each starter_packs entry must be a YAML mapping")
        pack_id = pack.get("id")
        if not isinstance(pack_id, str) or not HALLMARK_SLUG_RE.fullmatch(pack_id):
            raise ValueError(f"Invalid starter pack id: {pack_id!r}")
        if pack_id in seen_ids:
            raise ValueError(f"Duplicate starter pack id: {pack_id!r}")
        seen_ids.add(pack_id)
        for field in _STARTER_PACK_STR_FIELDS:
            if field in pack and not isinstance(pack[field], str):
                raise ValueError(f"Starter pack {pack_id!r} field {field!r} must be a string")
        for field in _STARTER_PACK_LIST_FIELDS:
            if field in pack:
                val = pack[field]
                if not isinstance(val, list) or not all(isinstance(x, str) for x in val):
                    raise ValueError(f"Starter pack {pack_id!r} field {field!r} must be a list of strings")
        if "oklch_roles" in pack:
            roles = pack["oklch_roles"]
            if not isinstance(roles, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in roles.items()):
                raise ValueError(f"Starter pack {pack_id!r} field 'oklch_roles' must map strings to strings")
        for slug in pack.get("hallmark_refs", []):
            if not HALLMARK_SLUG_RE.fullmatch(slug):
                raise ValueError(f"Invalid Hallmark slug in starter pack {pack_id!r}: {slug!r}")
            if allowed_slugs is not None and slug not in allowed_slugs:
                raise ValueError(f"Unknown Hallmark slug in starter pack {pack_id!r}: {slug!r}")
        sanitized_packs.append(sanitize_hnd01_value(pack, max_len=MAX_HND01_PROSE_LEN))
    return sanitized_packs


def load_and_validate_catalog(
    catalog_path: Path,
    *,
    index_path: Optional[Path] = None,
    allowed_roots: Optional[Tuple[Path, ...]] = None,
    index_allowed_roots: Optional[Tuple[Path, ...]] = None,
) -> Dict[str, Any]:
    """Load, hardened-parse, validate Hallmark slugs, and sanitize starter_packs for HND-01."""
    raw_bytes = _read_regular_bounded_bytes(
        Path(catalog_path),
        max_bytes=MAX_CATALOG_BYTES,
        allowed_suffixes=(".yaml", ".yml"),
        allowed_roots=allowed_roots,
    )
    catalog = parse_catalog_yaml(raw_bytes)
    modalities = catalog.get("modalities")
    if not isinstance(modalities, dict) or not modalities:
        raise ValueError("Style catalog must define a non-empty modalities mapping")
    for mod_name, axes_spec in modalities.items():
        if not isinstance(mod_name, str) or not isinstance(axes_spec, dict):
            raise ValueError(f"Invalid modality definition in style catalog: {mod_name!r}")
        for axis_name, candidates in axes_spec.items():
            if not isinstance(axis_name, str) or not isinstance(candidates, list) or not all(isinstance(c, str) for c in candidates):
                raise ValueError(f"Invalid axis definition in style catalog: {mod_name!r}.{axis_name!r}")

    has_packs = "starter_packs" in catalog
    sanitized_packs: List[Dict[str, Any]] = []
    if has_packs or index_path is not None:
        effective_index = index_path if index_path is not None else get_default_hallmark_index()
        allowed_slugs: Optional[FrozenSet[str]] = None
        if effective_index is not None:
            idx_roots = index_allowed_roots if index_path is not None else (effective_index.parent,)
            allowed_slugs = load_hallmark_slug_allowlist(effective_index, allowed_roots=idx_roots)
        if has_packs:
            sanitized_packs = _validate_and_sanitize_starter_packs(catalog["starter_packs"], allowed_slugs)

    return {
        "version": sanitize_hnd01_text(catalog.get("version", ""), max_len=32) if "version" in catalog else "",
        "modalities": sanitize_hnd01_value(modalities, max_len=MAX_HND01_KEY_LEN),
        "starter_packs": sanitized_packs,
    }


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
        cat_roots = (
            (DATA_DIR,)
            if os.path.abspath(str(args.catalog)) == os.path.abspath(str(DEFAULT_CATALOG))
            else None
        )
        catalog = load_and_validate_catalog(
            Path(args.catalog),
            index_path=Path(args.hallmark_index) if getattr(args, "hallmark_index", None) else None,
            allowed_roots=cat_roots,
        )
        ledger_path = validate_no_symlink_path(Path(args.ledger), must_exist=False)
    except (ValueError, FileNotFoundError, OSError) as exc:
        return _fail_json(str(exc))

    modalities = catalog["modalities"]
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

    out: Dict[str, Any] = {
        "status": "PASS",
        "seed": seed,
        "modality": sanitize_hnd01_text(args.modality, max_len=32),
        "brand_family": sanitize_hnd01_text(args.brand_family, max_len=64) if args.brand_family else None,
        "axes": sanitize_hnd01_value(chosen, max_len=MAX_HND01_KEY_LEN),
        "lookback_entries": len(recent),
    }
    if getattr(args, "include_starter_packs", False):
        out["starter_packs"] = [
            p
            for p in catalog["starter_packs"]
            if not p.get("modalities") or args.modality in p["modalities"]
        ]
    print(json.dumps(out, indent=2))
    return 0


def cmd_starter_packs(args: argparse.Namespace) -> int:
    try:
        cat_roots = (
            (DATA_DIR,)
            if os.path.abspath(str(args.catalog)) == os.path.abspath(str(DEFAULT_CATALOG))
            else None
        )
        catalog = load_and_validate_catalog(
            Path(args.catalog),
            index_path=Path(args.hallmark_index) if getattr(args, "hallmark_index", None) else None,
            allowed_roots=cat_roots,
        )
    except (ValueError, FileNotFoundError, OSError) as exc:
        return _fail_json(str(exc))

    packs = catalog["starter_packs"]
    if args.modality:
        packs = [p for p in packs if not p.get("modalities") or args.modality in p["modalities"]]
    print(json.dumps({"status": "PASS", "count": len(packs), "starter_packs": packs}, indent=2))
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

    p_sample = sub.add_parser("sample", help="Sample a non-repetitive visual direction")
    p_sample.add_argument("--modality", required=True, choices=MODALITY_CHOICES)
    p_sample.add_argument("--catalog", default=str(DEFAULT_CATALOG))
    p_sample.add_argument("--hallmark-index", default=None)
    p_sample.add_argument("--include-starter-packs", action="store_true")
    p_sample.add_argument("--ledger", default=str(get_default_ledger()))
    p_sample.add_argument("--brand-family", default=None)
    p_sample.add_argument("--seed", type=int, default=None, help="Reserved for tests/diagnostics")

    p_packs = sub.add_parser("starter-packs", help="List validated, HND-01-sanitized starter packs")
    p_packs.add_argument("--catalog", default=str(DEFAULT_CATALOG))
    p_packs.add_argument("--hallmark-index", default=None)
    p_packs.add_argument("--modality", default=None, choices=MODALITY_CHOICES)

    p_check = sub.add_parser("check", help="Check artifact & axes against style ledger")
    p_check.add_argument("--artifact", required=True)
    p_check.add_argument("--preview", default=None)
    p_check.add_argument("--modality", default=None, choices=MODALITY_CHOICES)
    p_check.add_argument("--axes-json", required=True)
    p_check.add_argument("--brand-family", default=None)
    p_check.add_argument("--ledger", default=str(get_default_ledger()))

    p_record = sub.add_parser("record", help="Append verified artifact entry to ledger")
    p_record.add_argument("--artifact", required=True)
    p_record.add_argument("--artifact-id", default=None)
    p_record.add_argument("--preview", default=None)
    p_record.add_argument("--modality", default=None, choices=MODALITY_CHOICES)
    p_record.add_argument("--axes-json", required=True)
    p_record.add_argument("--brand-family", default=None)
    p_record.add_argument("--seed", type=int, default=None)
    p_record.add_argument("--ledger", default=str(get_default_ledger()))

    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    if args.command == "sample":
        return cmd_sample(args)
    if args.command == "starter-packs":
        return cmd_starter_packs(args)
    if args.command == "check":
        return cmd_check(args)
    if args.command == "record":
        return cmd_record(args)
    return 1


if __name__ == "__main__":
    sys.exit(main())
