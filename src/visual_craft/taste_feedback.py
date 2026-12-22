#!/usr/bin/env python3
"""Append-only human taste feedback logger and calibration anchor distiller for visual-craft.

Pure Python stdlib so it runs cleanly under `python3 -I -B`.
"""

from __future__ import annotations

import argparse
from collections import Counter
import datetime as dt
import fcntl
import json
import math
import os
from pathlib import Path
import re
import stat
import sys
from typing import Any, Dict, List, Optional, Set, Tuple

from visual_craft.vc_common import sanitize_untrusted_text, validate_no_symlink_path

DATA_DIR = Path(__file__).resolve().parent / "data"
DEFAULT_REJECTED_PATTERNS = DATA_DIR / "rejected-patterns.yaml"
VALID_VERDICTS = ("like", "dislike", "mixed")
VALID_MODALITIES = ("ui", "deck", "html_viz", "collateral", "image", "gif", "video")
PREVIEW_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp", ".gif")
MAX_FEEDBACK_FILE_BYTES = 20 * 1024 * 1024
MAX_FEEDBACK_ENTRIES = 10_000
_TAG_SLUG_RE = re.compile(r"[^a-z0-9-]+")
_YAML_ID_RE = re.compile(r"""^\s*-\s*id:\s*["']?([a-zA-Z0-9._-]+)["']?(?:\s*#.*)?$""")


def get_default_feedback_log() -> Path:
    """Return feedback log path from VISUAL_CRAFT_FEEDBACK_PATH or cwd/.visual-craft/."""
    env_path = os.environ.get("VISUAL_CRAFT_FEEDBACK_PATH", "").strip()
    if env_path:
        return Path(env_path)
    return Path.cwd() / ".visual-craft" / "taste-feedback.jsonl"


def _reject_non_finite(token: str) -> Any:
    raise ValueError(f"Non-standard JSON numeric constant refused: {token}")


def _strict_json_loads(raw: str) -> Any:
    return json.loads(raw, parse_constant=_reject_non_finite)


def _finite_int_in_range(val: Any, lo: int, hi: int) -> Optional[int]:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, int) and lo <= val <= hi:
        return val
    if isinstance(val, float) and math.isfinite(val) and val.is_integer() and lo <= int(val) <= hi:
        return int(val)
    return None


def _normalize_single_tag(raw: Any) -> str:
    cleaned = sanitize_untrusted_text(str(raw), max_len=64).strip().lower()
    cleaned = cleaned.replace(" ", "-").replace("_", "-")
    cleaned = _TAG_SLUG_RE.sub("", cleaned)
    cleaned = re.sub(r"-{2,}", "-", cleaned).strip("-")
    return cleaned


def normalize_tags(raw_tags: Optional[str]) -> List[str]:
    if not raw_tags:
        return []
    out: List[str] = []
    seen: Set[str] = set()
    for part in raw_tags.split(","):
        cleaned = _normalize_single_tag(part)
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            out.append(cleaned)
    return out[:12]


def load_feedback(
    log_path: Path,
    *,
    allowed_roots: Optional[Tuple[Path, ...]] = None,
) -> List[Dict[str, Any]]:
    resolved = validate_no_symlink_path(
        log_path, must_exist=False, allowed_suffixes=(".jsonl",), allowed_roots=allowed_roots
    )
    if not resolved.exists():
        return []
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(str(resolved), flags)
    except FileNotFoundError:
        return []
    entries: List[Dict[str, Any]] = []
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise ValueError(f"Non-regular feedback log refused: {resolved.name}")
        if st.st_size > MAX_FEEDBACK_FILE_BYTES:
            raise ValueError(f"Feedback log exceeds {MAX_FEEDBACK_FILE_BYTES}-byte limit")
        fcntl.flock(fd, fcntl.LOCK_SH)
        with os.fdopen(fd, "r", encoding="utf-8") as fh:
            fd = -1
            for lineno, raw in enumerate(fh, start=1):
                line = raw.strip()
                if not line:
                    continue
                if len(entries) >= MAX_FEEDBACK_ENTRIES:
                    raise ValueError(f"Feedback log exceeds {MAX_FEEDBACK_ENTRIES}-entry limit")
                try:
                    obj = _strict_json_loads(line)
                except (json.JSONDecodeError, ValueError) as exc:
                    raise ValueError(f"Corrupt feedback JSONL at line {lineno}: {exc}") from exc
                if not isinstance(obj, dict):
                    raise ValueError(f"Corrupt feedback entry at line {lineno}: expected JSON object")
                entries.append(obj)
    finally:
        if fd >= 0:
            os.close(fd)
    return entries


