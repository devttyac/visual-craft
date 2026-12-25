# Changelog

All notable changes to `visual-craft` are documented in this file.

## [Unreleased]

## [2.0.0] - 2026-12-24

### Added
- **7 Hallmark-inspired v2.0 upgrades** (pure-Python core, zero bundled Hallmark preview images or theme packs in the wheel):
  1. **Grounded Brand Token Extraction & Memory-Hex Ban (`vc_common.py`, `rejected-patterns.yaml`)**: `extract_brand_color_tokens` and SSRF-hardened `run_dembrandt_extract` enforce grounded token sources (`DESIGN.md`, explicit user tokens, or proxied extraction) alongside strict OKLCH/hex validation.
  2. **3-Tier Compliance Gate (`design_compliance_gate.py`)**: Immutable `Floor` (unwaivable), `Reflex` (waivable strictly via validated external human provenance), and `Finish` (advisory) rule taxonomy via `RULE_TIER_MAP` and `get_rule_tier`.
  3. **Hardened Real-Browser Web Perception Probes (`render_capture.py`, `visual_perception_audit.py`)**: Exact-origin loopback `--url` probing with DNS/QUIC/WebRTC/redirect/WS/meta-refresh/srcdoc/body-size guards, focus-visible pixel-delta probe, webfont load warnings, and raw-text/RCDATA HTML sanitization.
  4. **Redesign Preservation & Hidden-DOM Exclusion (`visual_perception_audit.py`, `vc_common.py`)**: `_RedesignInventoryParser`, CSS rule/visibility matching, and `audit_redesign_preservation` ensure interactive controls and copy are not silently dropped while excluding hidden DOM elements.
  5. **8-State Component Audit Matrix (`render_capture.py`, `visual_perception_audit.py`)**: Deterministic checks and contact-sheet stitching across `default`, `hover`, `focus-visible`, `active`, `disabled`, `loading`, `error`, and `success` states.
  6. **Caller-Held Nonce Checkpoint State Machine (`vc_common.py`)**: `advance_canvas_state` enforces `checkpoint_pending -> checkpoint_approved -> full_build` progression with immutable preview copies, SHA-256 bindings, external nonce digests, and strict `validate_v2_receipt` verification.
  7. **Curated Starter Style Packs & Hardened YAML Catalog (`style-catalog.yaml`, `style_ledger.py`, `taste_tournament.py`)**: `10` starter style packs across `4` polarities (`crisp-daylight`, `obsidian-dark`, `editorial-paper`, `high-contrast-swiss`) parsed via `_HardenedCatalogLoader` (no anchors/aliases/merge keys) and exposed via `visual-craft starter-packs`.
- **4 `prose_anchor` Floor Bans** in `src/visual_craft/data/rejected-patterns.yaml`: `anti-fake-metrics`, `anti-fake-testimonials`, `anti-fake-logo-bars`, and `anti-memory-hex-brand-colors` (prose-anchored Floor checks are enforced through structured gate loading and V2 visual review rather than naive regex heuristics).
- **Optional `import-hallmark` CLI Subcommand**: `visual-craft import-hallmark` imports MIT-licensed Hallmark theme assets locally without bloating the PyPI wheel (`0 MiB` bundled Hallmark images); gracefully reports unavailable module when `visual_craft.hallmark_importer` is not installed.
- **MIT Attribution**: Added `THIRD_PARTY_LICENSES/HALLMARK-MIT-LICENSE.txt` acknowledging MIT-licensed Hallmark design inspiration.
- **`theme-craft` Brand Family Compatibility**: Style ledger `--brand-family theme-craft-<slug>` cleanly scopes repeat checks for companion `theme-craft` projects.
- **Environment Configuration**:
  - `VISUAL_CRAFT_CHROMIUM_PY`: Optional path to a Playwright-enabled Python interpreter (gracefully fails closed when unset and Playwright is not installed in the active interpreter; no hardcoded private paths).
  - `VISUAL_CRAFT_HUMAN_APPROVERS`: Comma-separated human approver allowlist for external Reflex waivers (fail-closed empty when unset; never read from workspace/cwd/temp).
  - `VISUAL_CRAFT_HALLMARK_INDEX`: Optional path to a locally generated Hallmark `index.json` allowlist for strict starter-pack slug checking.
  - `VISUAL_CRAFT_RESERVED_LOOPBACK_PORTS`: Optional comma-separated decimal loopback ports (`1024..65535`) to reserve in addition to the default `{9222}` when running `--url` capture (fails closed on invalid or out-of-range values).
