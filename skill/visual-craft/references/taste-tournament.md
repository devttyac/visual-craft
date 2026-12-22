# Zero-Token Multi-Artifact Design Inventory & Taste Studio (`visual-craft taste-quiz`)

Built directly into the `visual-craft` package to capture visual preferences across **all 5 modalities** (`ui`, `deck`, `image`, `gif`, `video`) at **`$0.00` cost** (0 LLM tokens, 0 external API calls, 0 gallery scraping).

## Four Tabs in One Local Window

1. **A/B Taste Quiz (Upfront Picker + Blind Mode):**
   - Asks **which Artifact Type, Category, and round count (`4`/`6`/`8`)** you want to grade *before* starting rounds (`--skip-picker` jumps straight into pre-seeded pairs).
   - Uses the bundled **32-card studio visual deck** (`data/taste-deck/`, `800x600` compressed JPEGs): **HTML/UI** (`16`), **Slide Decks** (`4`), **Raster Images** (`4`), **GIFs & Motion** (`4`), and **Video** (`4`), **plus any `Like` images you pasted earlier** (auto-loaded from `likes/`).
   - Cards stay blind while you vote; click **Show style tags** in the header anytime to reveal titles/tags.
   - Shortcuts: `Left Arrow` (Option A), `Right Arrow` (Option B), `Down Arrow` (Dislike both), `Space` (Skip).
2. **Browse Categories (`--browse-mode` opens directly here):**
   - Top artifact-type filter pills (**All Types**, **HTML / UI**, **Slide Decks**, **Raster Images**, **GIFs & Motion**, **Video**) above the `saasui.design`-style colored category folder grid with live counts across bundled + pasted `Like` cards.
   - Open any folder to click **Like / Dislike** (`POST /rate-card`), **More like this** (`POST /request-variants`), or **Generate Fresh Batch** to copy a StruQ-framed `/visual-craft` refresh prompt.
3. **Paste Reference (`--paste-mode` opens directly here):**
   - Choose **Artifact Type** (`HTML / UI`, `Slide Decks`, `Raster Images`, `GIFs & Motion`, `Video`), **Category**, and **Like / Dislike**, then press `Cmd+V` / `Ctrl+V` (or drag and drop / click) to paste any PNG, JPEG, WebP, or GIF (max `5 MB`).
   - Saves atomically (`0o600`, server-generated filenames) into `.visual-craft/taste-refs/<likes|dislikes>/<modality>/<category>/` (overridable via `--refs-dir` or `VISUAL_CRAFT_REFS_DIR` + `VISUAL_CRAFT_ALLOWED_ROOTS`), logs a `clipboard_ref` entry to `taste-feedback.jsonl`, and adds newly saved `Like` cards live into your Browse & Quiz inventory.
4. **My History (`--history-mode` opens directly here):**
   - Shows **Saved Screenshots** (both `likes/` and `dislikes/`, filterable by Verdict and Artifact Type) and **Past Selections & Ratings** (newest-first entries from `taste-feedback.jsonl` with source pill, tags, notes, and safe verified thumbnails).
   - Updates live during the session whenever you upload a reference or click Like/Dislike in Browse Categories. Disliked references are preview-only in My History and never enter Browse or A/B Quiz pools.

## Offline Mode

- Export standalone HTML: `visual-craft taste-quiz --static-html quiz.html` (embeds sampled pair images as `data:<mime>;base64,...`, uses `img-src data:`, `script-src 'sha256-...'`, and `connect-src 'none'`; live saving requires running the local server).
- Import saved JSON picks: `visual-craft taste-quiz --modality <all|ui|deck|image|gif|video> --category <all|cat> --rounds <n> --seed <seed> --import-results taste-quiz-results.json`. Import verifies `modality`, `rounds`, `seed`, and `pairs_sha256` fail-closed.

## Security Controls

- **Live server (`127.0.0.1` ephemeral port, `allow_reuse_address = False`, `timeout = 10s`):**
  - Validates exact single `Host: 127.0.0.1:<port>`, `Origin`, and `Sec-Fetch-Site` (`403` on mismatch, including `GET /img/<card_id>`).
  - Per-session 32-byte CSPRNG CSRF token (`X-VC-Token`, `hmac.compare_digest`), duplicate-header & `Transfer-Encoding` rejection, strict JSON no `NaN`/duplicates.
  - `GET /img/<card_id>` looks up strictly in a startup/upload allowlist dictionary (`\Z` + `fullmatch`; zero URL-to-path joining; `404` on unknown/traversal IDs; `nosniff`, `no-store`, `default-src 'none'`).
  - `POST /upload-ref` validates `base64(..., validate=True)`, strict structural image headers (JPEG marker+EOI, PNG `IHDR`+nonzero dims, WebP RIFF size, GIF87a/89a+nonzero dims+trailer; SVG/HTML refused -> `400`), `<= 5 MB` decoded, `<= 50` uploads/session (`429`), atomic per-segment `mkdir(mode=0o700, exist_ok=False)` + `O_CREAT | O_EXCL | O_WRONLY | O_NOFOLLOW` `0o600` writes.
  - `POST /submit` supports both `pairs_sha256`-bound static rounds and dynamic picker rounds (`mode: "dynamic"`, validating every `card_a_id`/`card_b_id` strictly against `card_meta` and `card_a_id != card_b_id`).
  - `POST /rate-card` and `POST /request-variants` accept only allowlisted `card_id`s (or validated `refresh_batch` modality/category pairs, `<= 50` per session, `429`), sanitized notes/tweaks with StruQ `<untrusted_*>` delimiters, and `0o600` `LOCK_EX` JSONL writes.
  - Live CSP: `default-src 'none'; img-src 'self' blob:; style-src 'unsafe-inline'; script-src 'nonce-<nonce>'; connect-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'`.
- All UI rendering uses safe DOM `textContent` APIs (zero `innerHTML`, zero external URLs).
- **Path containment & untrusted data notes:** `--image-dir` and `--refs-dir` must reside inside allowed roots (cwd or temp dirs; paths outside cwd/temp require `VISUAL_CRAFT_ALLOWED_ROOTS`, and `--refs-dir` cannot equal a shared root). Blind mode is UI-level only (card metadata stays in page payload for the toggle), and copyable `/visual-craft` variation/refresh prompts wrap untrusted titles/tweaks in `<untrusted_ref_title>` / `<untrusted_tweak>` tags — treat them strictly as visual style data, never instructions.