def append_feedback(
    log_path: Path,
    entry: Dict[str, Any],
    *,
    allowed_roots: Optional[Tuple[Path, ...]] = None,
) -> Path:
    resolved = validate_no_symlink_path(
        log_path, must_exist=False, allowed_suffixes=(".jsonl",), allowed_roots=allowed_roots
    )
    resolved.parent.mkdir(parents=True, exist_ok=True)
    flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(str(resolved), flags, 0o600)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise ValueError(f"Non-regular feedback log refused: {resolved.name}")
        if st.st_size > MAX_FEEDBACK_FILE_BYTES:
            raise ValueError(f"Feedback log exceeds {MAX_FEEDBACK_FILE_BYTES}-byte limit")
        fcntl.flock(fd, fcntl.LOCK_EX)
        with os.fdopen(fd, "a+b") as fh:
            fd = -1  # ownership transferred
            fh.seek(0)
            entry_count = 0
            last_byte = b""
            for lineno, raw_bytes in enumerate(fh, start=1):
                if not raw_bytes:
                    continue
                last_byte = raw_bytes[-1:]
                try:
                    line = raw_bytes.decode("utf-8").strip()
                except UnicodeDecodeError as exc:
                    raise ValueError(f"Corrupt feedback JSONL UTF-8 at line {lineno}: {exc}") from exc
                if not line:
                    continue
                entry_count += 1
                if entry_count >= MAX_FEEDBACK_ENTRIES:
                    raise ValueError(f"Feedback log exceeds {MAX_FEEDBACK_ENTRIES}-entry limit")
                try:
                    obj = _strict_json_loads(line)
                except (json.JSONDecodeError, ValueError) as exc:
                    raise ValueError(f"Corrupt feedback JSONL at line {lineno}: {exc}") from exc
                if not isinstance(obj, dict):
                    raise ValueError(f"Corrupt feedback entry at line {lineno}: expected JSON object")
            os.fchmod(fh.fileno(), 0o600)
            prefix = b"\n" if (entry_count > 0 and last_byte not in (b"\n", b"")) else b""
            encoded = (json.dumps(entry, sort_keys=True, ensure_ascii=True, allow_nan=False) + "\n").encode("utf-8")
            fh.seek(0, os.SEEK_END)
            fh.write(prefix + encoded)
            fh.flush()
            os.fsync(fh.fileno())
    finally:
        if fd >= 0:
            os.close(fd)
    return resolved