- **Ignore Rules**: Added `.visual-craft-scratch/` and `comparison.png` to `.gitignore` alongside existing `*.key` rules.

### Changed
- Bumped package version from `1.0.0` to `2.0.0`.
- Added explicit `[tool.setuptools.exclude-package-data]` guards excluding any `hm-*.{jpg,png,webp}` or `data/hallmark-themes/*` files from built distributions.
- Hardened `taste_tournament.load_style_catalog` to delegate to `style_ledger.load_and_validate_catalog` while preserving the clean 32-card bundled deck and pluggable `image_providers`.

### Previously Added (Post-1.0.0)
- Split-role SaaS UI benchmarking reference (`skill/visual-craft/references/saas-ui-patterns.md`) fusing `saasui.design` (shipped product UX/IA) with `dribbble.com` (expressive visual craft), wired into `SKILL.md` and `creative-director.md`, while `visual-verifier.md` uses `crea-rubric.md` Section C with explicit no-network prohibition.
- Four shipped SaaS dashboard `layout_archetype` entries in `src/visual_craft/data/style-catalog.yaml` (`metric-rail-plus-canvas`, `collapsible-inspector-workspace`, `filter-bar-dense-ledger`, `timeline-activity-stream`).
- `dribbble-concept-over-utility` prose calibration anchor in `src/visual_craft/data/rejected-patterns.yaml` to reinforce Clarity Overrides Novelty in V2 review.

## [1.0.0] - 2026-12-19

### Added
- Standalone Python package (`visual-craft`) with unified CLI subcommands: `sample`, `check-ledger`, `record`, `compliance`, `audit`, `render`, `image`, and `remotion`.
- Deterministic V1 design compliance gate (`design_compliance_gate.py`) with OKLCH/WCAG 2.1 contrast auditing, rejected-pattern checks, and `DESIGN.md` frontmatter `allow` overrides.
- Deterministic V1 rendered perception & structural geometry audit (`visual_perception_audit.py`) for HTML/UI, native `.pptx`, raster images, GIFs, and videos.
- Quality-diversity style ledger (`style_ledger.py`) with weighted axis sampling, SHA-256 exact asset reuse detection, and 64-bit dHash near-duplicate detection.
- Shared security controls (`vc_common.py`): symlink-safe root-contained path validation, StruQ XML delimiter sanitization, OOXML `.pptx` archive inspection, SSRF-validating CONNECT-443 proxy, bounded Canvas State progression, and strict 4-item HND-04 V2 bundle builder.
- Pluggable image provider abstraction (`image_providers.py`) supporting `gemini` (direct Google Gemini Interactions API via `GEMINI_API_KEY`), `http-proxy` (loopback-only local key proxy), and `mock` (offline deterministic PNG generator).
- Cross-platform binary discovery for LibreOffice (`soffice`), `pdftoppm`, `ffmpeg`, `ffprobe`, and optional Playwright Chromium rendering.
- Optional `remotion/` starter workspace with locked-down `remotion_runner.py` wrapper (`--ignore-scripts`, lockfile check, localhost-only egress blocking).
- Portable, harness-independent Agent Skill specification and references under `skill/visual-craft/` plus `creative-director` and `visual-verifier` agent specs under `skill/agents/`.
- Comprehensive `pytest` suite including must-block and must-pass security/compliance canaries, CLI tests, image provider tests, and clean-room hygiene checks.
