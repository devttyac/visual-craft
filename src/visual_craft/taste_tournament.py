#!/usr/bin/env python3
"""Zero-token local A/B taste tournament for visual-craft.

Generates realistic side-by-side HTML/CSS preview cards directly from
style-catalog.yaml (0 LLM tokens, $0.00 spend, zero external requests),
serves a hardened localhost-only swipe interface (127.0.0.1 ephemeral port),
or exports/imports static offline HTML/JSON, and writes picks atomically into
taste-feedback.jsonl via visual_craft.taste_feedback.append_feedback_batch.

Pure Python stdlib so it runs cleanly under `python3 -I -B`.
"""

from __future__ import annotations

import argparse
import base64
from collections import Counter
import datetime as dt
import hashlib
import hmac
import html
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import random
import re
import secrets
import stat
import sys
import tempfile
import threading
import unicodedata
from typing import Any, Dict, List, Optional, Set, Tuple
import webbrowser

from visual_craft.taste_feedback import (
    DEFAULT_REJECTED_PATTERNS,
    _normalize_single_tag,
    _reject_non_finite,
    append_feedback_batch,
    find_promotion_candidates,
    get_default_feedback_log,
)
from visual_craft.vc_common import sanitize_untrusted_text, validate_no_symlink_path

DATA_DIR = Path(__file__).resolve().parent / "data"
DEFAULT_CATALOG = DATA_DIR / "style-catalog.yaml"
VALID_MODALITIES = ("ui", "deck")
MAX_CATALOG_BYTES = 2 * 1024 * 1024
MAX_SUBMIT_BYTES = 65536
MIN_ROUNDS = 1
MAX_ROUNDS = 16
MIN_TIMEOUT = 10
MAX_TIMEOUT = 900
VALID_WINNERS = ("a", "b", "neither", "skip")

POSITIVE_CHIPS: Tuple[str, ...] = ("crisp-hierarchy", "warm-contrast", "airy-spacing")
NEGATIVE_CHIPS: Tuple[str, ...] = ("low-contrast", "cramped-layout", "too-busy")
REASON_CHIPS: Tuple[str, ...] = (*POSITIVE_CHIPS, *NEGATIVE_CHIPS)
_POSITIVE_SET = frozenset(POSITIVE_CHIPS)
_NEGATIVE_SET = frozenset(NEGATIVE_CHIPS)
_ALL_CHIPS_SET = frozenset(REASON_CHIPS)

POLARITY_STYLES: Dict[str, Dict[str, str]] = {
    "warm-paper-light": {"bg": "#faf6f0", "surface": "#ffffff", "fg": "#1e1b18", "muted": "#625a50", "border": "#e3dbd0"},
    "cool-editorial-light": {"bg": "#f4f6f8", "surface": "#ffffff", "fg": "#16202a", "muted": "#52606d", "border": "#d9e2ec"},
    "crisp-gallery-white": {"bg": "#ffffff", "surface": "#f7f7f5", "fg": "#141414", "muted": "#595959", "border": "#e5e5e0"},
    "tinted-stone-light": {"bg": "#f1efe9", "surface": "#faf9f5", "fg": "#24221f", "muted": "#5d5852", "border": "#d8d3c9"},
    "slate-stone-light": {"bg": "#edf0f3", "surface": "#f9fafb", "fg": "#1c2430", "muted": "#526071", "border": "#d1d8e0"},
    "high-contrast-ink-dark": {"bg": "#111214", "surface": "#1a1d21", "fg": "#f5f4f0", "muted": "#a8acb3", "border": "#2d3138"},
    "obsidian-high-contrast-dark": {"bg": "#0e0f12", "surface": "#17191f", "fg": "#f7f6f2", "muted": "#a3a8b5", "border": "#2a2e38"},
    "deep-forest-dark": {"bg": "#101a16", "surface": "#172520", "fg": "#eef3ef", "muted": "#9cb2a6", "border": "#273b33"},
}

ACCENT_STYLES: Dict[str, Dict[str, str]] = {
    "warm-ochre-charcoal-oklch": {"accent": "#b86b24", "accent2": "#2c2825"},
    "deep-teal-stone-oklch": {"accent": "#126b6e", "accent2": "#4f6266"},
    "cobalt-paper-terracotta-oklch": {"accent": "#2354a6", "accent2": "#b8553a"},
    "forest-sage-cream-oklch": {"accent": "#2d6a4f", "accent2": "#6b8f71"},
    "obsidian-amber-chalk-oklch": {"accent": "#c9831b", "accent2": "#3a3630"},
    "ink-terracotta-paper-oklch": {"accent": "#b44c33", "accent2": "#2d2a26"},
    "navy-brass-ivory-oklch": {"accent": "#243b6b", "accent2": "#b08a3e"},
    "charcoal-emerald-mist-oklch": {"accent": "#1e7a5a", "accent2": "#47555e"},
    "graphite-cobalt-chalk-oklch": {"accent": "#2d60b5", "accent2": "#525866"},
}

TYPE_STYLES: Dict[str, Dict[str, str]] = {
    "newsreader-plus-jakarta-jetbrains": {"display": "Georgia, 'Times New Roman', serif", "body": "-apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif", "mono": "ui-monospace, Menlo, monospace"},
    "fraunces-manrope-ibm-plex-mono": {"display": "Palatino, 'Book Antiqua', serif", "body": "'Avenir Next', 'Segoe UI', sans-serif", "mono": "ui-monospace, Menlo, monospace"},
    "instrument-serif-work-sans-fira-code": {"display": "Iowan Old Style, Georgia, serif", "body": "system-ui, -apple-system, sans-serif", "mono": "ui-monospace, Menlo, monospace"},
    "space-grotesk-ibm-plex-sans-mono": {"display": "'Avenir Next', 'Helvetica Neue', sans-serif", "body": "-apple-system, BlinkMacSystemFont, sans-serif", "mono": "ui-monospace, Menlo, monospace"},
    "source-serif-4-dm-sans-mono": {"display": "Georgia, serif", "body": "'Helvetica Neue', Arial, sans-serif", "mono": "ui-monospace, Menlo, monospace"},
    "georgia-helvetica-neue-courier": {"display": "Georgia, serif", "body": "'Helvetica Neue', Arial, sans-serif", "mono": "'Courier New', monospace"},
    "avenir-next-palatino-menlo": {"display": "'Avenir Next', sans-serif", "body": "Palatino, Georgia, serif", "mono": "Menlo, monospace"},
    "charter-gill-sans-consolas": {"display": "Charter, Georgia, serif", "body": "'Gill Sans', system-ui, sans-serif", "mono": "ui-monospace, monospace"},
    "optima-franklin-gothic-mono": {"display": "Optima, 'Avenir Next', sans-serif", "body": "system-ui, sans-serif", "mono": "ui-monospace, Menlo, monospace"},
}

