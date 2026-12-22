#!/usr/bin/env python3
"""Standby monthly health and judge-calibration check for visual-craft.

Runs zero-token checks (repo test suite + repeat-dislike promotion scan) on every
execution. Stays in standby mode while rated runs < --min-ratings (default 10),
and switches to active calibration drift reporting once threshold is reached or
--activate is passed. Never invokes paid LLM APIs directly.

Exit codes:
  0  STANDBY_OK / ACTIVE_OK
  1  FAIL (test failure, symlink/path violation, or corrupt feedback log)
  2  ACTIVE_DRIFT_WARN (active mode calibration drift detected)
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
from pathlib import Path
import subprocess
import sys
from typing import Any, Dict, List, Optional

from visual_craft.taste_feedback import (
    DEFAULT_REJECTED_PATTERNS,
    _finite_int_in_range,
    build_summary,
    find_promotion_candidates,
    get_default_feedback_log,
    load_feedback,
)
from visual_craft.vc_common import sanitize_untrusted_text, validate_no_symlink_path

DRIFT_AVG_GAP_THRESHOLD = 4.0
HIGH_SCORE_DISLIKE_CI = 22


def _minimal_env() -> Dict[str, str]:
    env: Dict[str, str] = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "TMPDIR": os.environ.get("TMPDIR", "/tmp"),
    }
    if "HOME" in os.environ:
        env["HOME"] = os.environ["HOME"]
    return env


def _run_tests() -> Dict[str, Any]:
    # Explicitly target the visual-craft repository's tests directory; never run pytest against caller CWD.
    repo_root = Path(__file__).resolve().parents[2]
    tests_dir = repo_root / "tests"
    if not tests_dir.is_dir():
        return {
            "ok": False,
            "exit_code": 1,
            "error": "Repository tests/ directory not found (installed without checkout); pass --skip-canaries",
        }
    try:
        root_resolved = validate_no_symlink_path(repo_root, must_exist=True, allowed_roots=())
        tests_resolved = validate_no_symlink_path(tests_dir, must_exist=True, allowed_roots=(root_resolved,))
    except (ValueError, FileNotFoundError) as exc:
        return {
            "ok": False,
            "exit_code": 1,
            "error": sanitize_untrusted_text(f"Invalid tests directory: {exc}", max_len=240),
        }

    test_file = tests_resolved / "test_visual_craft.py"
    if not test_file.is_file():
        return {
            "ok": False,
            "exit_code": 1,
            "error": "Expected test_visual_craft.py not found in repository tests/ directory",
        }

    cmd = [sys.executable, "-m", "pytest", "-q", str(tests_resolved)]
    try:
        res = subprocess.run(
            cmd,
            shell=False,
            cwd=str(root_resolved),
            stdin=subprocess.DEVNULL,
            env=_minimal_env(),
            capture_output=True,
            text=True,
            timeout=120,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {
            "ok": False,
            "exit_code": 1,
            "error": sanitize_untrusted_text(str(exc), max_len=240),
        }
    detail: Dict[str, Any] = {"ok": res.returncode == 0, "exit_code": res.returncode}
    if res.returncode != 0:
        detail["error"] = sanitize_untrusted_text((res.stderr or res.stdout)[-240:], max_len=240)
    return detail


def build_monthly_report(
    *,
    feedback_log: Path,
    rejected_patterns: Optional[Path],
    min_ratings: int = 10,
    activate: bool = False,
    skip_canaries: bool = False,
) -> tuple[int, Dict[str, Any]]:
    now_iso = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        resolved_log = validate_no_symlink_path(feedback_log, must_exist=False, allowed_suffixes=(".jsonl",))
        entries = load_feedback(resolved_log)
        summary = build_summary(entries, limit=max(len(entries), 10))
        promotions = find_promotion_candidates(
            entries,
            min_count=2,
            rejected_patterns_path=rejected_patterns,
        )
    except (ValueError, OSError) as exc:
        return 1, {
            "ts": now_iso,
            "status": "FAIL",
            "mode": "error",
            "error": sanitize_untrusted_text(str(exc), max_len=240),
        }

    test_result = {"ok": True, "skipped": True} if skip_canaries else _run_tests()
    rated_count = int(summary.get("rated_with_scores", 0))
    threshold = max(1, int(min_ratings))
    is_active = activate or rated_count >= threshold

    report: Dict[str, Any] = {
        "ts": now_iso,
        "feedback_log": str(resolved_log),
        "ratings_progress": f"{rated_count}/{threshold}",
        "total_ratings": summary.get("total_ratings", 0),
        "rated_with_scores": rated_count,
        "canary_check": test_result,
        "promotion_candidates": promotions.get("candidates", []),
    }

    if not test_result.get("ok"):
        report["mode"] = "active" if is_active else "standby"
        report["status"] = "FAIL"
        report["judge_drift_check"] = "aborted_test_failure"
        return 1, report

    if not is_active:
        report["mode"] = "standby"
        report["status"] = "STANDBY_OK"
        report["judge_drift_check"] = "skipped_standby_zero_tokens"
        report["calibration_drift_alert"] = False
        return 0, report

    gaps: List[int] = []
    high_score_dislikes: List[Dict[str, Any]] = []
    replay_previews: List[str] = []
    seen_previews = set()

    for entry in entries:
        h = _finite_int_in_range(entry.get("human_score"), 1, 30)
        j = _finite_int_in_range(entry.get("judge_crea_ci"), 6, 30)
        if h is not None and j is not None:
            gaps.append(j - h)
        verdict = str(entry.get("verdict", "")).lower()
        if verdict == "dislike" and j is not None and j >= HIGH_SCORE_DISLIKE_CI:
            high_score_dislikes.append({
                "slug": sanitize_untrusted_text(entry.get("slug", "unknown"), max_len=80),
                "modality": sanitize_untrusted_text(entry.get("modality", "unknown"), max_len=24),
                "judge_crea_ci": j,
                "human_score": h,
            })
        preview = entry.get("preview_path")
        if (
            isinstance(preview, str)
            and preview
            and (verdict in ("dislike", "mixed") or (h is not None and j is not None and abs(j - h) >= 4))
        ):
            clean_p = sanitize_untrusted_text(preview, max_len=300)
            if clean_p not in seen_previews:
                seen_previews.add(clean_p)
                replay_previews.append(clean_p)

    avg_gap: Optional[float] = round(sum(gaps) / len(gaps), 2) if gaps else None
    max_abs_gap: Optional[int] = max((abs(g) for g in gaps), default=None)
    drift_alert = bool(
        (avg_gap is not None and abs(avg_gap) >= DRIFT_AVG_GAP_THRESHOLD)
        or high_score_dislikes
    )

    report["mode"] = "active"
    report["status"] = "ACTIVE_DRIFT_WARN" if drift_alert else "ACTIVE_OK"
    report["judge_drift_check"] = "computed_from_logged_scores"
    report["avg_judge_minus_human_gap"] = avg_gap
    report["max_abs_gap"] = max_abs_gap
    report["high_score_dislikes"] = high_score_dislikes
    report["calibration_drift_alert"] = drift_alert
    report["replay_preview_paths"] = replay_previews
    return (2 if drift_alert else 0), report


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Visual Craft standby monthly health & calibration check")
    parser.add_argument("--feedback-log", default=str(get_default_feedback_log()))
    parser.add_argument("--rejected-patterns", default=str(DEFAULT_REJECTED_PATTERNS))
    parser.add_argument("--min-ratings", type=int, default=10)
    parser.add_argument("--activate", action="store_true", help="Force active mode below --min-ratings")
    parser.add_argument("--skip-canaries", action="store_true", help="Skip running pytest subprocess")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    rejected = Path(args.rejected_patterns) if args.rejected_patterns else None
    rc, report = build_monthly_report(
        feedback_log=Path(args.feedback_log),
        rejected_patterns=rejected,
        min_ratings=args.min_ratings,
        activate=bool(args.activate),
        skip_canaries=bool(args.skip_canaries),
    )
    print(json.dumps(report, indent=2))
    return rc


if __name__ == "__main__":
    sys.exit(main())
