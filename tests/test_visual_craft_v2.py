"""v2.0.0 public-package contract & regression tests for visual-craft."""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Dict, List, Tuple
from unittest import mock

import pytest
import yaml
from PIL import Image, ImageDraw

import visual_craft
from visual_craft import (
    design_compliance_gate,
    render_capture,
    style_ledger,
    taste_tournament,
    vc_common,
    visual_perception_audit,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = REPO_ROOT / "src" / "visual_craft" / "data"
CATALOG_PATH = DATA_DIR / "style-catalog.yaml"
REJECTED_PATH = DATA_DIR / "rejected-patterns.yaml"


def _run_cli(args: List[str], *, env_extra: Dict[str, str] | None = None) -> Tuple[int, Dict]:
    env = dict(os.environ)
    if env_extra:
        env.update(env_extra)
    res = subprocess.run(
        [sys.executable, "-m", "visual_craft.cli", *args],
        shell=False,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    out = res.stdout.strip()
    payload = json.loads(out) if out.startswith("{") else {"raw": res.stdout, "stderr": res.stderr}
    return res.returncode, payload


def _make_preview_png(path: Path) -> Path:
    img = Image.new("RGB", (640, 512), (246, 244, 238))
    draw = ImageDraw.Draw(img)
    draw.rectangle([32, 32, 300, 480], fill=(22, 62, 128))
    draw.ellipse([340, 96, 600, 356], fill=(210, 118, 28))
    img.save(path, format="PNG")
    return path


def test_version_license_gitignore_and_zero_hallmark_bloat() -> None:
    assert visual_craft.__version__ == "2.0.0"

    pyproject_txt = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert 'version = "2.0.0"' in pyproject_txt
    assert "exclude-package-data" in pyproject_txt
    assert "hm-*.jpg" in pyproject_txt

    lic_path = REPO_ROOT / "THIRD_PARTY_LICENSES" / "HALLMARK-MIT-LICENSE.txt"
    assert lic_path.is_file()
    lic_txt = lic_path.read_text(encoding="utf-8")
    assert "MIT License" in lic_txt and "Hallmark contributors" in lic_txt

    gi_lines = {
        line.strip()
        for line in (REPO_ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    }
    assert {".visual-craft-scratch/", "comparison.png", "*.key"}.issubset(gi_lines)

    # Zero Hallmark preview images or hallmark-themes directory bundled in repo/wheel source
    hm_imgs = [
        p for p in (REPO_ROOT / "src" / "visual_craft").rglob("hm-*")
        if p.is_file()
    ]
    assert hm_imgs == []
    assert not (REPO_ROOT / "src" / "visual_craft" / "data" / "hallmark-themes").exists()


def test_starter_packs_catalog_and_hardened_yaml(tmp_path: Path) -> None:
    full = style_ledger.load_and_validate_catalog(CATALOG_PATH, allowed_roots=(DATA_DIR,))
    packs = full["starter_packs"]
    assert len(packs) == 10
    polarities = sorted({p["polarity"] for p in packs})
    assert polarities == [
        "crisp-daylight",
        "editorial-paper",
        "high-contrast-swiss",
        "obsidian-dark",
    ]

    # taste_tournament delegates to hardened loader without requiring bundled Hallmark index
    tt_full = taste_tournament.load_style_catalog_full(CATALOG_PATH)
    assert len(tt_full["starter_packs"]) == 10
    assert "ui" in tt_full["modalities"]

    # CLI starter-packs works out of the box
    rc, out = _run_cli(["starter-packs", "--modality", "ui"])
    assert rc == 0
    assert len(out.get("starter_packs", [])) >= 1
    assert all("ui" in p.get("modalities", []) for p in out["starter_packs"])

    # Explicit Hallmark index allowlist strictly rejects unknown slugs
    bad_idx = tmp_path / "index.json"
    bad_idx.write_text(json.dumps({"themes": [{"slug": "only-this-theme"}]}), encoding="utf-8")
    with pytest.raises(ValueError, match="Unknown Hallmark slug"):
        style_ledger.load_and_validate_catalog(
            CATALOG_PATH, index_path=bad_idx, allowed_roots=(DATA_DIR, tmp_path)
        )

    # Hardened YAML rejects anchors/aliases/merge keys
    anchor_yaml = tmp_path / "anchor.yaml"
    anchor_yaml.write_text(
        "version: '1.0.0'\nbase: &b\n  x: 1\nmodalities:\n  ui:\n    polarity:\n      - a\nref: *b\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError):
        style_ledger.load_and_validate_catalog(anchor_yaml, allowed_roots=(tmp_path,))


def test_four_req5_floor_prose_bans() -> None:
    patterns = design_compliance_gate.load_rejected_patterns(REJECTED_PATH)
    floor_ids = set(design_compliance_gate.get_floor_prose_bans(patterns))
    assert floor_ids == {
        "anti-fake-metrics",
        "anti-fake-testimonials",
        "anti-fake-logo-bars",
        "anti-memory-hex-brand-colors",
    }
    by_id = {p["id"]: p for p in patterns}
    for fid in floor_ids:
        entry = by_id[fid]
        assert entry["tier"] == "floor"
        assert entry["detector_type"] == "prose_anchor"
        assert len(entry.get("grounded_alternatives", [])) >= 1


def test_three_tier_compliance_and_external_waivers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert design_compliance_gate.get_rule_tier("wcag-contrast-failure") == "floor"
    assert design_compliance_gate.get_rule_tier("anti-fake-metrics") == "floor"
    assert design_compliance_gate.get_rule_tier("ungrounded-default-font") == "reflex"
    assert design_compliance_gate.get_rule_tier("enterprise-compact-uppercase") == "finish"
    assert design_compliance_gate.get_rule_tier("enterprise-copy-over-450-words") == "finish"

    # Build a target with a Reflex warning (Inter) and a valid root token / focus / reduced motion
    brief = tmp_path / "brief.txt"
    brief.write_text("Approved brand brief requesting Inter typography for UI consistency.", encoding="utf-8")
    target = tmp_path / "page.html"
    target.write_text(
        "<!doctype html><html><head><style>"
        ":root{--bg:oklch(0.98 0.01 90);--fg:oklch(0.18 0.02 250);}"
        "body{background:var(--bg);color:var(--fg);font-family:Inter,sans-serif;}"
        ":focus-visible{outline:2px solid var(--fg);}"
        "@media (prefers-reduced-motion: reduce){*{animation:none;}}"
        "</style></head><body><main><h1>Title</h1></main></body></html>",
        encoding="utf-8",
    )
    brief_sha = hashlib.sha256(brief.read_bytes()).hexdigest()
    target_sha = hashlib.sha256(target.read_bytes()).hexdigest()

    waiver_obj = {
        "schema_version": "1.0",
        "brief_sha256": brief_sha,
        "target_artifact_sha256": target_sha,
        "approved_by": "alice",
        "issued_at": "2026-12-24T00:00:00Z",
        "waivers": [
            {
                "gate_id": "ungrounded-default-font",
                "tier": "reflex",
                "guard_evidence": "has_root_tokens",
                "reason": "Client typography manual mandates Inter across all customer portal screens.",
                "brief_sha256": brief_sha,
                "target_artifact_sha256": target_sha,
                "approved_by": "alice",
            }
        ],
    }
    waivers_path = tmp_path / "waivers.json"
    waivers_path.write_text(json.dumps(waiver_obj), encoding="utf-8")

    # Fail-closed when --brief/--waivers reside inside excluded temp/target dirs (CLI)
    rc_excl, out_excl = _run_cli(
        [
            "compliance", "--target", str(target),
            "--waivers", str(waivers_path), "--brief", str(brief), "--json",
        ],
        env_extra={"VISUAL_CRAFT_HUMAN_APPROVERS": "alice"},
    )
    assert rc_excl == 1
    assert "excluded directory" in str(out_excl.get("error", ""))

    # Unit-verify validate_external_waivers with an isolated non-excluded provenance dir
    derived_guards = {"has_root_tokens": True, "has_focus_style": True, "has_reduced_motion": True}
    with mock.patch.object(design_compliance_gate, "_excluded_provenance_roots", return_value=[]):
        # Fail-closed when VISUAL_CRAFT_HUMAN_APPROVERS is unset
        with mock.patch.dict(os.environ, {"VISUAL_CRAFT_HUMAN_APPROVERS": ""}, clear=False):
            with pytest.raises(ValueError, match="no human approvers configured"):
                design_compliance_gate.validate_external_waivers(
                    waivers_arg=str(waivers_path),
                    brief_arg=str(brief),
                    brief_hash_arg=None,
                    target_path=target,
                    target_sha256=target_sha,
                    derived_guards=derived_guards,
                )

        # Valid human approver via env waives Reflex
        with mock.patch.dict(os.environ, {"VISUAL_CRAFT_HUMAN_APPROVERS": "alice"}, clear=False):
            res_ok = design_compliance_gate.validate_external_waivers(
                waivers_arg=str(waivers_path),
                brief_arg=str(brief),
                brief_hash_arg=None,
                target_path=target,
                target_sha256=target_sha,
                derived_guards=derived_guards,
            )
            assert "ungrounded-default-font" in res_ok["waived_gate_ids"]
            assert res_ok["waiver_count"] == 1

            # Floor violation cannot be waived
            waiver_floor = dict(waiver_obj)
            waiver_floor["waivers"] = [
                dict(waiver_obj["waivers"][0], gate_id="wcag-contrast-failure", tier="floor")
            ]
            waivers_floor_path = tmp_path / "waivers_floor.json"
            waivers_floor_path.write_text(json.dumps(waiver_floor), encoding="utf-8")
            with pytest.raises(ValueError):
                design_compliance_gate.validate_external_waivers(
                    waivers_arg=str(waivers_floor_path),
                    brief_arg=str(brief),
                    brief_hash_arg=None,
                    target_path=target,
                    target_sha256=target_sha,
                    derived_guards=derived_guards,
                )

        # Agent identifier can NEVER self-approve even if listed in env
        waiver_agent = dict(waiver_obj)
        waiver_agent["approved_by"] = "creative-director"
        waiver_agent["waivers"] = [dict(waiver_obj["waivers"][0], approved_by="creative-director")]
        waivers_agent_path = tmp_path / "waivers_agent.json"
        waivers_agent_path.write_text(json.dumps(waiver_agent), encoding="utf-8")
        with mock.patch.dict(
            os.environ, {"VISUAL_CRAFT_HUMAN_APPROVERS": "creative-director,alice"}, clear=False
        ):
            with pytest.raises(ValueError, match="agent/model identifier"):
                design_compliance_gate.validate_external_waivers(
                    waivers_arg=str(waivers_agent_path),
                    brief_arg=str(brief),
                    brief_hash_arg=None,
                    target_path=target,
                    target_sha256=target_sha,
                    derived_guards=derived_guards,
                )


def test_checkpoint_state_machine_and_v2_receipt(tmp_path: Path) -> None:
    preview = _make_preview_png(tmp_path / "cp_preview.png")
    preview_sha = hashlib.sha256(preview.read_bytes()).hexdigest()
    brief_hash = hashlib.sha256(b"brief-tokens").hexdigest()
    nonce = "caller-held-secret-nonce-2026"
    nonce_digest = hashlib.sha256(nonce.encode("utf-8")).hexdigest()

    # Forbidden nonce/self-approval fields rejected inside state dict
    with pytest.raises(ValueError):
        vc_common.advance_canvas_state(
            {"slug": "x", "modality": "ui", "checkpoint_nonce": nonce},
            v1_status="PASS",
            checkpoint_action="enter_pending",
            preview_path=preview,
            preview_sha256=preview_sha,
            brief_token_hash=brief_hash,
            scratch_base_root=tmp_path,
            workspace_root=tmp_path,
        )

    pending = vc_common.advance_canvas_state(
        {"slug": "cp-ui", "modality": "ui", "renders_used": 0},
        v1_status="PASS",
        checkpoint_action="enter_pending",
        preview_path=preview,
        preview_sha256=preview_sha,
        brief_token_hash=brief_hash,
        scratch_base_root=tmp_path,
        workspace_root=tmp_path,
    )
    assert pending["checkpoint_stage"] == "checkpoint_pending"
    assert pending["status"] == "checkpoint_pending"

    # Full build before approval must fail closed
    with pytest.raises(ValueError, match="checkpoint_approved"):
        vc_common.advance_canvas_state(
            pending,
            v1_status="PASS",
            checkpoint_action="full_build",
            checkpoint_nonce=nonce,
            expected_checkpoint_nonce_digest=nonce_digest,
            scratch_base_root=tmp_path,
            workspace_root=tmp_path,
        )

    receipt = {
        "verdict": "APPROVE",
        "crea_scores": {
            "hierarchy": 4,
            "typography": 4,
            "color_contrast": 5,
            "spacing_balance": 4,
            "craft_finish": 4,
            "originality": 4,
        },
        "crea_ci": 25,
        "originality_score": 4,
        "defects": [],
    }
    validated = vc_common.validate_v2_receipt(json.dumps(receipt))
    assert validated["verdict"] == "APPROVE"
    assert validated["crea_ci"] == 25

    # Prohibited self_approved key rejected in V2 receipt
    with pytest.raises(ValueError):
        bad_receipt = dict(receipt, self_approved=True)
        vc_common.validate_v2_receipt(json.dumps(bad_receipt))

    approved = vc_common.advance_canvas_state(
        pending,
        v1_status="PASS",
        v2_verdict="APPROVE",
        v2_receipt=receipt,
        checkpoint_action="approve",
        checkpoint_nonce=nonce,
        expected_checkpoint_nonce_digest=nonce_digest,
        preview_path=preview,
        preview_sha256=preview_sha,
        brief_token_hash=brief_hash,
        scratch_base_root=tmp_path,
        workspace_root=tmp_path,
    )
    assert approved["checkpoint_stage"] == "checkpoint_approved"

    built = vc_common.advance_canvas_state(
        approved,
        v1_status="PASS",
        checkpoint_action="full_build",
        checkpoint_nonce=nonce,
        expected_checkpoint_nonce_digest=nonce_digest,
        scratch_base_root=tmp_path,
        workspace_root=tmp_path,
    )
    assert built["checkpoint_stage"] == "full_build"

    # Tampered preview copy blocks full_build (copy is immutable 0o400 on disk)
    copy_path = Path(approved["checkpoint_preview_copy"])
    os.chmod(copy_path, 0o600)
    copy_path.write_bytes(b"tampered-bytes")
    with pytest.raises(ValueError, match="Tampered"):
        vc_common.advance_canvas_state(
            approved,
            v1_status="PASS",
            checkpoint_action="full_build",
            checkpoint_nonce=nonce,
            expected_checkpoint_nonce_digest=nonce_digest,
            scratch_base_root=tmp_path,
            workspace_root=tmp_path,
        )


def test_security_and_perception_regressions(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Loopback URL validator blocks reserved ports, non-loopback, userinfo, fragment
    assert vc_common.validate_loopback_target_url("http://127.0.0.1:8765/app").startswith("http://127.0.0.1:8765/")
    for bad in (
        "http://127.0.0.1:9222/json",
        "http://example.com:8080/",
        "http://user:pw@127.0.0.1:8765/",
        "http://127.0.0.1:8765/#frag",
    ):
        with pytest.raises(ValueError):
            vc_common.validate_loopback_target_url(bad)

    # Optional VISUAL_CRAFT_RESERVED_LOOPBACK_PORTS extends reserved ports and fails closed on invalid entries
    monkeypatch.setenv("VISUAL_CRAFT_RESERVED_LOOPBACK_PORTS", "8888, 9999")
    with pytest.raises(ValueError, match="Reserved"):
        vc_common.validate_loopback_target_url("http://127.0.0.1:8888/")
    with pytest.raises(ValueError, match="Reserved"):
        vc_common.validate_loopback_target_url("http://127.0.0.1:9999/status")
    assert vc_common.validate_loopback_target_url("http://127.0.0.1:8765/app").startswith("http://127.0.0.1:8765/")
    for bad_env in ("abc", "99999", "80", "8888,bad"):
        monkeypatch.setenv("VISUAL_CRAFT_RESERVED_LOOPBACK_PORTS", bad_env)
        with pytest.raises(ValueError, match="VISUAL_CRAFT_RESERVED_LOOPBACK_PORTS"):
            vc_common.validate_loopback_target_url("http://127.0.0.1:8765/app")
    monkeypatch.delenv("VISUAL_CRAFT_RESERVED_LOOPBACK_PORTS", raising=False)

    # Raw-text/RCDATA HTML sanitizer inside _CHROMIUM_PROBE_CODE preserves structure despite '<' in script/style
    raw_html = (
        b"<html><head><style>.a::before{content:'<a href=x>';}</style></head>"
        b"<body><script>if (1 < 2) { alert('x'); }</script>"
        b"<a href='https://example.com'>Safe</a>"
        b"<meta http-equiv='refresh' content='0;url=https://evil.example'></body></html>"
    )
    dummy_cfg = json.dumps({
        "mode": "file",
        "allow_local_js": False,
        "scope": "page",
        "out_dir": str(tmp_path),
        "desktop_out": str(tmp_path / "d.png"),
        "mobile_out": str(tmp_path / "m.png"),
        "fold_out": str(tmp_path / "f.png"),
        "focus_before_out": str(tmp_path / "fb.png"),
        "focus_dir": str(tmp_path),
        "state_dir": str(tmp_path),
        "chromium_args": [],
        "timeout_ms": 1000,
        "watchdog_sec": 5.0,
        "max_response_bytes": 1048576,
        "max_dom_text_bytes": 65536,
        "max_console_bytes": 4096,
        "max_redirect_hops": 3,
        "allowed_static_exts": [".css"],
        "component_states": list(render_capture.COMPONENT_STATES),
    })
    stub_runner = (
        "import json, sys, types; "
        "pw = types.ModuleType('playwright'); "
        "pw_sync = types.ModuleType('playwright.sync_api'); "
        "pw_sync.sync_playwright = None; "
        "sys.modules['playwright'] = pw; sys.modules['playwright.sync_api'] = pw_sync; "
        "from visual_craft import render_capture; "
        "ns = {}; "
        "src = render_capture._CHROMIUM_PROBE_CODE.split('def _record_block(')[0]; "
        "exec(compile(src, '<probe>', 'exec'), ns); "
        "out, st = ns['_sanitize_html_navigation_vectors'](sys.stdin.buffer.read()); "
        "print(json.dumps({'html': out.decode('utf-8'), 'stats': st}))"
    )
    res_san = subprocess.run(
        [sys.executable, "-c", stub_runner, dummy_cfg],
        input=raw_html,
        capture_output=True,
        shell=False,
        timeout=15,
        check=True,
    )
    san_payload = json.loads(res_san.stdout.decode("utf-8"))
    sanitized = san_payload["html"]
    stats = san_payload["stats"]
    assert "refresh" not in sanitized.lower()
    assert "Safe" in sanitized
    assert stats["meta_refresh_stripped"] >= 1

    # 8-state component audit and strict _safe_float (clamps non-finite to default 0.0)
    assert len(render_capture.COMPONENT_STATES) == 8
    assert visual_perception_audit._safe_float(float("nan")) == 0.0
    assert visual_perception_audit._safe_float(float("inf")) == 0.0
    assert visual_perception_audit._safe_float(3.5) == 3.5

    # Grounded brand color token extraction rejects invalid oklch / prose
    brand_md = tmp_path / "BRAND.md"
    brand_md.write_text(
        "---\ncolors:\n  primary: '#0f4c5c'\n  accent: 'oklch(0.62 0.14 48)'\n---\nProse #ff00aa ignored.\n",
        encoding="utf-8",
    )
    tokens = vc_common.extract_brand_color_tokens(brand_md, tmp_path)
    assert "#0f4c5c" in tokens.values()
    assert "oklch(0.62 0.14 48)" in tokens.values()
    assert "#ff00aa" not in tokens.values()

    # Hidden-DOM exclusion from factual claims in redesign inventory + HND-04 projection
    base_html = (
        "<html><head><style>.ghost{display:none;}.fade{opacity:0;}</style></head>"
        "<body><main>"
        "<p>Guaranteed 99.9% uptime SLA</p>"
        "<p class='ghost'>Hidden 42% secret claim</p>"
        "<p class='fade'>Faded 88% hidden metric</p>"
        "<div hidden><p>Attr 55% hidden claim</p></div>"
        "<div aria-hidden='true'><p>Aria 77% hidden claim</p></div>"
        "<!-- Comment 66% secret claim -->"
        "<a href='/visible' data-testid='btn-save'>Save</a>"
        "<img src='x.png' alt='alt-excluded' title='title-excluded'>"
        "</main></body></html>"
    )
    inv = visual_perception_audit.extract_redesign_inventory(base_html)
    claims_joined = " | ".join(inv["factual_claims"])
    assert "99.9%" in claims_joined
    for hidden_num in ("42%", "88%", "55%", "77%", "66%"):
        assert hidden_num not in claims_joined
    assert inv["hidden_excluded_count"] >= 5
    assert "/visible" in inv["hrefs"]
    hnd04 = vc_common.project_redesign_inventory_for_hnd04(inv)
    assert "alts" not in hnd04 and "titles" not in hnd04 and "data_testids" not in hnd04


def test_theme_craft_brand_family_compat_and_import_hallmark_stub(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    ledger = tmp_path / "ledger.jsonl"
    art1 = tmp_path / "tc1.html"
    art1.write_text("<html><body>Theme Craft One</body></html>", encoding="utf-8")
    art2 = tmp_path / "tc2.html"
    art2.write_text("<html><body>Theme Craft Two Distinct</body></html>", encoding="utf-8")
    axes = json.dumps({
        "layout_archetype": "metric-rail-plus-canvas",
        "polarity": "crisp-daylight",
        "typography_pairing": "space-grotesk-ibm-plex-sans-mono",
        "chromatic_temperature": "cobalt-paper-terracotta-oklch",
        "visual_density": "balanced-analytical",
    })
    rc_rec, _ = _run_cli([
        "record", "--artifact", str(art1), "--axes-json", axes,
        "--brand-family", "theme-craft-acme", "--seed", "7", "--ledger", str(ledger),
    ])
    assert rc_rec == 0

    # Same theme-craft-<slug> family is allowed to reuse tokens/axes without WARN_ESCALATE_V2
    rc_same, out_same = _run_cli([
        "check-ledger", "--artifact", str(art2), "--axes-json", axes,
        "--brand-family", "theme-craft-acme", "--ledger", str(ledger),
    ])
    assert rc_same == 0
    assert out_same.get("status") == "PASS"

    # Different theme-craft-<slug> family warns on axis reuse
    rc_diff, out_diff = _run_cli([
        "check-ledger", "--artifact", str(art2), "--axes-json", axes,
        "--brand-family", "theme-craft-other", "--ledger", str(ledger),
    ])
    assert rc_diff == 2
    assert out_diff.get("status") == "WARN_ESCALATE_V2"

    # import-hallmark subcommand verifies pinned Hallmark SHA-256 manifest cleanly
    from visual_craft import cli, hallmark_importer

    assert hallmark_importer.COMMIT == "04977e15f3dfd6ee4b74c887dac3eb52665d6c92"
    rc_imp = cli.main(["import-hallmark", "--verify-manifest"])
    out_imp = json.loads(capsys.readouterr().out)
    assert rc_imp == 0
    assert out_imp.get("status") == "PASS"
    assert out_imp.get("theme_count") == 50
    assert out_imp.get("file_count") == 100
    assert out_imp.get("commit_sha") == "04977e15f3dfd6ee4b74c887dac3eb52665d6c92"

    # VISUAL_CRAFT_CHROMIUM_PY unset does not point to any private harness dot-directory
    with mock.patch.dict(os.environ, {"VISUAL_CRAFT_CHROMIUM_PY": ""}, clear=False):
        py_path, cfg_err = render_capture._resolve_chromium_python()
        assert cfg_err is None
        if py_path is not None:
            harness_dir = re.compile(r"\." + "(?:claude|codex|agents|gemini)/")
            assert not harness_dir.search(str(py_path))


def _extract_embedded_html_sanitizer():
    import ast
    import hashlib as _hashlib
    import html as _html
    import ipaddress as _ipaddress
    import mimetypes as _mimetypes
    import threading as _threading
    import time as _time
    import unicodedata as _unicodedata
    import urllib.parse as _urllib_parse

    rc_path = Path(render_capture.__file__)
    src = rc_path.read_text(encoding="utf-8")
    tree = ast.parse(src, filename=str(rc_path))
    embedded_src = next(
        n.value
        for n in ast.walk(tree)
        if isinstance(n, ast.Constant)
        and isinstance(n.value, str)
        and "def _sanitize_html_navigation_vectors(" in n.value
    )
    emb_tree = ast.parse(embedded_src, filename=f"{rc_path}:<embedded>")
    body_nodes = []
    for node in emb_tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == "events" for t in node.targets
        ):
            break
        if isinstance(node, ast.FunctionDef) and node.name != "_watchdog":
            body_nodes.append(node)
        elif isinstance(node, ast.Assign) and all(
            isinstance(t, ast.Name)
            and t.id.startswith("_")
            and "watchdog" not in t.id.lower()
            for t in node.targets
        ):
            body_nodes.append(node)
    ns = {
        "re": re,
        "html": _html,
        "_html": _html,
        "json": json,
        "os": os,
        "sys": sys,
        "threading": _threading,
        "ipaddress": _ipaddress,
        "urllib": _urllib_parse,
        "Path": Path,
        "mimetypes": _mimetypes,
        "unicodedata": _unicodedata,
        "hashlib": _hashlib,
        "time": _time,
    }
    exec(compile(ast.Module(body=body_nodes, type_ignores=[]), f"{rc_path}:<embedded>", "exec"), ns)
    return ns["_sanitize_html_navigation_vectors"]


def test_unquoted_attr_quote_does_not_swallow_meta_refresh() -> None:
    sanitize_html = _extract_embedded_html_sanitizer()
    raw = b'<div data-x=a"b><meta http-equiv="refresh" content="0;url=https://evil.example"></div>'
    cleaned, stats = sanitize_html(raw)
    text = cleaned.decode("utf-8")
    assert "<meta" not in text.lower() or "http-equiv=\"refresh\"" not in text.lower()
    assert "evil.example" not in text.lower()
    assert stats["meta_refresh_stripped"] == 1


def test_root_self_closing_svg_enters_foreign_content_before_title() -> None:
    sanitize_html = _extract_embedded_html_sanitizer()
    raw = b'<!doctype html><svg/><title><meta http-equiv="refresh" content="0;url=https://evil.example"></title>'
    cleaned, stats = sanitize_html(raw)
    text = cleaned.decode("utf-8")
    assert "evil.example" not in text.lower()
    assert stats["meta_refresh_stripped"] == 1


def test_design_compliance_gate_catches_root_self_closing_svg_style(tmp_path: Path) -> None:
    target = tmp_path / "foreign_style.html"
    html_payload = "<svg/><style>&#64;import url(&#x68;ttps://evil.example/a.css);</style>"
    target.write_text(html_payload, encoding="utf-8")
    design = design_compliance_gate.parse_design_md(None)
    patterns = design_compliance_gate.load_rejected_patterns(REJECTED_PATH)
    findings, _warnings, _advisories, _meta = design_compliance_gate.audit_html_css(
        target,
        design,
        patterns,
        raw_text_override=html_payload,
        return_meta=True,
    )
    vectors = {f.get("vector") for f in findings}
    assert vectors & {"css-@import", "css-external-url"}, findings


@pytest.mark.parametrize(
    "raw_html",
    [
        b'<svg><svg data-x=foo/></svg><title><meta http-equiv="refresh" content="0;url=https://evil.example"></title>',
        b'<svg><svg data-x="foo"/ ></svg><title><meta http-equiv="refresh" content="0;url=https://evil.example"></title>',
        b'<svg></math><title><meta http-equiv="refresh" content="0;url=https://evil.example"></title>',
    ],
    ids=[
        "unquoted_slash",
        "space_after_slash",
        "mismatched_math_close",
    ],
)
def test_foreign_depth_tracks_self_closing_and_namespaces(raw_html: bytes) -> None:
    sanitize_html = _extract_embedded_html_sanitizer()
    cleaned, stats = sanitize_html(raw_html)
    text = cleaned.decode("utf-8").lower()
    assert stats["meta_refresh_stripped"] == 1
    assert "refresh" not in text
    assert "evil.example" not in text