DENSITY_STYLES: Dict[str, Dict[str, str]] = {
    "editorial-airy": {"pad": "22px", "gap": "14px", "fs": "13px", "title": "22px"},
    "balanced-analytical": {"pad": "16px", "gap": "10px", "fs": "12px", "title": "19px"},
    "dense-telemetry": {"pad": "11px", "gap": "6px", "fs": "11px", "title": "16px"},
    "typographic-minimal": {"pad": "24px", "gap": "16px", "fs": "13px", "title": "24px"},
    "keynote-sparse": {"pad": "26px", "gap": "18px", "fs": "13px", "title": "24px"},
    "executive-balanced": {"pad": "18px", "gap": "12px", "fs": "12px", "title": "20px"},
    "board-analytical": {"pad": "12px", "gap": "8px", "fs": "11px", "title": "17px"},
    "narrative-editorial": {"pad": "22px", "gap": "14px", "fs": "13px", "title": "22px"},
}

_DEFAULT_POLARITY = POLARITY_STYLES["warm-paper-light"]
_DEFAULT_ACCENT = ACCENT_STYLES["cobalt-paper-terracotta-oklch"]
_DEFAULT_TYPE = TYPE_STYLES["source-serif-4-dm-sans-mono"]
_DEFAULT_DENSITY = DENSITY_STYLES["balanced-analytical"]
_SAFE_KEY_RE = re.compile(r"^[a-z0-9_]+$")


