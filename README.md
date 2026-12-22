<div align="center">

# visual-craft

`visual-craft` is a closed-loop visual verification and orchestration harness that wraps any AI coding agent or generator with enforceable runtime gates, bounded retries, zero-token taste calibration, and blind critique.

[![License: MIT](https://img.shields.io/badge/license-MIT-2563eb.svg?style=flat-square)](LICENSE)
[![Python >=3.11](https://img.shields.io/badge/python-%3E%3D3.11-059669.svg?style=flat-square)](pyproject.toml)

[Taste Studio](#design-inventory--taste-studio) · [Requirements](#requirements--dependencies) · [Quick Start](#quick-start) · [Examples](#examples) · [Architecture](#architecture--trust-boundaries) · [Agent Skill](#agent-skill-integration) · [Security](SECURITY.md)

<br>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/harness-loop-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="assets/harness-loop-light.svg">
  <img alt="Closed-loop visual-craft workflow from creative direction sampling through deterministic V1 checks and isolated read-only V2 critique" src="assets/harness-loop-light.svg" width="840">
</picture>

</div>

> [!NOTE]
> **Scope:** Supports HTML/UI, native editable `.pptx` decks, raster images, GIFs, and video through one Python CLI and portable agent specs. Run the Quick Start and Taste Studio offline with zero API keys. Formal security reviews remain with your external review process; this tool reports visual, compliance, and hygiene signals only.

## Why visual-craft?

Prompt packs and linters cannot stop an AI generator from shipping repetitive layouts or approving its own flawed renders. `visual-craft` enforces runtime transitions around Claude Code, Codex, Antigravity, Cursor, or CI—replacing LLM self-assessment with deterministic craft gates, bounded retries, and blind review before anything ships.

## What You Get

<table>
  <tr>
    <td width="50%"><strong>Deterministic State Machine</strong><br>Enforces <code>one-shot</code> and opt-in <code>deep</code> render caps, weakest-dimension patching, <code>crea_ci</code> regression rollback, one architectural reset, and halt-on-cap in Python.</td>
    <td width="50%"><strong>Hard Separation of Duties</strong><br>Splits direction, generation, automated V1 checks, and blind V2 review across isolated roles—with optional <code>--reference</code> side-by-side PNG stitching.</td>
  </tr>
  <tr>
    <td width="50%"><strong>Automated Diversity &amp; Craft Gates</strong><br>Samples non-repetitive axes and blocks contrast, geometry, OOXML, hash-reuse, and slop violations before review.</td>
    <td width="50%"><strong>Zero-Token Taste Calibration</strong><br>Captures visual preferences locally in a built-in studio deck and feeds approved anchors into future blind V2 reviews without paid APIs.</td>
  </tr>
</table>

## Design Inventory & Taste Studio

Launch the built-in studio locally for **`$0.00`**, **0 LLM tokens**, and **no Docker**:

```bash
visual-craft taste-quiz
```

Powered by a pure Python stdlib loopback server on `127.0.0.1`, it ships a bundled **32-card studio deck** (`src/visual_craft/data/taste-deck/`, `deck.json` v2.0.0, `800x600` JPEGs) across **5 modalities** and **20 categories**: HTML/UI (`16`), Slide Decks (`4`), Raster Images (`4`), GIFs & Motion (`4`), and Video (`4`).

<table>
  <tr>
    <td width="50%" valign="top">
      <img src="assets/taste-studio-quiz.png" alt="Blind A/B Taste Quiz showing side-by-side cards, Show style tags toggle, reason chips, and keyboard voting controls">
      <br><strong>A/B Taste Quiz:</strong> Upfront Artifact Type / Category / Rounds (<code>4</code>/<code>6</code>/<code>8</code>) picker (<code>--skip-picker</code> to jump in), blind side-by-side grading with <code>Show style tags</code>, 6 reason chips, and keyboard shortcuts (<code>←</code>, <code>→</code>, <code>↓</code>, <code>Space</code>).
    </td>
    <td width="50%" valign="top">
      <img src="assets/taste-studio-browse.png" alt="Browse Categories view with modality filter pills above a colored category folder grid showing design counts">
      <br><strong>Browse Categories (<code>--browse-mode</code>):</strong> 5-modality filter pills above a colored category folder grid with live counts (bundled + saved Likes). Rate cards (<code>Like</code>/<code>Dislike</code>), queue <code>More like this</code> variations, or click <code>Generate Fresh Batch</code>.
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <img src="assets/taste-studio-paste.png" alt="Paste Reference dropzone accepting clipboard or drag-and-drop PNG, JPEG, WebP, or GIF images with verdict and category selectors">
      <br><strong>Paste Reference (<code>--paste-mode</code>):</strong> <code>Cmd+V</code> / <code>Ctrl+V</code> or drag-and-drop PNG, JPEG, WebP, or <strong>GIF</strong> (max 5 MB, header-validated, SVG/HTML refused). Saves <code>0o600</code> to <code>&lt;refs-dir&gt;/&lt;likes|dislikes&gt;/&lt;modality&gt;/&lt;category&gt;/</code>; Likes appear live in Browse &amp; Quiz.
    </td>
    <td width="50%" valign="top">
      <img src="assets/taste-studio-history.png" alt="My History tab displaying saved Like and Dislike screenshots alongside newest-first past selections and ratings">
      <br><strong>My History (<code>--history-mode</code>):</strong> Review both Saved Screenshots (<code>likes/</code> + <code>dislikes/</code>, filterable by verdict and artifact type) and newest-first Past Selections &amp; Ratings. Dislikes stay preview-only and never enter Browse or Quiz pools.
    </td>
  </tr>
</table>

For air-gapped workflows, export a standalone quiz with `--static-html quiz.html` and import saved picks using `--import-results taste-quiz-results.json` with explicit `--seed` (verified fail-closed via `pairs_sha256`).

## Continuous Taste Learning Loop

Every quiz pick, folder rating, and pasted reference closes the calibration loop locally with zero API spend:

1. **Log & calibrate (`visual-craft feedback`):** `record`, `summary`, and `promote-candidates` store append-only `0o600` `LOCK_EX` entries in `taste-feedback.jsonl` (`VISUAL_CRAFT_FEEDBACK_PATH`, default `./.visual-craft/taste-feedback.jsonl`). Approved positive and negative anchors flow into `<untrusted_calibration_anchors>` on future V2 reviews.
2. **Human-gated bans:** Recurring dislike tags surface through `promote-candidates` for explicit human approval before editing `rejected-patterns.yaml`—never auto-editing the ban list.
3. **Standby drift check (`visual-craft monthly-check`):** Runs free tests and repeat-dislike checks immediately, stays in zero-token standby (`STANDBY_OK`) below `10` scored runs (`--min-ratings`), and triggers judge-vs-human drift alerting (`ACTIVE_DRIFT_WARN`, exit `2`) once `>= 10` scored runs exist or `--activate` is passed. Never calls paid LLM APIs.

## Requirements & Dependencies

**Core (Required):** Python `>=3.11`. `pip install -e .` installs `PyYAML>=6.0`, `Pillow>=10.0`, `python-pptx>=1.0`, and `lxml>=5.0`. `pip install -e ".[dev]"` adds `pytest>=8.0`.

| Feature / Modality | Requirement / Install |
|---|---|
| HTML/UI screenshots | `pip install -e ".[chromium]"` and `playwright install chromium` |
| `.pptx` slide rendering | LibreOffice (`soffice`) + Poppler (`pdftoppm`): `brew install --cask libreoffice && brew install poppler` or `sudo apt install libreoffice poppler-utils` |
| GIF / Video auditing | `ffmpeg` + `ffprobe`: `brew install ffmpeg` or `sudo apt install ffmpeg` |
| Remotion motion rendering | Node.js + `npm`; run `npm --prefix remotion install --package-lock-only --ignore-scripts`, then `visual-craft remotion install` |
| Live image generation | `GEMINI_API_KEY` (`--provider gemini`) or loopback `VISUAL_CRAFT_IMAGE_PROXY_URL` (`--provider http-proxy`); `--provider mock` runs offline |
| Isolated V2 critique (`visual-verifier`) | Any vision-capable agent harness using `skill/agents/visual-verifier.md` and `build_hnd04_bundle(...)` |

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

Expected output: `sample` prints JSON `"status": "PASS"` with five sampled axes; `image` writes a `1024x576` PNG receipt (`"status": "ok"`); `audit` returns `"status": "PASS"` with `"findings": []`; `pytest` reports `21 passed` (PPTX and media tests run conditionally when optional binaries are installed).

> [!TIP]
> Ready to calibrate your visual taste right away? Run `visual-craft taste-quiz` to open the local 4-tab studio with zero tokens and zero setup.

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

Four isolated roles drive the loop: `creative-director` proposes directions and surgical fixes, the executor renders the artifact (with optional `--reference` side-by-side `REFERENCE | CANDIDATE` PNG stitching in `visual-craft render`), deterministic V1 Python gates emit `exit 0/1/2`, and the read-only V2 `visual-verifier` inspects rendered pixels inside a strict four-item XML-fenced `HND-04` bundle with zero access to prompts or code diffs.

`advance_canvas_state` in `src/visual_craft/vc_common.py` enforces retry budgets deterministically:

- **`one-shot` mode (default):** `max_renders=5` for static modalities (`ui`, `deck`, `html_viz`, `collateral`), `3` for media (`image`, `gif`, `video`).
- **`deep` mode (opt-in):** `max_renders=10` static / `6` media, adding weakest-dimension patching and `crea_ci` regression rollback (`v2_regression_rollback`).
- **Architectural reset & halt:** Two consecutive low-originality verdicts (`<= 2`) trigger at most `1` reset (`resets_used < 1`); exhausting the budget fails closed (`"status": "halted_unresolved"`).

| Exit Code | Meaning | Harness Action |
|---|---|---|
| `0` | `PASS` | Advance to isolated V2 critique (or record approved run) |
| `1` | `FAIL` | Block V2 dispatch; loop back to `creative-director` with findings |
| `2` | `WARN_ESCALATE_V2` | Escalate warnings (`compliance`, `check-ledger`) or drift (`monthly-check`) |

## Agent Skill Integration

Drop the CLI, Markdown specs, and YAML catalogs into Claude Code, Codex, Antigravity, Cursor, or CI:

- **Harness workflow:** [skill/visual-craft/SKILL.md](skill/visual-craft/SKILL.md) — routing, Canvas State schema, and companion references for verbalized sampling, QD ledgers, CREA rubrics, `.pptx`, images, and motion.
- **Taste Studio guide:** [skill/visual-craft/references/taste-tournament.md](skill/visual-craft/references/taste-tournament.md) — 4-tab studio workflow, offline export/import verification, and loopback security contract.
- **SaaS UI pattern fusion:** [skill/visual-craft/references/saas-ui-patterns.md](skill/visual-craft/references/saas-ui-patterns.md) — splits `modality: ui` benchmarking across shipped UX and visual craft without scraping galleries.
- **YAML catalogs:** [src/visual_craft/data/style-catalog.yaml](src/visual_craft/data/style-catalog.yaml) (**10** UI `layout_archetype` entries, **38** total across 7 modalities) and [src/visual_craft/data/rejected-patterns.yaml](src/visual_craft/data/rejected-patterns.yaml) (**6** patterns: **2** deterministic, **4** prose anchors).
- **Direction & critic roles:** [skill/agents/creative-director.md](skill/agents/creative-director.md) (`N = 5` directions, Shape Briefs, targeted fixes) and [skill/agents/visual-verifier.md](skill/agents/visual-verifier.md) (read-only four-item `HND-04` critic returning `APPROVE` or `PUSHBACK` JSON).
- **Motion workspace:** [remotion/](remotion/) — optional isolated Remotion project; generate a lockfile before running `visual-craft remotion install`.

<details>
<summary>CLI Subcommands & Flags</summary>

| Command | Required Flags | Optional Flags | Purpose |
|---|---|---|---|
| `visual-craft sample` | `--modality` | `--catalog`, `--ledger`, `--brand-family`, `--seed` | Sample weighted axes across 7 modalities |
| `visual-craft check-ledger` | `--artifact`, `--axes-json` | `--preview`, `--modality`, `--brand-family`, `--ledger` | Detect SHA-256, dHash, and axis-overlap reuse |
| `visual-craft record` | `--artifact`, `--axes-json` | `--artifact-id`, `--preview`, `--modality`, `--brand-family`, `--seed`, `--ledger` | Append verified entry to append-only JSONL ledger |
| `visual-craft compliance` | `--target` | `--design-md`, `--rejected-patterns`, `--allow-inline-script`, `--json` | Run OKLCH/WCAG 2.1 and rejected-pattern gate on HTML, CSS, or `.pptx` |
| `visual-craft audit` | `--target` | `--preview-dir`, `--json` | Audit rendered geometry, contrast variance, and media keyframes |
| `visual-craft render` | `--target`, `--out-dir` | `--reference`, `--json` | Render `.pptx`, HTML, GIF, or video PNGs (optional side-by-side `REFERENCE \| CANDIDATE`) |
| `visual-craft image` | `--prompt` or `--prompt-file`, `--output` | `--provider`, `--proxy-url`, `--model`, `--aspect-ratio`, `--image-size`, `--mime-type`, `--timeout`, `--json` | Generate PNG/JPEG/WebP via `gemini`, `http-proxy`, or `mock` |
| `visual-craft remotion` | `install` or `render` (`--composition`, `--out`) | `--remotion-dir`, `--dry-run` | Install isolated deps (`npm ci --ignore-scripts`) or render with localhost-only egress |
| `visual-craft feedback` | `record` (`--slug`, `--modality`, `--verdict`), `summary`, or `promote-candidates` | `--human-score`, `--judge-crea-ci`, `--preview-path`, `--tags`, `--note`, `--feedback-log`, `--modality`, `--limit`, `--min-count`, `--rejected-patterns` | Append `0o600` ratings, summarize anchors, and list repeat-dislike candidates |
| `visual-craft taste-quiz` | — | `--modality`, `--category`, `--rounds`, `--seed`, `--catalog`, `--image-dir`, `--refs-dir`, `--browse-mode`, `--paste-mode`, `--history-mode`, `--skip-picker`, `--feedback-log`, `--rejected-patterns`, `--static-html`, `--import-results`, `--timeout`, `--no-open` | Run zero-token 4-tab local Taste Studio or export/import offline quiz |
| `visual-craft monthly-check` | — | `--feedback-log`, `--rejected-patterns`, `--min-ratings`, `--activate`, `--skip-canaries`, `--json` | Run standby health checks and judge-vs-human drift alerting |
| `python -m visual_craft.vc_common` | `--validate-url` or `--dembrandt-extract` | — | Validate public HTTPS URLs or extract tokens via CONNECT-443 proxy |

</details>

<details>
<summary>Environment Variables & Image Providers</summary>

| Variable | Default | Purpose |
|---|---|---|
| `VISUAL_CRAFT_FEEDBACK_PATH` | `./.visual-craft/taste-feedback.jsonl` | Override append-only human taste feedback log path |
| `VISUAL_CRAFT_REFS_DIR` | `./.visual-craft/taste-refs` | Override saved Like/Dislike reference screenshot directory |
| `VISUAL_CRAFT_ALLOWED_ROOTS` | cwd + system temp dirs | Trusted host opt-in for extra symlink-checked directories |
| `VISUAL_CRAFT_LEDGER_PATH` | `.visual-craft/creative-style-ledger.jsonl` | Override append-only style ledger location |
| `VISUAL_CRAFT_CHROMIUM_PY` | Current Python env | Override Python interpreter used for Playwright Chromium |
| `VISUAL_CRAFT_REMOTION_DIR` | `./remotion` | Override isolated Remotion workspace path |
| `VISUAL_CRAFT_REMOTION_BROWSER` | Playwright cache / system | Override Chromium executable path for Remotion renders |
| `GEMINI_API_KEY` | Unset (required for `gemini`) | API key for direct Gemini Interactions API image requests |
| `VISUAL_CRAFT_GEMINI_MODEL` | `gemini-nano-banana-2.1` | Override default Gemini image model |
| `VISUAL_CRAFT_IMAGE_PROXY_URL` | Unset (required for `http-proxy`) | Loopback HTTP proxy URL (`127.0.0.1`, `::1`, or `localhost`) |

Image providers: `gemini` (direct API, redirects blocked), `http-proxy` (loopback-only; preferred for untrusted multi-agent environments), and `mock` (offline Pillow renderer, zero credentials).

</details>

<details>
<summary>Security Safeguards Summary</summary>

- **Taste Studio Loopback & CSRF Hardening:** Binds strictly to `127.0.0.1` on an ephemeral port, enforces exact `Host`, `Origin`, and `Sec-Fetch-Site` checks, and validates per-session CSPRNG `X-VC-Token` headers.
- **Strict CSP & Content Validation:** Serves images with `default-src 'none'` and `nosniff`, validates PNG/JPEG/WebP/GIF headers structurally (refusing SVG/HTML), and isolates saved Dislikes so they stay preview-only inside My History and never enter Browse or Quiz pools.
- **Atomic Safe Writes & Path Containment:** Checks every path component against symlinks inside cwd, temp dirs, and `VISUAL_CRAFT_ALLOWED_ROOTS`, saving uploads and JSONL entries with `O_NOFOLLOW` and `0o600` permissions.
- **OOXML, SSRF & Subprocess Hygiene:** Validates `.pptx` ZIP archives against bombs, macros, DTDs, and external links; blocks non-public IPs and HTTP 3xx redirects; invokes external binaries with `shell=False`, allowlisted environments, and never logs `GEMINI_API_KEY`.
- **Untrusted Input Framing:** Sanitizes control characters and prompt-injection delimiters inside `HND-04` bundles and `<untrusted_calibration_anchors>`.

See [SECURITY.md](SECURITY.md) for the full policy and private vulnerability reporting instructions.

</details>

## FAQ

**Do I need an API key to evaluate `visual-craft` or the Taste Studio?**
No. `taste-quiz`, `sample`, `image --provider mock`, `audit`, `compliance`, `check-ledger`, `record`, `feedback`, `monthly-check`, and `pytest` all run offline with zero credentials.

**Why does the V2 verifier fail closed on extra inputs (`HND-04`)?**
Prompts, reasoning traces, and source diffs bias reviewers toward approving flawed renders. `build_hnd04_bundle` accepts strictly four fenced blocks and raises `ValueError` on extra keys.

**How do I lock an existing brand palette?**
Pass `--brand-family <name>` to `sample`, `record`, and `check-ledger` to exempt matching entries from axis-similarity drift warnings. Supply `--design-md DESIGN.md` to `compliance` with `allow:`, `colors:`, `fonts:`, and `contrast_pairs:`.

## Contributing

1. Fork the repository and create a topic branch.
2. Run `pytest` and verify offline checks pass (`--provider mock` requires no API keys).
3. Open a pull request describing your change and any optional binaries tested.

## License

Released under the [MIT License](LICENSE). See [SECURITY.md](SECURITY.md) for security policy and [CHANGELOG.md](CHANGELOG.md) for release notes.

<!-- readme-craft:style=agent-workbench palette=cobalt-emerald layout=bento-2x2 diagram=three-zone-svg -->
