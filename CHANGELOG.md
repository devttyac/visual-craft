# Changelog

All notable changes to `visual-craft` are documented in this file.

## [Unreleased]

### Added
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