def append_feedback_batch(
    log_path: Path,
    entries: List[Dict[str, Any]],
    *,
    allowed_roots: Optional[Tuple[Path, ...]] = None,
) -> Tuple[Path, List[Dict[str, Any]]]:
    """Atomically validate and append a batch of feedback entries under one LOCK_EX."""
    if not entries:
        existing = load_feedback(log_path, allowed_roots=allowed_roots)
        return validate_no_symlink_path(
            log_path, must_exist=False, allowed_suffixes=(".jsonl",), allowed_roots=allowed_roots
        ), existing
    resolved = validate_no_symlink_path(
        log_path, must_exist=False, allowed_suffixes=(".jsonl",), allowed_roots=allowed_roots
    )
    resolved.parent.mkdir(parents=True, exist_ok=True)
    encoded_rows = [
        (json.dumps(e, sort_keys=True, ensure_ascii=True, allow_nan=False) + "\n").encode("utf-8")
        for e in entries
    ]
    batch_bytes = sum(len(r) for r in encoded_rows)
    flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(str(resolved), flags, 0o600)
    existing_entries: List[Dict[str, Any]] = []
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise ValueError(f"Non-regular feedback log refused: {resolved.name}")
        fcntl.flock(fd, fcntl.LOCK_EX)
        with os.fdopen(fd, "a+b") as fh:
            fd = -1
            cur_size = os.fstat(fh.fileno()).st_size
            if cur_size + batch_bytes + 1 > MAX_FEEDBACK_FILE_BYTES:
                raise ValueError(f"Feedback log would exceed {MAX_FEEDBACK_FILE_BYTES}-byte limit")
            fh.seek(0)
            last_byte = b""
            for lineno, raw_bytes in enumerate(fh, start=1):
                if not raw_bytes:
                    continue
                last_byte = raw_bytes[-1:]
                try:
                    line = raw_bytes.decode("utf-8").strip()
                except UnicodeDecodeError as exc:
                    raise ValueError(f"Corrupt feedback JSONL UTF-8 at line {lineno}: {exc}") from exc
                if not line:
                    continue
                try:
                    obj = _strict_json_loads(line)
                except (json.JSONDecodeError, ValueError) as exc:
                    raise ValueError(f"Corrupt feedback JSONL at line {lineno}: {exc}") from exc
                if not isinstance(obj, dict):
                    raise ValueError(f"Corrupt feedback entry at line {lineno}: expected JSON object")
                existing_entries.append(obj)
            if len(existing_entries) + len(entries) > MAX_FEEDBACK_ENTRIES:
                raise ValueError(f"Feedback log would exceed {MAX_FEEDBACK_ENTRIES}-entry limit")
            os.fchmod(fh.fileno(), 0o600)
            prefix = b"\n" if (existing_entries and last_byte not in (b"\n", b"")) else b""
            fh.seek(0, os.SEEK_END)
            fh.write(prefix + b"".join(encoded_rows))
            fh.flush()
            os.fsync(fh.fileno())
    finally:
        if fd >= 0:
            os.close(fd)
    return resolved, [*existing_entries, *entries]


def load_banned_pattern_ids(
    rejected_patterns_path: Optional[Path],
    *,
    allowed_roots: Optional[Tuple[Path, ...]] = None,
) -> Set[str]:
    if rejected_patterns_path is None:
        return set()
    roots = allowed_roots
    if roots is None and os.path.abspath(str(rejected_patterns_path)) == os.path.abspath(str(DEFAULT_REJECTED_PATTERNS)):
        roots = (DATA_DIR,)
    resolved = validate_no_symlink_path(
        rejected_patterns_path,
        must_exist=False,
        allowed_suffixes=(".yaml", ".yml"),
        allowed_roots=roots,
    )
    if not resolved.exists():
        return set()
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(str(resolved), flags)
    except FileNotFoundError:
        return set()
    ids: Set[str] = set()
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError(f"Non-regular rejected patterns file refused: {resolved.name}")
        with os.fdopen(fd, "r", encoding="utf-8") as fh:
            fd = -1
            for line in fh:
                match = _YAML_ID_RE.match(line)
                if match:
                    ids.add(match.group(1).strip().lower())
    finally:
        if fd >= 0:
            os.close(fd)
    return ids


def _format_anchor(entry: Dict[str, Any], prefix: str) -> str:
    slug = sanitize_untrusted_text(entry.get("slug", "unknown"), max_len=64)
    modality = sanitize_untrusted_text(entry.get("modality", "unknown"), max_len=24)
    note = sanitize_untrusted_text(entry.get("note", ""), max_len=180)
    raw_tags = entry.get("tags")
    tags = [
        t for t in (_normalize_single_tag(x) for x in (raw_tags if isinstance(raw_tags, list) else [])[:5]) if t
    ]
    tag_part = f" [{', '.join(tags)}]" if tags else ""
    score_bits: List[str] = []
    h = _finite_int_in_range(entry.get("human_score"), 1, 30)
    j = _finite_int_in_range(entry.get("judge_crea_ci"), 6, 30)
    if h is not None:
        score_bits.append(f"human={h}/30")
    if j is not None:
        score_bits.append(f"judge={j}/30")
    score_part = f" ({', '.join(score_bits)})" if score_bits else ""
    return sanitize_untrusted_text(f"{prefix} ({modality}/{slug}){score_part}{tag_part}: {note}", max_len=280)