def _no_dup_pairs_hook(items: List[Tuple[str, Any]]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for k, v in items:
        if k in out:
            raise ValueError(f"Duplicate JSON key refused: {k!r}")
        out[k] = v
    return out


def _strict_json_no_dupes(raw: str) -> Any:
    return json.loads(raw, parse_constant=_reject_non_finite, object_pairs_hook=_no_dup_pairs_hook)


def _safe_json_for_script(obj: Any) -> str:
    raw = json.dumps(obj, ensure_ascii=True, allow_nan=False)
    return raw.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


def _pairs_digest(pairs: List[Dict[str, Any]]) -> str:
    canonical = json.dumps(pairs, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _parse_catalog_yaml_stdlib(text: str) -> Dict[str, Dict[str, List[str]]]:
    """Parse modalities.<modality>.<axis> YAML bullet lists using stdlib only."""
    modalities: Dict[str, Dict[str, List[str]]] = {}
    in_modalities = False
    cur_mod: Optional[str] = None
    cur_axis: Optional[str] = None

    for raw_line in text.splitlines():
        if raw_line.startswith("\t"):
            cur_mod = None
            cur_axis = None
            continue
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        indent = len(raw_line) - len(raw_line.lstrip(" "))
        if indent == 0:
            in_modalities = stripped == "modalities:"
            cur_mod = None
            cur_axis = None
            continue
        if not in_modalities:
            continue
        if indent == 2 and stripped.endswith(":"):
            mod_name = stripped[:-1].strip()
            if _SAFE_KEY_RE.match(mod_name):
                cur_mod = mod_name
                modalities.setdefault(cur_mod, {})
            else:
                cur_mod = None
            cur_axis = None
        elif indent == 4 and cur_mod and stripped.endswith(":"):
            axis_name = stripped[:-1].strip()
            if _SAFE_KEY_RE.match(axis_name):
                cur_axis = axis_name
                modalities[cur_mod].setdefault(cur_axis, [])
            else:
                cur_axis = None
        elif indent >= 6 and cur_mod and cur_axis and stripped.startswith("- "):
            raw_val = stripped[2:].split("#", 1)[0].strip().strip("'\"")
            val = _normalize_single_tag(raw_val)
            if val:
                modalities[cur_mod][cur_axis].append(val)
        else:
            cur_axis = None
    return modalities


def load_style_catalog(
    catalog_path: Path,
    *,
    allowed_roots: Optional[Tuple[Path, ...]] = None,
) -> Dict[str, Dict[str, List[str]]]:
    roots = allowed_roots
    if roots is None and os.path.abspath(str(catalog_path)) == os.path.abspath(str(DEFAULT_CATALOG)):
        roots = (DATA_DIR,)
    resolved = validate_no_symlink_path(
        catalog_path,
        must_exist=True,
        allowed_suffixes=(".yaml", ".yml"),
        allowed_roots=roots,
    )
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(str(resolved), flags)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise ValueError(f"Non-regular catalog refused: {resolved.name}")
        if st.st_size > MAX_CATALOG_BYTES:
            raise ValueError(f"Catalog exceeds {MAX_CATALOG_BYTES}-byte cap")
        with os.fdopen(fd, "r", encoding="utf-8") as fh:
            fd = -1
            raw_text = fh.read(MAX_CATALOG_BYTES + 1)
        if len(raw_text.encode("utf-8")) > MAX_CATALOG_BYTES:
            raise ValueError(f"Catalog exceeds {MAX_CATALOG_BYTES}-byte cap")
    finally:
        if fd >= 0:
            os.close(fd)
    parsed = _parse_catalog_yaml_stdlib(raw_text)
    if not parsed:
        raise ValueError("No modality axes found in style catalog")
    return parsed


def _differing_axes(axes_a: Dict[str, str], axes_b: Dict[str, str]) -> List[str]:
    return sorted(k for k in axes_a if axes_a.get(k) != axes_b.get(k))


def generate_pairs(
    catalog: Dict[str, Dict[str, List[str]]],
    modality: str = "ui",
    rounds: int = 8,
    seed: Optional[int] = None,
) -> List[Dict[str, Any]]:
    if modality not in VALID_MODALITIES:
        raise ValueError(f"Unsupported modality for taste-quiz: {modality!r} (expected ui or deck)")
    if isinstance(rounds, bool) or not isinstance(rounds, int) or not (MIN_ROUNDS <= rounds <= MAX_ROUNDS):
        raise ValueError(f"rounds must be an int between {MIN_ROUNDS} and {MAX_ROUNDS}")

    mod_axes = catalog.get(modality)
    if not mod_axes or len(mod_axes) < 2:
        raise ValueError(f"Catalog missing sufficient axes for modality {modality!r}")
    axis_names = sorted(k for k, vals in mod_axes.items() if vals)
    if len(axis_names) < 2:
        raise ValueError(f"Catalog needs at least 2 populated axes for modality {modality!r}")

    rng = random.Random(seed)
    pairs: List[Dict[str, Any]] = []
    seen_pairs: Set[Tuple[Tuple[Tuple[str, str], ...], Tuple[Tuple[str, str], ...]]] = set()

    for idx in range(rounds):
        chosen_a: Dict[str, str] = {}
        chosen_b: Dict[str, str] = {}
        for attempt in range(40):
            chosen_a = {k: rng.choice(mod_axes[k]) for k in axis_names}
            chosen_b = {k: rng.choice(mod_axes[k]) for k in axis_names}
            diff = _differing_axes(chosen_a, chosen_b)
            if len(diff) < 2:
                for k in axis_names:
                    if len(diff) >= 2:
                        break
                    if k in diff:
                        continue
                    options = [v for v in mod_axes[k] if v != chosen_a[k]]
                    if options:
                        chosen_b[k] = rng.choice(options)
                        diff = _differing_axes(chosen_a, chosen_b)
            sig = (tuple(sorted(chosen_a.items())), tuple(sorted(chosen_b.items())))
            rev_sig = (sig[1], sig[0])
            if len(diff) >= 2 and (attempt == 39 or (sig not in seen_pairs and rev_sig not in seen_pairs)):
                seen_pairs.add(sig)
                break
        if len(_differing_axes(chosen_a, chosen_b)) < 2:
            raise ValueError("Unable to sample 2 distinct axes from style catalog")
        pairs.append({
            "round_index": idx,
            "card_a": {"id": f"r{idx + 1}-a", "axes": chosen_a},
            "card_b": {"id": f"r{idx + 1}-b", "axes": chosen_b},
            "diff_axes": _differing_axes(chosen_a, chosen_b),
        })
    return pairs


def _card_style_tokens(axes: Dict[str, str]) -> Dict[str, str]:
    pol = POLARITY_STYLES.get(axes.get("polarity", ""), _DEFAULT_POLARITY)
    acc = ACCENT_STYLES.get(axes.get("chromatic_temperature", ""), _DEFAULT_ACCENT)
    typ = TYPE_STYLES.get(axes.get("typography_pairing", ""), _DEFAULT_TYPE)
    den = DENSITY_STYLES.get(axes.get("visual_density", ""), _DEFAULT_DENSITY)
    return {**pol, **acc, **typ, **den}


def render_tournament_html(
    pairs: List[Dict[str, Any]],
    modality: str,
    *,
    seed: int,
    session_token: str,
    script_nonce: str,
    static_mode: bool = False,
) -> str:
    safe_modality = html.escape(modality, quote=True)
    safe_nonce = html.escape(script_nonce, quote=True)
    digest = _pairs_digest(pairs)

    payload_pairs: List[Dict[str, Any]] = []
    for p in pairs:
        payload_pairs.append({
            "round_index": p["round_index"],
            "diff_axes": p["diff_axes"],
            "card_a": {
                "id": p["card_a"]["id"],
                "axes": p["card_a"]["axes"],
                "tokens": _card_style_tokens(p["card_a"]["axes"]),
            },
            "card_b": {
                "id": p["card_b"]["id"],
                "axes": p["card_b"]["axes"],
                "tokens": _card_style_tokens(p["card_b"]["axes"]),
            },
        })

    data_json = _safe_json_for_script({
        "modality": modality,
        "seed": seed,
        "rounds": len(pairs),
        "pairsSha256": digest,
        "staticMode": static_mode,
        "token": "" if static_mode else session_token,
        "chips": list(REASON_CHIPS),
        "pairs": payload_pairs,
    })

    script_body = f"""
(function() {{
  "use strict";
  const PAYLOAD = {data_json};
  const state = {{ idx: 0, choices: [], selectedTags: new Set(), submitted: false }};

  const progressEl = document.getElementById("progress");
  const quizArea = document.getElementById("quiz-area");
  const doneArea = document.getElementById("done-area");
  const chipsEl = document.getElementById("chips");
  const noteEl = document.getElementById("note-input");

  function el(tag, className, text) {{
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }}

  function renderPreview(container, metaEl, card) {{
    const t = card.tokens;
    const arch = card.axes.layout_archetype || "";
    metaEl.textContent = (card.axes.polarity || "") + " | " + (card.axes.visual_density || "");
    container.textContent = "";
    container.style.background = t.bg;
    container.style.color = t.fg;
    container.style.padding = t.pad;
    container.style.gap = t.gap;
    container.style.fontFamily = t.body;
    container.style.fontSize = t.fs;

    const bar = el("div", "preview-bar");
    const brand = el("div");
    const dot = el("span", "preview-dot");
    dot.style.background = t.accent;
    brand.appendChild(dot);
    brand.appendChild(document.createTextNode(PAYLOAD.modality === "deck" ? "Executive Brief" : "Workspace"));
    const tag = el("span", "", card.axes.chromatic_temperature || "");
    tag.style.color = t.muted;
    tag.style.fontFamily = t.mono;
    tag.style.fontSize = "10px";
    bar.appendChild(brand);
    bar.appendChild(tag);
    container.appendChild(bar);

    const title = el("h2", "preview-title", PAYLOAD.modality === "deck" ? "Quarterly Risk Posture" : "Operations Overview");
    title.style.fontFamily = t.display;
    title.style.fontSize = t.title;
    container.appendChild(title);

    const sub = el("p", "preview-sub", PAYLOAD.modality === "deck" ? "Key controls verified across three operating zones." : "Active jobs, latency trends, and exceptions at a glance.");
    sub.style.color = t.muted;
    container.appendChild(sub);

    const body = el("div", "preview-body");
    if (arch.includes("rail") || arch.includes("sidebar") || arch.includes("master")) {{
      body.classList.add("rail");
    }} else if (arch.includes("split") || arch.includes("bento") || arch.includes("matrix")) {{
      body.classList.add("split");
    }} else {{
      body.classList.add("stack");
    }}

    const leftBox = el("div", "box");
    leftBox.style.background = t.surface;
    leftBox.style.border = "1px solid " + t.border;
    const kpi = el("div", "kpi", "94.2%");
    kpi.style.color = t.accent;
    kpi.style.fontFamily = t.display;
    const kLabel = el("div", "", "Verified pass rate");
    kLabel.style.color = t.muted;
    leftBox.appendChild(kpi);
    leftBox.appendChild(kLabel);
    body.appendChild(leftBox);

    const rightBox = el("div", "box");
    rightBox.style.background = t.surface;
    rightBox.style.border = "1px solid " + t.border;
    const rTitle = el("div", "", PAYLOAD.modality === "deck" ? "Next Milestone" : "Recent Signals");
    rTitle.style.fontWeight = "600";
    rTitle.style.marginBottom = "6px";
    const rLine1 = el("div", "", "Token contrast check: PASS");
    rLine1.style.fontFamily = t.mono;
    rLine1.style.fontSize = "10px";
    rLine1.style.color = t.muted;
    const rLine2 = el("div", "", "Layout rhythm: " + (arch || "balanced"));
    rLine2.style.fontFamily = t.mono;
    rLine2.style.fontSize = "10px";
    rLine2.style.color = t.muted;
    rightBox.appendChild(rTitle);
    rightBox.appendChild(rLine1);
    rightBox.appendChild(rLine2);
    body.appendChild(rightBox);

    container.appendChild(body);
  }}

  function renderChips() {{
    chipsEl.textContent = "";
    chipsEl.appendChild(el("span", "meta", "Reasons (optional):"));
    for (const c of PAYLOAD.chips) {{
      const btn = el("button", "chip" + (state.selectedTags.has(c) ? " active" : ""), c);
      btn.type = "button";
      btn.addEventListener("click", () => {{
        if (state.selectedTags.has(c)) state.selectedTags.delete(c);
        else state.selectedTags.add(c);
        renderChips();
      }});
      chipsEl.appendChild(btn);
    }}
  }}

  function renderRound() {{
    if (state.idx >= PAYLOAD.pairs.length) {{
      finish();
      return;
    }}
    const pair = PAYLOAD.pairs[state.idx];
    progressEl.textContent = "Round " + (state.idx + 1) + " of " + PAYLOAD.pairs.length;
    renderPreview(document.getElementById("prev-a"), document.getElementById("meta-a"), pair.card_a);
    renderPreview(document.getElementById("prev-b"), document.getElementById("meta-b"), pair.card_b);
    renderChips();
  }}

  function choose(winner) {{
    if (state.submitted || state.idx >= PAYLOAD.pairs.length) return;
    const pair = PAYLOAD.pairs[state.idx];
    state.choices.push({{
      round_index: pair.round_index,
      winner: winner,
      tags: Array.from(state.selectedTags),
      note: (noteEl.value || "").trim().slice(0, 240)
    }});
    state.selectedTags.clear();
    noteEl.value = "";
    state.idx += 1;
    renderRound();
  }}

  function showDone(title, summaryObj, isStatic) {{
    quizArea.classList.add("hidden");
    doneArea.classList.remove("hidden");
    doneArea.textContent = "";
    doneArea.appendChild(el("h2", "", title));
    if (isStatic) {{
      doneArea.appendChild(el("p", "meta", "Offline export downloaded as taste-quiz-results.json (seed " + PAYLOAD.seed + "). Import with --modality " + PAYLOAD.modality + " --rounds " + PAYLOAD.rounds + " --seed " + PAYLOAD.seed + " --import-results."));
      return;
    }}
    doneArea.appendChild(el("p", "meta", "Recorded " + summaryObj.entries_recorded + " entries across " + summaryObj.rounds_completed + " rounds. You can close this tab."));
    const winHead = el("h3", "", "Top winning styles");
    doneArea.appendChild(winHead);
    const winWrap = el("div");
    for (const item of (summaryObj.winning_axes || []).slice(0, 8)) {{
      winWrap.appendChild(el("span", "pill", item.tag + " (" + item.count + ")"));
    }}
    doneArea.appendChild(winWrap);
  }}

  function finish() {{
    if (state.submitted) return;
    state.submitted = true;
    progressEl.textContent = "Complete";
    const body = {{
      modality: PAYLOAD.modality,
      seed: PAYLOAD.seed,
      rounds: PAYLOAD.rounds,
      pairs_sha256: PAYLOAD.pairsSha256,
      choices: state.choices
    }};
    if (PAYLOAD.staticMode) {{
      const blob = new Blob([JSON.stringify(body, null, 2)], {{ type: "application/json" }});
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = "taste-quiz-results.json";
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
      showDone("Results exported", null, true);
      return;
    }}
    fetch("/submit", {{
      method: "POST",
      headers: {{ "Content-Type": "application/json", "X-VC-Token": PAYLOAD.token }},
      body: JSON.stringify(body)
    }}).then(r => r.json().then(j => ({{ ok: r.ok, data: j }})))
      .then(res => {{
        if (!res.ok) {{
          showDone("Submit failed: " + (res.data.error || "error"), {{ entries_recorded: 0, rounds_completed: 0, winning_axes: [] }}, false);
          return;
        }}
        showDone("Taste preferences saved", res.data, false);
      }})
      .catch(() => showDone("Connection error while saving results", {{ entries_recorded: 0, rounds_completed: 0, winning_axes: [] }}, false));
  }}

  document.getElementById("pick-a").addEventListener("click", () => choose("a"));
  document.getElementById("pick-b").addEventListener("click", () => choose("b"));
  document.getElementById("btn-a").addEventListener("click", () => choose("a"));
  document.getElementById("btn-b").addEventListener("click", () => choose("b"));
  document.getElementById("btn-neither").addEventListener("click", () => choose("neither"));
  document.getElementById("btn-skip").addEventListener("click", () => choose("skip"));
  document.addEventListener("keydown", (e) => {{
    if (document.activeElement === noteEl) return;
    if (e.key === "ArrowLeft") {{ e.preventDefault(); choose("a"); }}
    else if (e.key === "ArrowRight") {{ e.preventDefault(); choose("b"); }}
    else if (e.key === "ArrowDown") {{ e.preventDefault(); choose("neither"); }}
    else if (e.key === " ") {{ e.preventDefault(); choose("skip"); }}
  }});

  renderRound();
}})();
"""

    if static_mode:
        script_hash = base64.b64encode(hashlib.sha256(script_body.encode("utf-8")).digest()).decode("ascii")
        meta_csp = html.escape(
            f"default-src 'none'; style-src 'unsafe-inline'; script-src 'sha256-{script_hash}'; "
            "connect-src 'none'; base-uri 'none'; form-action 'none'",
            quote=True,
        )
        script_tag = f"<script>{script_body}</script>"
    else:
        meta_csp = html.escape(
            f"default-src 'none'; style-src 'unsafe-inline'; script-src 'nonce-{script_nonce}'; "
            "connect-src 'self'; base-uri 'none'; form-action 'self'",
            quote=True,
        )
        script_tag = f'<script nonce="{safe_nonce}">{script_body}</script>'

    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="{meta_csp}">
<meta name="referrer" content="no-referrer">
<title>visual-craft taste quiz ({safe_modality})</title>
<style>
  :root {{ color-scheme: dark; }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
    background: #121316; color: #f4f3ef; padding: 20px;
  }}
  .wrap {{ max-width: 1180px; margin: 0 auto; }}
  header {{ display: flex; justify-content: space-between; align-items: baseline; gap: 12px; margin-bottom: 16px; }}
  h1 {{ margin: 0; font-size: 20px; font-weight: 650; }}
  .meta {{ color: #9ea4ae; font-size: 13px; }}
  .grid {{ display: grid; grid-template-columns: 1fr 1fr; gap: 18px; }}
  @media (max-width: 820px) {{ .grid {{ grid-template-columns: 1fr; }} }}
  .card-shell {{
    border: 2px solid #2b2f36; border-radius: 14px; overflow: hidden;
    background: #1a1d22; transition: border-color 120ms ease;
    cursor: pointer; display: flex; flex-direction: column;
  }}
  .card-shell:hover, .card-shell:focus-visible {{ border-color: #d49444; outline: none; }}
  .card-label {{
    display: flex; justify-content: space-between; align-items: center;
    padding: 8px 14px; font-size: 12px; color: #c5cad3; background: #1e2128;
    border-bottom: 1px solid #2b2f36;
  }}
  .preview {{ flex: 1; min-height: 290px; display: flex; flex-direction: column; }}
  .preview-bar {{ display: flex; justify-content: space-between; align-items: center; margin-bottom: 10px; }}
  .preview-dot {{ width: 9px; height: 9px; border-radius: 99px; display: inline-block; margin-right: 6px; }}
  .preview-title {{ margin: 0 0 8px 0; line-height: 1.15; letter-spacing: -0.02em; }}
  .preview-sub {{ margin: 0 0 12px 0; line-height: 1.4; }}
  .preview-body {{ display: grid; gap: 10px; flex: 1; }}
  .preview-body.split {{ grid-template-columns: 1.35fr 1fr; }}
  .preview-body.rail {{ grid-template-columns: 96px 1fr; }}
  .preview-body.stack {{ grid-template-columns: 1fr; }}
  .box {{ border-radius: 8px; padding: 10px 12px; }}
  .kpi {{ font-size: 20px; font-weight: 700; margin-bottom: 2px; }}
  .chip-row {{ display: flex; flex-wrap: wrap; gap: 8px; margin: 16px 0 12px; align-items: center; }}
  .chip {{
    border: 1px solid #353a44; background: #1b1e24; color: #d5d9e0;
    border-radius: 99px; padding: 6px 12px; font-size: 12px; cursor: pointer;
  }}
  .chip.active {{ border-color: #d49444; background: #362819; color: #ffdda8; }}
  .controls {{ display: flex; flex-wrap: wrap; gap: 10px; align-items: center; }}
  button.act {{
    border: 1px solid #3b404c; background: #22262e; color: #f4f3ef;
    padding: 9px 14px; border-radius: 8px; font-size: 13px; cursor: pointer; font-weight: 600;
  }}
  button.act.primary {{ background: #b86b24; border-color: #d4893f; color: #fff; }}
  input.note {{
    flex: 1; min-width: 220px; padding: 9px 12px; border-radius: 8px;
    border: 1px solid #353a44; background: #17191e; color: #f4f3ef; font-size: 13px;
  }}
  .summary {{
    margin-top: 20px; padding: 18px; border: 1px solid #2b2f36;
    border-radius: 12px; background: #1a1d22;
  }}
  .pill {{
    display: inline-block; padding: 3px 9px; margin: 3px 4px 3px 0;
    border-radius: 6px; background: #242933; color: #e2e6ed; font-size: 12px;
  }}
  .hidden {{ display: none; }}
</style>
</head>
<body>
<div class="wrap">
  <header>
    <h1>visual-craft taste quiz ({safe_modality})</h1>
    <div class="meta" id="progress">Round 1</div>
  </header>
  <div id="quiz-area">
    <div class="grid">
      <div class="card-shell" id="pick-a" tabindex="0" role="button" aria-label="Pick option A">
        <div class="card-label"><span>Option A [Left Arrow]</span><span id="meta-a"></span></div>
        <div class="preview" id="prev-a"></div>
      </div>
      <div class="card-shell" id="pick-b" tabindex="0" role="button" aria-label="Pick option B">
        <div class="card-label"><span>Option B [Right Arrow]</span><span id="meta-b"></span></div>
        <div class="preview" id="prev-b"></div>
      </div>
    </div>
    <div class="chip-row" id="chips"></div>
    <div class="controls">
      <button class="act primary" id="btn-a">Pick A (&larr;)</button>
      <button class="act primary" id="btn-b">Pick B (&rarr;)</button>
      <button class="act" id="btn-neither">Dislike both (&darr;)</button>
      <button class="act" id="btn-skip">Skip (Space)</button>
      <input class="note" id="note-input" maxlength="240" placeholder="Optional 1-line note (why you picked or disliked)">
    </div>
  </div>
  <div id="done-area" class="summary hidden"></div>
</div>
{script_tag}
</body>
</html>
"""


def _validate_choices_payload(
    payload: Any,
    pairs: List[Dict[str, Any]],
    expected_modality: str,
    *,
    expected_seed: Optional[int] = None,
    require_modality: bool = False,
) -> List[Dict[str, Any]]:
    if not isinstance(payload, dict):
        raise ValueError("Payload must be a JSON object")

    expected_digest = _pairs_digest(pairs)
    mod_val = payload.get("modality")
    if mod_val is None:
        if require_modality:
            raise ValueError("Payload missing required modality field")
    elif mod_val != expected_modality:
        raise ValueError(f"Modality mismatch: payload has {mod_val!r}, expected {expected_modality!r}")

    rounds_val = payload.get("rounds")
    if require_modality and rounds_val is None:
        raise ValueError("Payload missing required rounds field")
    if rounds_val is not None:
        if isinstance(rounds_val, bool) or not isinstance(rounds_val, int) or rounds_val != len(pairs):
            raise ValueError(f"Rounds mismatch: payload has {rounds_val!r}, expected {len(pairs)}")

    seed_val = payload.get("seed")
    if expected_seed is not None:
        if require_modality and seed_val is None:
            raise ValueError("Payload missing required seed field")
        if seed_val is not None and (
            isinstance(seed_val, bool) or not isinstance(seed_val, int) or seed_val != expected_seed
        ):
            raise ValueError(f"Seed mismatch: payload has {seed_val!r}, expected {expected_seed}")

    digest_val = payload.get("pairs_sha256")
    if require_modality and digest_val is None:
        raise ValueError("Payload missing required pairs_sha256 field")
    if digest_val is not None:
        if not isinstance(digest_val, str) or not hmac.compare_digest(
            digest_val.encode("utf-8"), expected_digest.encode("utf-8")
        ):
            raise ValueError("pairs_sha256 mismatch: results do not match generated rounds")

    choices = payload.get("choices")
    if not isinstance(choices, list):
        raise ValueError("choices must be a JSON list")
    if not choices:
        raise ValueError("choices must not be empty")
    if len(choices) > len(pairs):
        raise ValueError("Too many choices for tournament rounds")

    validated: List[Dict[str, Any]] = []
    seen_indices: Set[int] = set()
    for item in choices:
        if not isinstance(item, dict):
            raise ValueError("Each choice must be a JSON object")
        ridx = item.get("round_index")
        if isinstance(ridx, bool) or not isinstance(ridx, int) or not (0 <= ridx < len(pairs)):
            raise ValueError(f"Invalid round_index: {ridx!r}")
        if ridx in seen_indices:
            raise ValueError(f"Duplicate round_index: {ridx}")
        seen_indices.add(ridx)

        winner = item.get("winner")
        if winner not in VALID_WINNERS:
            raise ValueError(f"Invalid winner: {winner!r}")

        raw_tags = item.get("tags", [])
        if not isinstance(raw_tags, list):
            raise ValueError("tags must be a list")
        tags: List[str] = []
        seen_t: Set[str] = set()
        for rt in raw_tags:
            if not isinstance(rt, str):
                continue
            nt = _normalize_single_tag(rt)
            if nt not in _ALL_CHIPS_SET:
                raise ValueError(f"Unrecognized reason chip: {nt!r}")
            if nt not in seen_t:
                seen_t.add(nt)
                tags.append(nt)
            if len(tags) >= len(REASON_CHIPS):
                break

        raw_note = item.get("note", "")
        pre_trimmed = unicodedata.normalize("NFKC", raw_note[:512]) if isinstance(raw_note, str) else ""
        pre_trimmed = re.sub(r"!+\[", "[", pre_trimmed.replace("|", " "))
        note = sanitize_untrusted_text(pre_trimmed, max_len=240)
        validated.append({
            "round_index": ridx,
            "winner": winner,
            "tags": tags,
            "note": note,
        })
    return validated


def record_tournament_results(
    pairs: List[Dict[str, Any]],
    choices: List[Dict[str, Any]],
    modality: str,
    feedback_log: Path,
    rejected_patterns: Optional[Path] = None,
) -> Dict[str, Any]:
    now_iso = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    pair_by_idx = {p["round_index"]: p for p in pairs}
    win_counter: Counter[str] = Counter()
    lose_counter: Counter[str] = Counter()
    batch: List[Dict[str, Any]] = []
    rounds_completed = 0

    for ch in choices:
        winner = ch["winner"]
        if winner == "skip":
            continue
        pair = pair_by_idx.get(ch["round_index"])
        if pair is None:
            continue
        rounds_completed += 1
        pos_tags = [t for t in ch["tags"] if t in _POSITIVE_SET]
        neg_tags = [t for t in ch["tags"] if t in _NEGATIVE_SET]
        user_note = ch["note"]
        diff_axes = pair["diff_axes"]
        axes_a = pair["card_a"]["axes"]
        axes_b = pair["card_b"]["axes"]
        slug_base = sanitize_untrusted_text(f"ab-{modality}-r{ch['round_index'] + 1}", max_len=64)

        def _axis_tags(axes: Dict[str, str], extra_tags: List[str]) -> List[str]:
            out: List[str] = []
            seen: Set[str] = set()
            for ax in diff_axes:
                val = _normalize_single_tag(axes.get(ax, ""))
                if val and val not in seen:
                    seen.add(val)
                    out.append(val)
            for t in extra_tags:
                if t and t not in seen:
                    seen.add(t)
                    out.append(t)
            return out[:12]

        if winner in ("a", "b"):
            w_axes = axes_a if winner == "a" else axes_b
            l_axes = axes_b if winner == "a" else axes_a
            w_tags = _axis_tags(w_axes, pos_tags)
            l_tags = _axis_tags(l_axes, neg_tags)
            for ax in diff_axes:
                wv = _normalize_single_tag(w_axes.get(ax, ""))
                lv = _normalize_single_tag(l_axes.get(ax, ""))
                if wv:
                    win_counter[wv] += 1
                if lv:
                    lose_counter[lv] += 1

            batch.append({
                "ts": now_iso,
                "slug": f"{slug_base}-win",
                "modality": modality,
                "verdict": "like",
                "human_score": 25,
                "judge_crea_ci": None,
                "score_gap": None,
                "preview_path": None,
                "tags": w_tags,
                "note": user_note or sanitize_untrusted_text(f"A/B winner over {','.join(diff_axes)}", max_len=200),
                "source": "ab_tournament",
            })
            batch.append({
                "ts": now_iso,
                "slug": f"{slug_base}-lose",
                "modality": modality,
                "verdict": "dislike",
                "human_score": 14,
                "judge_crea_ci": None,
                "score_gap": None,
                "preview_path": None,
                "tags": l_tags,
                "note": sanitize_untrusted_text(f"A/B runner-up on {','.join(diff_axes)}", max_len=200),
                "source": "ab_tournament",
            })
        elif winner == "neither":
            for side, s_axes, extra, note_txt in (
                ("a", axes_a, neg_tags, user_note or sanitize_untrusted_text(f"A/B disliked both on {','.join(diff_axes)}", max_len=200)),
                ("b", axes_b, [], sanitize_untrusted_text(f"A/B disliked both on {','.join(diff_axes)}", max_len=200)),
            ):
                s_tags = _axis_tags(s_axes, extra)
                for ax in diff_axes:
                    lv = _normalize_single_tag(s_axes.get(ax, ""))
                    if lv:
                        lose_counter[lv] += 1
                batch.append({
                    "ts": now_iso,
                    "slug": f"{slug_base}-neither-{side}",
                    "modality": modality,
                    "verdict": "dislike",
                    "human_score": 12,
                    "judge_crea_ci": None,
                    "score_gap": None,
                    "preview_path": None,
                    "tags": s_tags,
                    "note": note_txt,
                    "source": "ab_tournament",
                })

    _log_path, all_entries = append_feedback_batch(feedback_log, batch)
    rej_roots: Optional[Tuple[Path, ...]] = None
    if rejected_patterns is not None and os.path.abspath(str(rejected_patterns)) == os.path.abspath(str(DEFAULT_REJECTED_PATTERNS)):
        rej_roots = (DATA_DIR,)
    promotions = find_promotion_candidates(
        all_entries,
        min_count=2,
        rejected_patterns_path=rejected_patterns,
        allowed_roots=rej_roots,
    )
    return {
        "status": "PASS",
        "modality": modality,
        "rounds_completed": rounds_completed,
        "entries_recorded": len(batch),
        "winning_axes": [{"tag": k, "count": v} for k, v in win_counter.most_common(10)],
        "losing_axes": [{"tag": k, "count": v} for k, v in lose_counter.most_common(10)],
        "promotion_candidates": promotions.get("candidates", []),
    }


def write_static_html(
    out_path: Path,
    html_text: str,
    *,
    allowed_roots: Optional[Tuple[Path, ...]] = None,
) -> Path:
    resolved = validate_no_symlink_path(
        out_path, must_exist=False, allowed_suffixes=(".html",), allowed_roots=allowed_roots
    )
    resolved.parent.mkdir(parents=True, exist_ok=True)
    tmp_fd, tmp_name = tempfile.mkstemp(prefix=".vc_quiz_", suffix=".html", dir=str(resolved.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(tmp_fd, "w", encoding="utf-8", newline="\n") as fh:
            os.fchmod(fh.fileno(), 0o644)
            fh.write(html_text)
            fh.flush()
            os.fsync(fh.fileno())
        validate_no_symlink_path(
            resolved, must_exist=False, allowed_suffixes=(".html",), allowed_roots=allowed_roots
        )
        os.replace(tmp_path, resolved)
        tmp_path = None
    finally:
        if tmp_path is not None and tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
    return resolved


def import_results_json(
    import_path: Path,
    pairs: List[Dict[str, Any]],
    modality: str,
    feedback_log: Path,
    rejected_patterns: Optional[Path] = None,
    *,
    expected_seed: Optional[int] = None,
) -> Dict[str, Any]:
    resolved = validate_no_symlink_path(import_path, must_exist=True, allowed_suffixes=(".json",))
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(str(resolved), flags)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise ValueError(f"Non-regular import file refused: {resolved.name}")
        if st.st_size == 0 or st.st_size > MAX_SUBMIT_BYTES:
            raise ValueError(f"Import JSON size must be 1..{MAX_SUBMIT_BYTES} bytes")
        with os.fdopen(fd, "r", encoding="utf-8") as fh:
            fd = -1
            raw = fh.read(MAX_SUBMIT_BYTES + 1)
        if len(raw.encode("utf-8")) > MAX_SUBMIT_BYTES:
            raise ValueError(f"Import JSON exceeds {MAX_SUBMIT_BYTES}-byte limit")
    finally:
        if fd >= 0:
            os.close(fd)
    payload = _strict_json_no_dupes(raw)
    choices = _validate_choices_payload(
        payload,
        pairs,
        modality,
        expected_seed=expected_seed,
        require_modality=True,
    )
    return record_tournament_results(pairs, choices, modality, feedback_log, rejected_patterns)


def build_tournament_server(
    pairs: List[Dict[str, Any]],
    modality: str,
    feedback_log: Path,
    rejected_patterns: Optional[Path] = None,
    *,
    seed: int = 0,
) -> Tuple[ThreadingHTTPServer, str, str, threading.Event, Dict[str, Any]]:
    session_token = secrets.token_urlsafe(32)
    script_nonce = secrets.token_urlsafe(16)
    html_bytes = render_tournament_html(
        pairs,
        modality,
        seed=seed,
        session_token=session_token,
        script_nonce=script_nonce,
        static_mode=False,
    ).encode("utf-8")
    done_event = threading.Event()
    result_box: Dict[str, Any] = {}
    submit_lock = threading.Lock()
    submitted_flag = {"done": False}
    csp_header = (
        f"default-src 'none'; style-src 'unsafe-inline'; script-src 'nonce-{script_nonce}'; "
        "connect-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
    )

    class _Handler(BaseHTTPRequestHandler):
        timeout = 10

        def log_message(self, *_args: Any) -> None:
            return

        def _expected_host(self) -> str:
            return f"127.0.0.1:{self.server.server_address[1]}"

        def _check_host_header(self) -> bool:
            hosts = self.headers.get_all("Host")
            if not hosts or len(hosts) != 1:
                return False
            return hosts[0].strip().lower() == self._expected_host()

        def _send_sec_headers(self, content_type: str, content_len: int) -> None:
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(content_len))
            self.send_header("Content-Security-Policy", csp_header)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Cache-Control", "no-store")

        def _send_json(self, code: int, obj: Dict[str, Any]) -> None:
            body = json.dumps(obj, allow_nan=False).encode("utf-8")
            self.send_response(code)
            self._send_sec_headers("application/json; charset=utf-8", len(body))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            if not self._check_host_header():
                self._send_json(403, {"status": "FAIL", "error": "Invalid Host header"})
                return
            if self.path != "/":
                self._send_json(404, {"status": "FAIL", "error": "Not found"})
                return
            self.send_response(200)
            self._send_sec_headers("text/html; charset=utf-8", len(html_bytes))
            self.end_headers()
            self.wfile.write(html_bytes)

        def do_POST(self) -> None:
            if not self._check_host_header():
                self._send_json(403, {"status": "FAIL", "error": "Invalid Host header"})
                return
            origins = self.headers.get_all("Origin")
            if origins:
                expected_origin = f"http://{self._expected_host()}"
                if len(origins) != 1 or origins[0].strip().lower() != expected_origin:
                    self._send_json(403, {"status": "FAIL", "error": "Invalid Origin header"})
                    return
            fetch_sites = self.headers.get_all("Sec-Fetch-Site")
            if fetch_sites:
                if len(fetch_sites) != 1 or fetch_sites[0].strip().lower() not in ("same-origin", "none"):
                    self._send_json(403, {"status": "FAIL", "error": "Cross-site request refused"})
                    return
            if self.path != "/submit":
                self._send_json(404, {"status": "FAIL", "error": "Not found"})
                return
            tokens = self.headers.get_all("X-VC-Token")
            if (
                not tokens
                or len(tokens) != 1
                or not hmac.compare_digest(tokens[0].encode("utf-8"), session_token.encode("utf-8"))
            ):
                self._send_json(403, {"status": "FAIL", "error": "Invalid session token"})
                return
            ctypes = self.headers.get_all("Content-Type")
            if not ctypes or len(ctypes) != 1:
                self._send_json(415, {"status": "FAIL", "error": "Content-Type must be application/json"})
                return
            if ctypes[0].split(";")[0].strip().lower() != "application/json":
                self._send_json(415, {"status": "FAIL", "error": "Content-Type must be application/json"})
                return
            if self.headers.get_all("Transfer-Encoding"):
                self._send_json(400, {"status": "FAIL", "error": "Transfer-Encoding not supported"})
                return
            clens = self.headers.get_all("Content-Length")
            if not clens or len(clens) != 1:
                self._send_json(400, {"status": "FAIL", "error": "Invalid Content-Length"})
                return
            raw_len = clens[0].strip()
            if not (raw_len.isascii() and raw_len.isdigit()):
                self._send_json(400, {"status": "FAIL", "error": "Invalid Content-Length"})
                return
            if len(raw_len) > 10:
                self._send_json(413, {"status": "FAIL", "error": "Payload exceeds 65536-byte limit"})
                return
            length = int(raw_len)
            if length == 0:
                self._send_json(400, {"status": "FAIL", "error": "Empty body"})
                return
            if length > MAX_SUBMIT_BYTES:
                self._send_json(413, {"status": "FAIL", "error": "Payload exceeds 65536-byte limit"})
                return

            try:
                raw_bytes = self.rfile.read(length)
                if len(raw_bytes) != length:
                    self._send_json(400, {"status": "FAIL", "error": "Incomplete request body"})
                    return
                payload = _strict_json_no_dupes(raw_bytes.decode("utf-8"))
                choices = _validate_choices_payload(
                    payload, pairs, modality, expected_seed=seed, require_modality=True
                )
            except (UnicodeDecodeError, json.JSONDecodeError, ValueError, RecursionError, OSError, TimeoutError) as exc:
                try:
                    self._send_json(400, {"status": "FAIL", "error": sanitize_untrusted_text(str(exc), max_len=240)})
                except (BrokenPipeError, ConnectionResetError, OSError):
                    pass
                return

            with submit_lock:
                if submitted_flag["done"]:
                    self._send_json(409, {"status": "FAIL", "error": "Tournament already submitted"})
                    return
                try:
                    summary = record_tournament_results(pairs, choices, modality, feedback_log, rejected_patterns)
                except (ValueError, OSError) as exc:
                    self._send_json(400, {"status": "FAIL", "error": sanitize_untrusted_text(str(exc), max_len=240)})
                    return
                submitted_flag["done"] = True
                result_box.update(summary)
                try:
                    self._send_json(200, summary)
                except (BrokenPipeError, ConnectionResetError, OSError):
                    pass
                finally:
                    done_event.set()

    class _StrictServer(ThreadingHTTPServer):
        allow_reuse_address = False
        daemon_threads = True

    server = _StrictServer(("127.0.0.1", 0), _Handler)
    return server, session_token, script_nonce, done_event, result_box


def _fail(msg: str) -> int:
    print(json.dumps({"status": "FAIL", "error": sanitize_untrusted_text(msg, max_len=240)}))
    return 1


def build_parser() -> argparse.ArgumentParser:
    default_log = str(get_default_feedback_log())
    parser = argparse.ArgumentParser(description="visual-craft zero-token A/B taste tournament")
    parser.add_argument("--modality", default="ui", choices=list(VALID_MODALITIES))
    parser.add_argument("--rounds", type=int, default=8)
    parser.add_argument("--seed", type=int, default=None)
    parser.add_argument("--catalog", default=str(DEFAULT_CATALOG))
    parser.add_argument("--feedback-log", default=default_log)
    parser.add_argument("--rejected-patterns", default=str(DEFAULT_REJECTED_PATTERNS))
    parser.add_argument("--static-html", default=None, help="Write standalone offline HTML quiz and exit")
    parser.add_argument("--import-results", default=None, help="Import taste-quiz-results.json into feedback log")
    parser.add_argument("--timeout", type=int, default=600, help="Local server timeout in seconds (10..900)")
    parser.add_argument("--no-open", action="store_true", help="Do not auto-open browser")
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not (MIN_TIMEOUT <= args.timeout <= MAX_TIMEOUT):
        return _fail(f"timeout must be between {MIN_TIMEOUT} and {MAX_TIMEOUT}")

    resolved_seed = args.seed if args.seed is not None else secrets.randbits(32)
    try:
        catalog = load_style_catalog(Path(args.catalog))
        pairs = generate_pairs(catalog, modality=args.modality, rounds=args.rounds, seed=resolved_seed)
    except (ValueError, FileNotFoundError, OSError) as exc:
        return _fail(str(exc))

    feedback_log = Path(args.feedback_log)
    rejected_patterns = Path(args.rejected_patterns) if args.rejected_patterns else None

    if args.static_html and args.import_results:
        return _fail("Choose either --static-html or --import-results, not both")

    if args.static_html:
        try:
            nonce = secrets.token_urlsafe(16)
            doc = render_tournament_html(
                pairs, args.modality, seed=resolved_seed, session_token="", script_nonce=nonce, static_mode=True
            )
            saved = write_static_html(Path(args.static_html), doc)
        except (ValueError, OSError) as exc:
            return _fail(str(exc))
        print(
            json.dumps(
                {
                    "status": "PASS",
                    "static_html": str(saved),
                    "modality": args.modality,
                    "rounds": len(pairs),
                    "seed": resolved_seed,
                    "pairs_sha256": _pairs_digest(pairs),
                },
                indent=2,
            )
        )
        return 0

    if args.import_results:
        if args.seed is None:
            return _fail("--import-results requires explicit --seed matching the exported quiz")
        try:
            summary = import_results_json(
                Path(args.import_results),
                pairs,
                args.modality,
                feedback_log,
                rejected_patterns,
                expected_seed=resolved_seed,
            )
        except (ValueError, FileNotFoundError, json.JSONDecodeError, RecursionError, OSError) as exc:
            return _fail(str(exc))
        print(json.dumps(summary, indent=2))
        return 0

    try:
        server, _token, _nonce, done_event, result_box = build_tournament_server(
            pairs, args.modality, feedback_log, rejected_patterns, seed=resolved_seed
        )
    except (ValueError, OSError) as exc:
        return _fail(str(exc))

    port = server.server_address[1]
    url = f"http://127.0.0.1:{port}/"
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    print(json.dumps({"status": "LISTENING", "url": url, "rounds": len(pairs), "seed": resolved_seed}), flush=True)
    if not args.no_open:
        try:
            webbrowser.open(url)
        except webbrowser.Error:
            pass
    try:
        finished = done_event.wait(timeout=args.timeout)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)

    if not finished:
        return _fail(f"Tournament timed out after {args.timeout}s with no submission")
    print(json.dumps(result_box, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
