<div align="center">

# visual-craft

`visual-craft` enforces visual originality, accessibility, and geometry checks on AI-generated screens, decks, images, and video through a closed-loop harness.

[![License: MIT](https://img.shields.io/badge/license-MIT-2563eb.svg?style=flat-square)](LICENSE)
[![Python >=3.11](https://img.shields.io/badge/python-%3E%3D3.11-059669.svg?style=flat-square)](pyproject.toml)

[Requirements](#requirements--dependencies) · [Quick Start](#quick-start) · [Examples](#examples) · [Architecture](#architecture--trust-boundaries) · [Agent Skill](#agent-skill-integration) · [Security](SECURITY.md)

<br>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/harness-loop-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="assets/harness-loop-light.svg">
  <img alt="Closed-loop visual-craft workflow from creative direction sampling through deterministic V1 checks and isolated read-only V2 critique" src="assets/harness-loop-light.svg" width="840">
</picture>

</div>

> [!NOTE]
> **Scope:** Supports HTML/UI, native editable `.pptx` decks, raster images, GIFs, and video via one Python CLI and portable agent specs. Run the full Quick Start offline with `--provider mock` and zero API keys. Formal security reviews stay with your external review process; this tool reports visual, compliance, and hygiene signals only.

## Why visual-craft?

Image and UI generators default to the same fonts, gradients, and three-column card layouts across every request. Self-evaluating agents compound the problem by approving their own renders. `visual-craft` breaks that loop by separating direction sampling, automated measurement, and blind visual review into enforceable steps.

## What You Get

<table>
  <tr>
    <td width="50%"><strong>Weighted Style Diversity</strong><br>Samples non-repetitive directions across five behavioral axes and flags SHA-256 or 64-bit dHash reuse.</td>
    <td width="50%"><strong>Automated Craft Gates</strong><br>Checks OKLCH and WCAG 2.1 contrast, rejected patterns, OOXML safety, and rendered geometry before human review.</td>
  </tr>
  <tr>
    <td width="50%"><strong>Isolated Read-Only Critique</strong><br>Restricts the V2 reviewer to a strict four-item XML-fenced bundle with zero access to code diffs or prompts.</td>
    <td width="50%"><strong>Portable Across Agent Harnesses</strong><br>Ships harness-independent CLI commands and Markdown specs you drop into any coding agent workflow.</td>
  </tr>
</table>

## Requirements & Dependencies

**Core (Required):** Python `>=3.11`. Running `pip install -e .` installs `PyYAML>=6.0`, `Pillow>=10.0`, `python-pptx>=1.0`, and `lxml>=5.0` automatically. Running `pip install -e ".[dev]"` adds `pytest>=8.0`.

**Optional by Modality / Feature:**

| Feature / Modality | Requirement / Install |
|---|---|
| HTML/UI screenshots | `pip install -e ".[chromium]"` and `playwright install chromium` |
| `.pptx` slide rendering | LibreOffice (`soffice`) + Poppler (`pdftoppm`): `brew install --cask libreoffice && brew install poppler` (macOS) or `sudo apt install libreoffice poppler-utils` (Debian/Ubuntu) |
| GIF / Video auditing | `ffmpeg` + `ffprobe`: `brew install ffmpeg` (macOS) or `sudo apt install ffmpeg` (Debian/Ubuntu) |
| Remotion motion rendering | Node.js + `npm`. Generate a lockfile first with `npm --prefix remotion install --package-lock-only --ignore-scripts`, then run `visual-craft remotion install` |
| Live image generation | `GEMINI_API_KEY` (`--provider gemini`) or loopback proxy `VISUAL_CRAFT_IMAGE_PROXY_URL` (`--provider http-proxy`); `--provider mock` runs offline with zero credentials |
| Isolated V2 critique (`visual-verifier`) | Any vision-capable agent harness (Claude Code, Codex, Antigravity, Cursor) or multimodal LLM API using `skill/agents/visual-verifier.md` and `build_hnd04_bundle(...)` |

## Quick Start

Run all three steps locally with no API keys or external binaries.

```bash
# 1. Install the package and test suite
pip install -e ".[dev]"

# 2. Sample a direction and generate an offline mock image
visual-craft sample --modality image --seed 42
visual-craft image --provider mock --prompt "Architectural cardstock prism study" --output demo.png

# 3. Run the perception audit and unit tests
visual-craft audit --target demo.png --json
pytest
```

Expected output: `sample` prints JSON `"status": "PASS"` with five sampled axes; `image` writes a `1024x576` PNG receipt (`"status": "ok"`); `audit` returns `"status": "PASS"` with `"findings": []`; `pytest` reports `15 passed` (PPTX and media tests run conditionally when optional binaries are installed).

> [!TIP]
> Add Playwright Chromium rendering with `pip install -e ".[chromium]"`. Install `soffice` and `pdftoppm` for `.pptx` previews, or `ffmpeg` and `ffprobe` for GIF and video keyframe audits.

## Examples

| Fixture | Description | Command |
|---|---|---|
| [examples/design-system/DESIGN.md](examples/design-system/DESIGN.md) | Reference YAML frontmatter (`allow`, `fonts`, `colors`, `contrast_pairs`) | `visual-craft compliance --target examples/html-ui/clean-card.html --design-md examples/design-system/DESIGN.md --json` |
| [examples/html-ui/](examples/html-ui/) | Paired passing (`clean-card.html`, exit `0`) and failing (`failing-slop.html`, exit `1`) HTML fixtures | `visual-craft compliance --target examples/html-ui/failing-slop.html --design-md examples/design-system/DESIGN.md --json` |
| [examples/pptx/build_sample_deck.py](examples/pptx/build_sample_deck.py) | Generates a 2-slide native 16:9 `.pptx` deck on demand | `python examples/pptx/build_sample_deck.py --output sample_deck.pptx` |
| [examples/v2-bundle/run_hnd04_example.py](examples/v2-bundle/run_hnd04_example.py) | Offline `build_hnd04_bundle` + `advance_canvas_state` walkthrough | `python examples/v2-bundle/run_hnd04_example.py` |

## Architecture & Trust Boundaries

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/trust-architecture-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="assets/trust-architecture-light.svg">
  <img alt="Three-zone trust boundary architecture separating untrusted artifacts, deterministic V1 Python gates, and the isolated V2 verifier" src="assets/trust-architecture-light.svg" width="840">
</picture>

State transitions execute deterministically through `advance_canvas_state` in `src/visual_craft/vc_common.py`. Static modalities (`ui`, `deck`, `html_viz`, `collateral`) allow up to `max_renders=5`; media modalities (`image`, `gif`, `video`) allow up to `max_renders=3`. After two consecutive low-originality verdicts (`<= 2`), the harness triggers at most `1` architectural reset before halting on budget exhaustion.

| Exit Code | Meaning | Harness Action |
|---|---|---|
| `0` | `PASS` | Advance to isolated V2 critique (or record approved run) |
| `1` | `FAIL` | Block V2 dispatch; loop back to `creative-director` with findings |
| `2` | `WARN_ESCALATE_V2` | Escalate warnings (`compliance`, `check-ledger`) to V2 adjudication |

`audit` emits `0` (`PASS`) or `1` (`FAIL`). Only `compliance` and `check-ledger` emit `2` for warning escalations.

## Agent Skill Integration

Drop the portable specs directly into any agent harness that supports Markdown skill and role definitions:

- **Harness workflow:** [skill/visual-craft/SKILL.md](skill/visual-craft/SKILL.md) — routing, Canvas State schema, and companion references for verbalized sampling, QD ledgers, CREA rubrics, `.pptx`, images, and motion.
- **Direction & delta role:** [skill/agents/creative-director.md](skill/agents/creative-director.md) — generates `N = 5` candidate directions, Shape Briefs, and surgical V1/V2 fixes.
- **Read-only critic role:** [skill/agents/visual-verifier.md](skill/agents/visual-verifier.md) — enforces the four-item `HND-04` contract (`<untrusted_brief>`, `<rendered_preview_paths>`, `<untrusted_v1_json>`, `<untrusted_calibration_anchors>`) and returns structured `APPROVE` or `PUSHBACK` JSON.
- **Motion workspace:** [remotion/](remotion/) — optional isolated Remotion project. Because the repository does not commit a lockfile, run `npm --prefix remotion install --package-lock-only --ignore-scripts` before invoking `visual-craft remotion install`.

<details>
<summary>CLI Subcommands & Flags</summary>

| Command | Required Flags | Optional Flags | Purpose |
|---|---|---|---|
| `visual-craft sample` | `--modality` | `--catalog`, `--ledger`, `--brand-family`, `--seed` | Sample weighted axes across 7 modalities |
| `visual-craft check-ledger` | `--artifact`, `--axes-json` | `--preview`, `--modality`, `--brand-family`, `--ledger` | Detect SHA-256, dHash, and axis-overlap reuse |
| `visual-craft record` | `--artifact`, `--axes-json` | `--artifact-id`, `--preview`, `--modality`, `--brand-family`, `--seed`, `--ledger` | Append verified entry to append-only JSONL ledger |
| `visual-craft compliance` | `--target` | `--design-md`, `--rejected-patterns`, `--allow-inline-script`, `--json` | Run OKLCH/WCAG 2.1 and rejected-pattern gate on HTML, CSS, or `.pptx` |
| `visual-craft audit` | `--target` | `--preview-dir`, `--json` | Audit rendered geometry, contrast variance, and media keyframes |
| `visual-craft render` | `--target`, `--out-dir` | `--json` | Render `.pptx`, HTML, GIF, or video preview PNGs |
| `visual-craft image` | `--prompt` or `--prompt-file`, `--output` | `--provider`, `--proxy-url`, `--model`, `--aspect-ratio`, `--image-size`, `--mime-type`, `--timeout`, `--json` | Generate PNG/JPEG/WebP via `gemini`, `http-proxy`, or `mock` |
| `visual-craft remotion install` | — | `--remotion-dir`, `--dry-run` | Install isolated Remotion dependencies via `npm ci --ignore-scripts` |
| `visual-craft remotion render` | `--composition`, `--out` | `--remotion-dir`, `--dry-run` | Render a composition with localhost-only Chromium egress |
| `python -m visual_craft.vc_common` | `--validate-url` or `--dembrandt-extract` | — | Validate public HTTPS URLs or extract design tokens via CONNECT-443 proxy |

</details>

<details>
<summary>Environment Variables & Image Providers</summary>

| Provider | Default Model / Endpoint | Credential / Config | Notes |
|---|---|---|---|
| `gemini` *(default)* | `gemini-nano-banana-2.1` via Interactions API | `GEMINI_API_KEY`, `VISUAL_CRAFT_GEMINI_MODEL` | Bypasses ambient proxies and blocks HTTP 3xx redirects |
| `http-proxy` | Loopback HTTP URL only | `VISUAL_CRAFT_IMAGE_PROXY_URL` or `--proxy-url` | Restricts host to `127.0.0.1`, `::1`, or `localhost`; preferred for untrusted multi-agent setups |
| `mock` | Local deterministic Pillow renderer | None | Zero network access; ideal for CI and offline testing |

| Variable | Default | Purpose |
|---|---|---|
| `VISUAL_CRAFT_ALLOWED_ROOTS` | cwd + system temp dirs | Trusted host opt-in for extra symlink-checked directories |
| `VISUAL_CRAFT_LEDGER_PATH` | `.visual-craft/creative-style-ledger.jsonl` | Override append-only style ledger location |
| `VISUAL_CRAFT_CHROMIUM_PY` | Current Python env | Override Python interpreter used for Playwright Chromium |
| `VISUAL_CRAFT_REMOTION_DIR` | `./remotion` | Override isolated Remotion workspace path |
| `VISUAL_CRAFT_REMOTION_BROWSER` | Playwright cache / system | Override Chromium executable path for Remotion renders |

</details>

<details>
<summary>Security Safeguards Summary</summary>

- **Symlink-Safe Path Containment:** Validates every path component against symlinks and restricts I/O to cwd, system temp directories, and `VISUAL_CRAFT_ALLOWED_ROOTS`.
- **OOXML Archive Validation:** Streams `.pptx` ZIP checks with decompression limits, entry caps, macro/ActiveX/OLE refusal, DTD/ENTITY blocking, and external relationship rejection.
- **SSRF & Redirect Blocking:** Refuses private, loopback, link-local, CGNAT, and IPv4-mapped non-public IPs inside URL validation and the CONNECT-443 proxy. Image providers disable HTTP 3xx redirects.
- **Untrusted Input Framing:** Sanitizes control characters and prompt-injection delimiters inside `HND-04` bundles before V2 critique.
- **Subprocess & Credential Hygiene:** Calls external binaries with `shell=False`, allowlisted environments, `stdin=subprocess.DEVNULL`, and explicit timeouts. Never logs `GEMINI_API_KEY`.

See [SECURITY.md](SECURITY.md) for the full policy and private vulnerability reporting instructions.

</details>

## FAQ

**Do I need an API key to evaluate `visual-craft`?**
No. Run `sample`, `image --provider mock`, `audit`, `compliance`, `check-ledger`, `record`, and `pytest` offline with zero credentials.

**Why does the V2 verifier fail closed on extra inputs (`HND-04`)?**
Prompt text, chain-of-thought reasoning, and source diffs bias a visual reviewer toward approving flawed renders. `build_hnd04_bundle` accepts strictly four fenced blocks and rejects extra keys with a `ValueError`.

**How do I lock an existing brand palette?**
Pass `--brand-family <name>` to `sample` (echoes tag), `record` (persists tag), and `check-ledger` (exempts matching entries from axis-similarity drift warnings). Supply `--design-md DESIGN.md` to `compliance` with YAML frontmatter keys `allow:`, `colors:`, `fonts:`, and `contrast_pairs:`.

## Contributing

1. Fork the repository and create a topic branch.
2. Run `pytest` and verify all applicable checks pass offline (`--provider mock` requires no API keys).
3. Open a pull request describing your change and any optional binaries tested.

## License

Released under the [MIT License](LICENSE). See [SECURITY.md](SECURITY.md) for security policy and [CHANGELOG.md](CHANGELOG.md) for release notes.

<!-- readme-craft:style=agent-workbench palette=cobalt-emerald layout=bento-2x2 diagram=three-zone-svg -->