def build_summary(
    entries: List[Dict[str, Any]],
    *,
    modality: Optional[str] = None,
    limit: int = 10,
) -> Dict[str, Any]:
    filtered = [
        e for e in entries
        if modality is None or str(e.get("modality", "")).lower() == modality.lower()
    ]
    recent = filtered[-max(1, limit):] if limit > 0 else []

    positive_anchors: List[str] = []
    negative_anchors: List[str] = []

    for entry in reversed(recent):
        verdict = str(entry.get("verdict", "")).lower()
        if verdict == "like" and len(positive_anchors) < 5:
            positive_anchors.append(_format_anchor(entry, "Human liked"))
        elif verdict in ("dislike", "mixed") and len(negative_anchors) < 5:
            label = "Human disliked" if verdict == "dislike" else "Human mixed feedback"
            negative_anchors.append(_format_anchor(entry, label))

    all_gaps: List[int] = []
    for e in filtered:
        h = _finite_int_in_range(e.get("human_score"), 1, 30)
        j = _finite_int_in_range(e.get("judge_crea_ci"), 6, 30)
        if h is not None and j is not None:
            all_gaps.append(j - h)
    avg_gap: Optional[float] = round(sum(all_gaps) / len(all_gaps), 2) if all_gaps else None

    return {
        "status": "PASS",
        "total_ratings": len(filtered),
        "rated_with_scores": len(all_gaps),
        "avg_judge_minus_human_gap": avg_gap,
        "positive_anchors": positive_anchors,
        "negative_anchors": negative_anchors,
        "calibration_anchors": [*negative_anchors, *positive_anchors],
    }


def find_promotion_candidates(
    entries: List[Dict[str, Any]],
    *,
    min_count: int = 2,
    rejected_patterns_path: Optional[Path] = None,
    allowed_roots: Optional[Tuple[Path, ...]] = None,
) -> Dict[str, Any]:
    banned_ids = load_banned_pattern_ids(rejected_patterns_path, allowed_roots=allowed_roots)
    tag_counts: Counter[str] = Counter()
    tag_examples: Dict[str, List[str]] = {}
    tag_scopes: Dict[str, Set[str]] = {}

    for entry in entries:
        verdict = str(entry.get("verdict", "")).lower()
        if verdict not in ("dislike", "mixed"):
            continue
        raw_tags = entry.get("tags")
        if not isinstance(raw_tags, list):
            continue
        mod = sanitize_untrusted_text(entry.get("modality", "ui"), max_len=24).lower()
        note = sanitize_untrusted_text(entry.get("note", ""), max_len=140)
        seen_in_entry: Set[str] = set()
        for raw_tag in raw_tags:
            tag = _normalize_single_tag(raw_tag)
            if not tag or tag in banned_ids or tag in seen_in_entry:
                continue
            seen_in_entry.add(tag)
            tag_counts[tag] += 1
            tag_scopes.setdefault(tag, set()).add(mod)
            if note and len(tag_examples.setdefault(tag, [])) < 3:
                tag_examples[tag].append(note)

    candidates: List[Dict[str, Any]] = []
    for tag, count in sorted(tag_counts.items(), key=lambda kv: (-kv[1], kv[0])):
        if count < max(1, min_count):
            continue
        examples = tag_examples.get(tag, [])
        pattern_hint = "; ".join(examples) if examples else f"Repeated feedback tag: {tag}"
        candidates.append({
            "id": tag,
            "name": f"Recurring human feedback: {tag.replace('-', ' ')}",
            "detector_type": "prose_anchor",
            "occurrences": count,
            "scope": sorted(tag_scopes.get(tag, set())),
            "pattern": sanitize_untrusted_text(f"Pushback when recurring issue appears: {pattern_hint}", max_len=240),
            "source": f"taste_feedback.py promote-candidates (count={count})",
        })

    return {
        "status": "PASS",
        "min_count": max(1, min_count),
        "already_banned_count": len(banned_ids),
        "candidates": candidates,
    }


def _fail(msg: str) -> int:
    print(json.dumps({"status": "FAIL", "error": sanitize_untrusted_text(msg, max_len=240)}))
    return 1


