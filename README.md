<div align="center">

# visual-craft

A closed-loop visual quality harness wrapping AI coding agents with deterministic gates, grounded brand tokens, zero-token taste calibration, and isolated critique across five modalities.

[![License: MIT](https://img.shields.io/badge/license-MIT-2563eb.svg?style=flat-square)](LICENSE)
[![Python >=3.11](https://img.shields.io/badge/python-%3E%3D3.11-059669.svg?style=flat-square)](pyproject.toml)

[Why](#why-visual-craft) · [Taste Studio](#taste-studio) · [Quick Start](#quick-start) · [Architecture](#architecture--trust-boundaries) · [FAQ](#faq) · [Security](SECURITY.md)

<br>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/harness-loop-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="assets/harness-loop-light.svg">
  <img alt="Four-stage closed-loop visual-craft workflow: Sample and Direct, Build and V1 Gate, Isolate and Release, and zero-token Taste Studio and Learning Loop" src="assets/harness-loop-light.svg" width="840">
</picture>

</div>

> [!NOTE]
> **Scope (`v2.0.0`):** Wraps HTML/UI screens, editable slide decks, raster images, GIFs, and video in one Python CLI and portable Agent Skill. Core checks and Taste Studio run offline without API keys. Formal security reviews stay with your external process; `visual-craft` emits visual, compliance, and hygiene signals only.

## Why visual-craft?

Static prompt packs cannot prevent AI visual drift, broken contrast, or unverified self-approval.

| Without a visual harness | With `visual-craft` |
|---|---|
| Agents repeat identical layouts and invent off-brand colors. | Samples varied directions and extracts grounded brand palettes before rendering. |
| Broken contrast, clipped headlines, and missing states slip past prompts. | Runs automated compliance checks and real-browser perception probes first. |
| The same context generates an artifact and approves its own flaws. | Separates generation from an isolated read-only reviewer behind deterministic gates. |
| Retries loop indefinitely and overwrite stronger drafts. | Enforces render caps, rollback on regression, and explicit human checkpoints. |

<table>
  <tr>
    <td width="50%" valign="top"><strong>Grounded Brand Fidelity</strong><br>Pull real brand colors and block fabricated metrics, placeholder copy, and guessed brand shades.</td>
    <td width="50%" valign="top"><strong>Enforceable Policy Tiers</strong><br>Block unwaivable floor rules automatically, log approved exceptions, and keep polish advice non-blocking.</td>
  </tr>
  <tr>
    <td width="50%" valign="top"><strong>Real-Browser Verification</strong><br>Audit contrast, keyboard focus, overlap, mobile parity, fonts, and component states in rendered views.</td>
    <td width="50%" valign="top"><strong>Human Taste Calibration</strong><br>Turn blind comparisons, folder ratings, and saved references into durable preference history offline.</td>
  </tr>
</table>

## Taste Studio

Launch the zero-token local studio to calibrate preferences across 32 bundled cards spanning five modalities and 20 categories. Offline export and verified import support air-gapped reviews.

<table>
  <tr>
    <td width="50%" valign="top">
      <img src="assets/taste-studio-quiz.png" alt="Blind A/B Taste Quiz tab showing side-by-side design cards and voting controls">
      <br><strong>A/B Quiz:</strong> Compare unlabeled pairs side by side to record visual preferences.
    </td>
    <td width="50%" valign="top">
      <img src="assets/taste-studio-browse.png" alt="Browse Categories tab displaying modality filters above category folders">
      <br><strong>Browse:</strong> Filter five modalities across 20 category folders and rate individual designs.
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <img src="assets/taste-studio-paste.png" alt="Paste Reference tab with clipboard and drag-and-drop image upload area">
      <br><strong>Paste Reference:</strong> Add your own reference screenshots with Like or Dislike verdicts.
    </td>
    <td width="50%" valign="top">
      <img src="assets/taste-studio-history.png" alt="My History tab showing saved screenshots alongside past selections and ratings">
      <br><strong>My History:</strong> Review saved likes, dislikes, and past ratings newest first.
    </td>
  </tr>
</table>

## Quick Start

Requires Python `>=3.11`. Core installs `PyYAML>=6.0`, `Pillow>=10.0`, `python-pptx>=1.0`, and `lxml>=5.0`; extras add `chromium` (`playwright>=1.45`), `dev` (`pytest>=8.0`), or `all`.

```bash
# 1. Install package and test tools
pip install -e ".[dev]"

# 2. Check version, sample a direction, and build an offline mock image
visual-craft --version
visual-craft sample --modality image
visual-craft starter-packs
visual-craft image --provider mock --prompt "Architectural cardstock prism study" --output demo.png

# 3. Audit the rendered output and run the offline test suite
visual-craft audit --target demo.png --json
pytest
```

Expected result: `--version` prints `visual-craft 2.0.0`, `sample` returns sampled direction axes, `image` writes `demo.png`, `audit` reports pass/fail JSON, and `pytest` runs the offline suite (optional PPTX, media, and Chromium checks run when those binaries are installed).

> [!TIP]
> Run `visual-craft taste-quiz` to open the four-tab Taste Studio locally with zero API keys, or export and import offline sessions via `--static-html` and `--import-results`.

## Architecture & Trust Boundaries

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/trust-architecture-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="assets/trust-architecture-light.svg">
  <img alt="Three-zone trust boundary architecture separating untrusted inputs, deterministic V1 Python guards, and isolated V2 release and taste learning" src="assets/trust-architecture-light.svg" width="840">
</picture>

**Role Separation:** Creative direction (`creative-director`), artifact execution, deterministic V1 Python gates, and read-only V2 review (`visual-verifier`) operate across isolated boundaries. Core v2.0.0 safeguards enforce every gate before release:

- **Brand tokens & rejected patterns:** `extract_brand_color_tokens` and pinned-IP HTTPS `run_dembrandt_extract` prevent guessed colors. [rejected-patterns.yaml](src/visual_craft/data/rejected-patterns.yaml) defines 10 patterns: 2 deterministic (`legacy-navy-crimson-shell`, `placeholder-lorem-ipsum`), 4 non-Floor prose anchors, and 4 `tier: floor` prose anchors (`anti-fake-metrics`, `anti-fake-testimonials`, `anti-fake-logo-bars`, `anti-memory-hex-brand-colors`).
- **3-tier Compliance Gate:** `RULE_TIER_MAP` and `get_rule_tier()` fail closed to `floor`. Floor rules cannot be waived (exit `1`). Reflex rules accept external human provenance JSON (`--waivers` plus `--brief`/`--brief-hash`) bound by SHA-256 and `VISUAL_CRAFT_HUMAN_APPROVERS` (`HOUSE_STYLE_WAIVER_THRESHOLD = 3`; `HND-04` emits `{waiver_count, house_style_flagged}` only). Finish rules are advisory.
- **6 web perception probes:** `render_capture.py` and `visual_perception_audit.py` support static `.html`/`.htm` (JS off) and exact-origin loopback `--url`: (1) computed visible-text WCAG contrast, (2) `:focus-visible` outline and Pillow pixel delta (`MIN_FOCUS_LUMA_DELTA = 65`), (3) occlusion/invisibility/overlap, (4) `1440x900` vs `390x844` copy parity, (5) declared `@font-face` load warnings (exit `2`), and (6) `1280x800` above-the-fold headline and CTA fit.
- **Redesign preservation & 8-state component matrix:** `--baseline-url`/`--baseline-html` compares `hrefs`, `forms`, `inputs`, hashed `event_handlers` (`sha256:` prefix only), `data_testids`, and `factual_claims` while excluding hidden, offscreen, clipped, zero-alpha, `sr-only`, and comment DOM. `--scope component` stitches 4x2 `component_states.png` across `default`, `hover`, `focus-visible`, `active`, `disabled`, `loading`, `error`, and `success`.
- **Nonce checkpoint state machine:** `advance_canvas_state()` enforces `one-shot` (5 static / 3 media) or `deep` (10 static / 6 media) caps, weakest-dimension patching, `crea_ci` rollback, max 1 reset, and `enter_pending -> approve -> full_build` using an external `checkpoint_nonce` digest and `0o400` preview inside mode-`0700` `.visual-craft-scratch/`.
- **Catalogs & Agent Skill:** [style-catalog.yaml](src/visual_craft/data/style-catalog.yaml) offers 38 primary archetypes across 7 modalities, plus 10 OKLCH `starter_packs` across 4 polarities (`crisp-daylight`: 3, `obsidian-dark`: 3, `editorial-paper`: 2, `high-contrast-swiss`: 2), parsed by `_HardenedCatalogLoader`. `--brand-family` preserves drift exemption for `theme-craft` compatibility.

> [!WARNING]
> **Hallmark Importer v2.0.0 Limitation:** `visual-craft import-hallmark` pins `Nutlope/hallmark` commit `04977e15f3dfd6ee4b74c887dac3eb52665d6c92` with a bundled SHA-256 manifest (50 themes, 100 files, 5,663,869 bytes), and built wheels ship `0 MiB` of Hallmark images. Live upstream GitHub tarball download fails closed (`ImportSecurityError`) because the full archive exceeds the strict 25 MiB compressed stream cap. Verified v2.0.0 paths are `visual-craft import-hallmark --from-dir <path>` and `visual-craft import-hallmark --verify-manifest`.

**Agent Skill & Examples:** [SKILL.md](skill/visual-craft/SKILL.md) · [creative-director.md](skill/agents/creative-director.md) · [visual-verifier.md](skill/agents/visual-verifier.md) · [taste-tournament.md](skill/visual-craft/references/taste-tournament.md) · [saas-ui-patterns.md](skill/visual-craft/references/saas-ui-patterns.md) · [DESIGN.md](examples/design-system/DESIGN.md) · [html-ui/](examples/html-ui/) · [build_sample_deck.py](examples/pptx/build_sample_deck.py) · [run_hnd04_example.py](examples/v2-bundle/run_hnd04_example.py) · [remotion/](remotion/).

<details>
<summary>CLI Subcommands (13 + module entry)</summary>

| Command | Purpose |
|---|---|
| `sample` | Sample weighted axes across 7 catalog modalities (`--brand-family` supported) |
| `starter-packs` | List 10 curated OKLCH starter packs across 4 polarities |
| `check-ledger` | Check artifact reuse and drift warnings (`--brand-family` supported) |
| `record` | Append verified run entry to the style ledger |
| `compliance` | Enforce 3-tier gate, rejected patterns, and `--waivers`/`--brief`/`--brief-hash` |
| `audit` | Run perception probes, `--baseline-url`/`--baseline-html`, and `--scope component` |
| `render` | Render target artifacts and optional side-by-side comparison previews |
| `image` | Generate raster images via configured provider or offline mock |
| `remotion` | Manage isolated Remotion motion workspace under `remotion/` |
| `feedback` | Log ratings and preference feedback locally |
| `taste-quiz` | Launch 4-tab Taste Studio or run `--static-html`/`--import-results` |
| `monthly-check` | Offline standby drift check activating at `>=10` scored runs |
| `import-hallmark` | Import pinned Hallmark themes via `--from-dir` or run `--verify-manifest` |

Also available: `visual-craft --version` (`visual-craft 2.0.0`) and `python -m visual_craft.vc_common --validate-url|--dembrandt-extract`.

</details>

<details>
<summary>Environment Variables (15)</summary>

| Variable | Status | Purpose |
|---|---|---|
| `VISUAL_CRAFT_HUMAN_APPROVERS` | New v2.0.0 | Allowlist of human approvers for Reflex waivers |
| `VISUAL_CRAFT_HALLMARK_INDEX` | New v2.0.0 | Path override for Hallmark theme `index.json` |
| `VISUAL_CRAFT_SCRATCH_ROOT` | New v2.0.0 | Override root directory for checkpoint scratch (defaults to cwd) |
| `XDG_DATA_HOME` | New v2.0.0 | Base data directory for imported Hallmark themes |
| `VISUAL_CRAFT_RESERVED_LOOPBACK_PORTS` | New v2.0.0 | Optional comma-separated loopback ports (`1024..65535`) to block in addition to `9222` |
| `VISUAL_CRAFT_FEEDBACK_PATH` | Existing | Taste feedback JSONL path |
| `VISUAL_CRAFT_REFS_DIR` | Existing | Saved Like/Dislike reference directory |
| `VISUAL_CRAFT_ALLOWED_ROOTS` | Existing | Extra trusted roots for symlink-checked paths |
| `VISUAL_CRAFT_LEDGER_PATH` | Existing | Style ledger JSONL path |
| `VISUAL_CRAFT_CHROMIUM_PY` | Existing | Python interpreter used for Playwright Chromium |
| `VISUAL_CRAFT_REMOTION_DIR` | Existing | Isolated Remotion workspace path |
| `VISUAL_CRAFT_REMOTION_BROWSER` | Existing | Chromium executable path for Remotion |
| `GEMINI_API_KEY` | Existing | API key for direct Gemini image generation |
| `VISUAL_CRAFT_GEMINI_MODEL` | Existing | Override Gemini image model |
| `VISUAL_CRAFT_IMAGE_PROXY_URL` | Existing | Loopback HTTP proxy URL for image requests |

</details>

<details>
<summary>Security Safeguards & Packaging</summary>

- **SSRF & loopback isolation:** `run_dembrandt_extract` enforces pinned-IP global-unicast HTTPS, no redirects, `<=64 KiB`, and `15s` timeout. Browser `--url` requires exact-origin loopback ports `1024..65535` (refusing Chrome DevTools port `9222` plus any ports configured in `VISUAL_CRAFT_RESERVED_LOOPBACK_PORTS`), disables QUIC/WebRTC/DNS, caps body at `2 MiB`, DOM text at `512 KiB`, redirects at `<=3`, and applies raw-text/RCDATA HTML sanitization.
- **Hardened parsing & waivers:** `_HardenedCatalogLoader` forbids YAML aliases, anchors, and duplicate keys (`depth <= 8`, `nodes <= 2048`). Approver verification runs pre-NFKC confusable script checks.
- **Hallmark import safety:** Enforces `25 MiB` compressed / `50 MiB` uncompressed / `20:1` ratio / `200`-member caps, `O_NOFOLLOW` `dir_fd` traversal for `--from-dir`, raw SHA-256 checks before Pillow metadata-stripping re-encode and markdown sanitization, and mode-`0700` atomic swap.
- **Wheel & git hygiene:** Wheels include `data/*.yaml`, `data/hallmark-sha256-manifest.json`, `data/taste-deck/*.json`, and `data/taste-deck/*.jpg`, excluding `data/taste-deck/hm-*.{jpg,png,webp}` and `data/hallmark-themes/*`. `.gitignore` excludes `.visual-craft/`, `.visual-craft-scratch/`, `comparison.png`, `*.key`, and `*.pem`.

See [Security](SECURITY.md) for reporting guidance (currently summarizes `v1.0.0`).

</details>

## FAQ

**Do I need an API key to evaluate `visual-craft`?**
No. Core checks, `taste-quiz`, `image --provider mock`, and `pytest` run offline without API keys.

**When does `monthly-check` activate?**
It stays in standby until at least 10 scored runs are recorded.

**How do teams preserve brand consistency across runs?**
Pair grounded brand token extraction with `--brand-family` drift exemption and, where approved, Reflex `--waivers` provenance.

## Contributing

1. Fork the repository and create a branch.
2. Run `pytest` locally before opening a pull request.
3. Note any optional binaries tested.

## License

Released under the [MIT License](LICENSE). Third-party Hallmark themes carry [HALLMARK-MIT-LICENSE.txt](THIRD_PARTY_LICENSES/HALLMARK-MIT-LICENSE.txt). See [Security](SECURITY.md) and [CHANGELOG.md](CHANGELOG.md).

<!-- readme-craft:style=agent-workbench palette=cobalt-emerald layout=bento-2x2 diagram=three-zone-svg -->
