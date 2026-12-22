<div align="center">

# visual-craft

An end-to-end visual quality, anti-slop diversity, zero-token taste-calibration, and isolated critique platform across **5 creative modalities** — wrapping any AI coding agent or generator with enforceable Python gates, a built-in design studio, continuous preference learning, and blind review before anything ships.

[![License: MIT](https://img.shields.io/badge/license-MIT-2563eb.svg?style=flat-square)](LICENSE)
[![Python >=3.11](https://img.shields.io/badge/python-%3E%3D3.11-059669.svg?style=flat-square)](pyproject.toml)

[Capabilities](#whats-inside--full-platform-capabilities) · [Modalities](#modality-coverage-matrix) · [Taste Studio](#design-inventory--taste-studio) · [Learning Loop](#continuous-taste-learning-loop) · [Quick Start](#quick-start) · [Architecture](#architecture--trust-boundaries) · [Agent Skill](#agent-skill-integration) · [Security](SECURITY.md)

<br>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/harness-loop-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="assets/harness-loop-light.svg">
  <img alt="Four-stage closed-loop visual-craft workflow: Sample and Direct, Build and V1 Gate, Isolate and Release, and zero-token Taste Studio and Learning Loop" src="assets/harness-loop-light.svg" width="840">
</picture>

</div>

> [!NOTE]
> **Scope:** Supports HTML/UI screens, native editable `.pptx` decks, raster images, animated GIFs, and MP4/WebM video through a single Python CLI and portable Agent Skill specs. Both the Quick Start and the 4-tab Taste Studio run offline with zero API keys. Formal security reviews remain with your external review process; this tool reports visual, compliance, and hygiene signals only.

## Why visual-craft?

Prompt packs and static linters cannot fix how AI visual workflows actually fail in practice:

| Generic AI visual workflow | With `visual-craft` |
|---|---|
| **Template convergence:** Repeats the same dark-slate shell, cookie-cutter card grid, or bullet-list slides across runs. | **Forced diversity:** Samples across **38** primary archetypes in **7** catalog modalities and blocks SHA-256, dHash, and axis-overlap reuse. |
| **Forgotten preferences:** You re-explain what good looks like in every new prompt and thread. | **Persistent taste memory:** A zero-token local Taste Studio captures A/B picks, folder ratings, and pasted references into calibration anchors. |
| **Blind-spot self-grading:** The same context that wrote the prompt approves its own broken contrast, clipping, or slop. | **Hard separation of duties:** Deterministic V1 gates run first; only passing renders reach a read-only V2 critic fenced inside 4 XML blocks. |
| **Zero audit trail:** Unbounded retries silently regress quality or ship unverified drafts. | **Deterministic state machine:** Enforces `one-shot` or `deep` render caps, weakest-dimension patching, `crea_ci` regression rollback, and halt-on-cap receipts. |

`visual-craft` is not another prompt pack or linter. It is a complete closed-loop visual engineering platform that connects creative direction, multi-modality execution, automated craft gates, human taste calibration, drift monitoring, and isolated verification under one zero-trust runtime.

## What's Inside — Full Platform Capabilities

<table>
  <tr>
    <td width="50%" valign="top"><strong>1. 5 Creative Modalities, One CLI</strong><br>Build, render, audit, and gate HTML/UI screens, native editable <code>.pptx</code> decks, raster images (<code>gemini</code> / <code>http-proxy</code> / <code>mock</code>), animated GIFs (Remotion / <code>ffmpeg</code> / <code>vhs</code>), and MP4/WebM video with 6-frame keyframe contact sheets — all from one unified <code>visual-craft</code> command.</td>
    <td width="50%" valign="top"><strong>2. Personal Design Inventory &amp; Taste Studio (<code>$0.00</code>, 0 tokens)</strong><br>Launch a pure-stdlib local studio with 32 curated cards across 5 modalities and 20 categories: upfront category picker, blind A/B quiz, <code>saasui.design</code>-style folder browser, <code>Cmd+V</code> paste inbox (PNG/JPEG/WebP/GIF), My History tab, and air-gapped HTML export/import.</td>
  </tr>
  <tr>
    <td width="50%" valign="top"><strong>3. Continuous Taste Learning &amp; Drift Guard</strong><br>Every vote, rating, and screenshot logs to append-only <code>taste-feedback.jsonl</code>, distills positive/negative calibration anchors into future blind V2 reviews, surfaces human-gated <code>promote-candidates</code>, and runs zero-token standby <code>monthly-check</code> that wakes up at <code>&gt;= 10</code> scored runs.</td>
    <td width="50%" valign="top"><strong>4. Anti-Slop Diversity &amp; Brand Locking</strong><br>Weighted sampling across <strong>38</strong> primary archetypes and <strong>7</strong> catalog modalities (<code>style-catalog.yaml</code>), <code>N=5</code> candidate branching, SHA-256 + 64-bit dHash reuse blocking, <code>DESIGN.md</code> OKLCH/WCAG AA enforcement, and <code>--brand-family</code> drift exemption for consistent product lines.</td>
  </tr>
  <tr>
    <td width="50%" valign="top"><strong>5. Bounded Retries, <code>--deep</code> Mode &amp; Auto-Rollback</strong><br>Deterministic Python state machine with <code>one-shot</code> (5 static / 3 media) or opt-in <code>deep</code> (10 static / 6 media) render caps, weakest-dimension-only patching, automatic <code>crea_ci</code> regression rollback (<code>v2_regression_rollback</code>), max 1 architectural reset, and <code>--reference</code> side-by-side <code>REFERENCE | CANDIDATE</code> PNG stitching.</td>
    <td width="50%" valign="top"><strong>6. Zero-Trust Runtime &amp; Multi-Harness Portability</strong><br>Isolated read-only V2 critic inside a strict 4-item <code>HND-04</code> XML fence, backed by symlink, OOXML, SSRF, loopback-CSRF, CSP, and structural header-sniffing guards. Drop the Agent Skill specs straight into Claude Code, Codex, Antigravity, Cursor, or CI.</td>
  </tr>
</table>

## Modality Coverage Matrix

Every active creative modality ships with dedicated generation guidance, automated V1 perception/compliance checks, and its own bundled Taste Studio deck — **32** cards across **20** categories out of the box:

| Modality | Generation / Workflow | Deterministic V1 Gates & Rendering | Bundled Taste Studio Deck |
|---|---|---|---|
| **HTML / UI** | Web screens, dashboards, landing pages, mobile/desktop apps (`saas-ui-patterns.md`) | `DESIGN.md` OKLCH/WCAG 2.1 contrast, rejected-pattern scan, optional Playwright Chromium capture (JS disabled during geometry audit) | **16 cards** · 4 categories (`dashboard`, `desktop`, `mobile`, `website`) |
| **Native `.pptx` Decks** | Bespoke editable slides via `python-pptx` (`pptx-native.md`, `examples/pptx/`) | OOXML archive validation, off-slide bounds, unmarked overlap, blank-slide detection, `soffice` + `pdftoppm` PNG rendering | **4 cards** · 4 categories (`data-story`, `executive-brief`, `keynote-statement`, `swiss-grid`) |
| **Raster Images** | `visual-craft image` via `gemini`, loopback `http-proxy`, or offline `mock` | Min `512px` short edge, non-blank variance check, `15 MB` cap, SHA-256 + 64-bit dHash reuse blocking | **4 cards** · 4 categories (`architectural-3d`, `editorial-photo`, `illustration`, `product-studio`) |
| **GIFs & Motion** | Isolated `remotion/` workspace, `vhs`, and two-pass `ffmpeg` (`remotion-motion.md`) | `ffprobe` dimension/FPS/duration (`<= 15s`, `>= 8 fps`) checks, `15 MB` cap, 6-frame `keyframes.png` contact sheet | **4 cards** · 4 categories (`card-transition`, `cli-demo`, `kinetic-diagram`, `micro-interaction`) |
| **Video** | MP4/WebM motion graphics via `remotion/` + `ffmpeg` / `ffprobe` | `ffprobe` stream/FPS/duration (`<= 60s`, `>= 8 fps`) checks, `50 MB` cap, 6-frame `keyframes.png` contact sheet | **4 cards** · 4 categories (`data-story-motion`, `editorial-reel`, `product-launch`, `system-zoom`) |

> The diversity catalog (`style-catalog.yaml`) spans **7** total modalities (**38** primary archetypes): the 5 active modalities above plus `html_viz` (4 archetypes) and `collateral` (4 archetypes), each with 5 weighted behavioral axes.

## Design Inventory & Taste Studio

Launch your personal design inventory and calibration studio locally for **`$0.00`**, **0 LLM tokens**, and **no Docker**:

```bash
visual-craft taste-quiz
```

Served by a pure Python stdlib loopback server on `127.0.0.1`, the studio bundles a **32-card deck** (`src/visual_craft/data/taste-deck/`, `deck.json` v2.0.0, `800x600` JPEGs) across **5 modalities** and **20 categories** — and grows live as you paste your own references.

<table>
  <tr>
    <td width="50%" valign="top">
      <img src="assets/taste-studio-quiz.png" alt="Blind A/B Taste Quiz showing side-by-side cards, Show style tags toggle, reason chips, and keyboard voting controls">
      <br><strong>A/B Taste Quiz:</strong> Upfront Artifact Type / Category / Rounds (<code>4</code>/<code>6</code>/<code>8</code>) picker (<code>--skip-picker</code> to jump straight in), blind side-by-side grading with <code>Show style tags</code>, 6 reason chips, and keyboard shortcuts (<code>←</code>, <code>→</code>, <code>↓</code>, <code>Space</code>).
    </td>
    <td width="50%" valign="top">
      <img src="assets/taste-studio-browse.png" alt="Browse Categories view with modality filter pills above a colored category folder grid showing design counts">
      <br><strong>Browse Categories (<code>--browse-mode</code>):</strong> 5-modality filter pills above 20 colored category folders (15 of 20 fit above the fold in the 1280&times;820 capture) with live bundled + saved Like counts. Rate cards (<code>Like</code>/<code>Dislike</code>), trigger <code>More like this</code>, or click <code>Generate Fresh Batch</code>.
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <img src="assets/taste-studio-paste.png" alt="Paste Reference dropzone accepting clipboard or drag-and-drop PNG, JPEG, WebP, or GIF images with verdict and category selectors">
      <br><strong>Paste Reference (<code>--paste-mode</code>):</strong> <code>Cmd+V</code> / <code>Ctrl+V</code> or drag-and-drop PNG, JPEG, WebP, or <strong>GIF</strong> (max 5 MB, header-validated, SVG/HTML refused). Writes <code>0o600</code> to <code>&lt;refs-dir&gt;/&lt;likes|dislikes&gt;/&lt;modality&gt;/&lt;category&gt;/</code>; saved Likes inject live into Browse &amp; Quiz pools.
    </td>
    <td width="50%" valign="top">
      <img src="assets/taste-studio-history.png" alt="My History tab displaying saved Like and Dislike screenshots alongside newest-first past selections and ratings">
      <br><strong>My History (<code>--history-mode</code>):</strong> Inspect Saved Screenshots (<code>likes/</code> + <code>dislikes/</code>, filterable by verdict and artifact type) alongside newest-first Past Selections &amp; Ratings. Dislikes stay preview-only and never enter Browse or Quiz pools.
    </td>
  </tr>
</table>

**Air-gapped offline mode:** Export a self-contained quiz with `--static-html quiz.html` for remote or disconnected sessions, then import saved selections via `--import-results taste-quiz-results.json` with an explicit `--seed` (verified fail-closed against `pairs_sha256`).

## Continuous Taste Learning Loop

Every quiz pick, folder rating, and pasted reference compounds into sharper visual review locally with zero API spend:

1. **Log & distill (`visual-craft feedback`):** `record`, `summary`, and `promote-candidates` maintain append-only `0o600` `LOCK_EX` entries in `taste-feedback.jsonl` (`VISUAL_CRAFT_FEEDBACK_PATH`, default `./.visual-craft/taste-feedback.jsonl`). Approved positive and negative anchors automatically populate `<untrusted_calibration_anchors>` on future blind V2 reviews.
2. **Human-gated bans:** Recurring dislike tags surface through `promote-candidates` (`--min-count`) for explicit human approval — `visual-craft` **never** auto-edits `rejected-patterns.yaml`.
3. **Standby drift check (`visual-craft monthly-check`):** Runs offline self-checks and repeat-dislike scans immediately while remaining in zero-token standby (`STANDBY_OK`) below `10` scored runs (`--min-ratings`). Once `>= 10` scored runs exist (or `--activate` is passed), it computes judge-vs-human drift and raises `ACTIVE_DRIFT_WARN` (exit `2`) when calibration diverges. Never calls paid LLM APIs.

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

Run the entire core pipeline locally in three commands — no API keys, Docker, or external binaries required.

```bash
# 1. Install the package and test suite
pip install -e ".[dev]"

# 2. Sample a non-repetitive direction and generate an offline mock image
visual-craft sample --modality image --seed 42
visual-craft image --provider mock --prompt "Architectural cardstock prism study" --output demo.png

# 3. Run the perception audit and full offline test suite
visual-craft audit --target demo.png --json
pytest
```

Expected output: `sample` prints JSON `"status": "PASS"` with five sampled axes; `image` writes a `1024x576` PNG receipt (`"status": "ok"`); `audit` returns `"status": "PASS"` with `"findings": []`; `pytest` reports **`21 passed`** (optional PPTX and media tests run automatically when LibreOffice, Poppler, or `ffmpeg` are installed).

> [!TIP]
> Want to explore the visual platform right away? Run `visual-craft taste-quiz` to open the 4-tab local Taste Studio with 32 curated cards, zero tokens, and zero setup.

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
  <img alt="Three-zone trust boundary architecture separating untrusted inputs and pasted references, deterministic V1 Python guards and CSRF boundary, and isolated V2 release and taste learning" src="assets/trust-architecture-light.svg" width="840">
</picture>

Four isolated roles enforce separation of duties from brief to release:

1. **`creative-director`** samples diverse axes, branches `N = 5` directions, writes Shape Briefs, and authors surgical weakest-dimension fixes.
2. **Modality executor** builds the artifact (HTML/UI, `.pptx`, raster image, GIF, or video); `visual-craft render --reference <path>` stitches a labeled side-by-side `REFERENCE | CANDIDATE` PNG (`comparison.png`) for apples-to-apples review.
3. **Deterministic V1 Python gates** run `render`, `compliance`, `audit`, and `check-ledger` before any LLM critic is called — blocking failures with `exit 1`.
4. **Isolated read-only V2 `visual-verifier`** inspects only rendered pixels inside a strict 4-item XML-fenced `HND-04` bundle (`<untrusted_brief>`, `<rendered_preview_paths>`, `<untrusted_v1_json>`, `<untrusted_calibration_anchors>`) with zero access to generator prompts, reasoning traces, or source diffs.

`advance_canvas_state` in `src/visual_craft/vc_common.py` enforces retry budgets and regression protection in Python:

| Mode | Static (`ui`, `deck`, `html_viz`, `collateral`) | Media (`image`, `gif`, `video`) | Retry & Reset Behavior |
|---|---|---|---|
| **`one-shot`** *(default)* | `max_renders = 5` | `max_renders = 3` | Weakest-dimension patching, max `1` reset on 2 consecutive `originality <= 2` verdicts, halt-on-cap (`halted_unresolved`) |
| **`deep`** *(opt-in)* | `max_renders = 10` | `max_renders = 6` | Same hard guards plus automatic `crea_ci` regression rollback (`v2_regression_rollback`) before trying an alternative fix |

| Exit Code | Meaning | Harness Action |
|---|---|---|
| `0` | `PASS` | Advance to isolated V2 critique (or record approved run) |
| `1` | `FAIL` | Block V2 dispatch; loop sanitized findings back to `creative-director` |
| `2` | `WARN_ESCALATE_V2` | Escalate warnings (`compliance`, `check-ledger`) or calibration drift (`monthly-check`) |

## Agent Skill Integration

Drop the CLI, YAML catalogs, and portable Markdown specs directly into Claude Code, Codex, Antigravity, Cursor, or CI:

- **Harness workflow:** [skill/visual-craft/SKILL.md](skill/visual-craft/SKILL.md) — mode/modality routing, Canvas State schema, bounded pushback rules, and companion guides for verbalized sampling, QD ledgers, CREA rubrics, `.pptx`, images, and motion.
- **Taste Studio guide:** [skill/visual-craft/references/taste-tournament.md](skill/visual-craft/references/taste-tournament.md) — 4-tab studio workflow, air-gapped export/import verification, and loopback security contract.
- **SaaS UI pattern fusion:** [skill/visual-craft/references/saas-ui-patterns.md](skill/visual-craft/references/saas-ui-patterns.md) — balances shipped product UX/IA with expressive visual craft without scraping external galleries.
- **YAML catalogs:** [src/visual_craft/data/style-catalog.yaml](src/visual_craft/data/style-catalog.yaml) (**38** primary archetypes across **7** catalog modalities: `layout_archetype` for `ui`/`deck`/`html_viz`/`collateral`, `composition_style` for `image`, `motion_archetype` for `gif`/`video`) and [src/visual_craft/data/rejected-patterns.yaml](src/visual_craft/data/rejected-patterns.yaml) (**6** patterns: **2** deterministic, **4** prose anchors).
- **Direction & critic roles:** [skill/agents/creative-director.md](skill/agents/creative-director.md) (`N = 5` directions, Shape Briefs, targeted delta patches) and [skill/agents/visual-verifier.md](skill/agents/visual-verifier.md) (read-only 4-item `HND-04` critic returning `APPROVE` or `PUSHBACK` JSON).
- **Motion workspace:** [remotion/](remotion/) — optional isolated Remotion project; generate a lockfile before running `visual-craft remotion install`.

<details>
<summary>CLI Subcommands & Flags</summary>

| Command | Required Flags | Optional Flags | Purpose |
|---|---|---|---|
| `visual-craft sample` | `--modality` | `--catalog`, `--ledger`, `--brand-family`, `--seed` | Sample weighted axes across 7 catalog modalities |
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

Image providers: **`gemini`** (direct API, redirects blocked), **`http-proxy`** (loopback-only; preferred for untrusted multi-agent environments), and **`mock`** (offline Pillow renderer, zero credentials).

</details>

<details>
<summary>Security Safeguards Summary</summary>

- **Loopback & CSRF Protection:** Taste Studio binds strictly to `127.0.0.1` on an ephemeral port, enforces exact `Host`, `Origin`, and `Sec-Fetch-Site` checks, and validates per-session CSPRNG `X-VC-Token` headers.
- **CSP, `nosniff` & Structural Header Validation:** Serves studio images with `default-src 'none'` and `nosniff`, validates PNG, JPEG, WebP, and **GIF** headers structurally (refusing SVG and HTML uploads), and isolates saved Dislikes so they stay preview-only in My History and never enter Browse or Quiz pools.
- **Symlink Containment & Safe Writes:** Checks every path component against symlinks inside cwd, system temp dirs, and `VISUAL_CRAFT_ALLOWED_ROOTS`, saving uploads and JSONL entries with `O_NOFOLLOW` and `0o600` permissions.
- **OOXML, SSRF & Subprocess Hygiene:** Validates `.pptx` ZIP archives against bombs, macros, ActiveX/OLE, DTDs, and external links; blocks non-public IPs and HTTP 3xx redirects; invokes external binaries with `shell=False`, allowlisted environments, `stdin=DEVNULL`, and never logs `GEMINI_API_KEY`.
- **StruQ `HND-04` Input Framing:** Sanitizes control characters and prompt-injection delimiters inside strict 4-item `HND-04` bundles and `<untrusted_calibration_anchors>`.

See [Security](SECURITY.md) for the full policy and private vulnerability reporting instructions.

</details>

## FAQ

**Do I need an API key to evaluate `visual-craft` or the Taste Studio?**
No. `taste-quiz`, `sample`, `image --provider mock`, `audit`, `compliance`, `check-ledger`, `record`, `feedback`, `monthly-check`, and `pytest` all run offline with zero credentials.

**Why does the V2 verifier fail closed on extra inputs (`HND-04`)?**
Generator prompts, reasoning traces, and source diffs bias reviewers toward approving flawed renders. `build_hnd04_bundle` accepts strictly four fenced blocks and raises `ValueError` on extra keys.

**How do I keep a consistent brand identity across deliverables?**
Pass `--brand-family <name>` to `sample`, `record`, and `check-ledger` to exempt matching runs from axis-similarity drift warnings, and supply `--design-md DESIGN.md` to `compliance` with `allow:`, `colors:`, `fonts:`, and `contrast_pairs:`.

**Does `monthly-check` spend LLM tokens automatically?**
No. It runs offline tests and repeat-dislike scans at zero token cost, stays in `STANDBY_OK` until `>= 10` scored runs exist (or `--activate` is passed), and reports judge-vs-human drift locally without calling paid APIs.

## Contributing

1. Fork the repository and create a topic branch.
2. Run `pytest` and verify offline checks pass (`--provider mock` requires no API keys).
3. Open a pull request describing your change and any optional binaries tested.

## License

Released under the [MIT License](LICENSE). See [SECURITY.md](SECURITY.md) for security policy and [CHANGELOG.md](CHANGELOG.md) for release notes.

<!-- readme-craft:style=agent-workbench palette=cobalt-emerald layout=bento-2x2 diagram=three-zone-svg -->