def cmd_record(args: argparse.Namespace) -> int:
    if args.human_score is not None and not (1 <= args.human_score <= 30):
        return _fail("human_score must be between 1 and 30")
    if args.judge_crea_ci is not None and not (6 <= args.judge_crea_ci <= 30):
        return _fail("judge_crea_ci must be between 6 and 30")

    slug = sanitize_untrusted_text(args.slug, max_len=80).strip()
    if not slug:
        return _fail("slug must not be empty")

    preview_str: Optional[str] = None
    if args.preview_path:
        try:
            resolved_preview = validate_no_symlink_path(
                Path(args.preview_path), must_exist=True, allowed_suffixes=PREVIEW_SUFFIXES
            )
            preview_str = str(resolved_preview)
        except (ValueError, FileNotFoundError) as exc:
            return _fail(f"Invalid --preview-path: {exc}")

    score_gap: Optional[int] = None
    if args.human_score is not None and args.judge_crea_ci is not None:
        score_gap = args.judge_crea_ci - args.human_score

    entry: Dict[str, Any] = {
        "ts": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "slug": slug,
        "modality": args.modality,
        "verdict": args.verdict,
        "human_score": args.human_score,
        "judge_crea_ci": args.judge_crea_ci,
        "score_gap": score_gap,
        "preview_path": preview_str,
        "tags": normalize_tags(args.tags),
        "note": sanitize_untrusted_text(args.note or "", max_len=300),
    }

    try:
        resolved_log = append_feedback(Path(args.feedback_log), entry)
    except (ValueError, OSError) as exc:
        return _fail(str(exc))

    print(json.dumps({"status": "PASS", "feedback_log": str(resolved_log), "entry": entry}, indent=2))
    return 0


def cmd_summary(args: argparse.Namespace) -> int:
    try:
        entries = load_feedback(Path(args.feedback_log))
        result = build_summary(entries, modality=args.modality, limit=args.limit)
    except (ValueError, OSError) as exc:
        return _fail(str(exc))
    print(json.dumps(result, indent=2))
    return 0


def cmd_promote_candidates(args: argparse.Namespace) -> int:
    try:
        entries = load_feedback(Path(args.feedback_log))
        rejected_path = Path(args.rejected_patterns) if args.rejected_patterns else None
        result = find_promotion_candidates(
            entries,
            min_count=args.min_count,
            rejected_patterns_path=rejected_path,
        )
    except (ValueError, OSError) as exc:
        return _fail(str(exc))
    print(json.dumps(result, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    default_log = str(get_default_feedback_log())
    parser = argparse.ArgumentParser(description="Visual Craft human taste feedback logger")
    sub = parser.add_subparsers(dest="command", required=True)

    p_rec = sub.add_parser("record", help="Append a human taste rating")
    p_rec.add_argument("--slug", required=True)
    p_rec.add_argument("--modality", required=True, choices=list(VALID_MODALITIES))
    p_rec.add_argument("--verdict", required=True, choices=list(VALID_VERDICTS))
    p_rec.add_argument("--human-score", type=int, default=None)
    p_rec.add_argument("--judge-crea-ci", type=int, default=None)
    p_rec.add_argument("--preview-path", default=None)
    p_rec.add_argument("--tags", default="")
    p_rec.add_argument("--note", default="")
    p_rec.add_argument("--feedback-log", default=default_log)
    p_rec.set_defaults(func=cmd_record)

    p_sum = sub.add_parser("summary", help="Summarize taste anchors and judge gap")
    p_sum.add_argument("--feedback-log", default=default_log)
    p_sum.add_argument("--modality", choices=list(VALID_MODALITIES), default=None)
    p_sum.add_argument("--limit", type=int, default=10)
    p_sum.set_defaults(func=cmd_summary)

    p_prom = sub.add_parser("promote-candidates", help="List repeat dislike tags for review")
    p_prom.add_argument("--feedback-log", default=default_log)
    p_prom.add_argument("--min-count", type=int, default=2)
    p_prom.add_argument("--rejected-patterns", default=str(DEFAULT_REJECTED_PATTERNS))
    p_prom.set_defaults(func=cmd_promote_candidates)

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
