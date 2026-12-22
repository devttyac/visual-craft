# Zero-Token A/B Taste Tournament (`visual-craft taste-quiz`)

Built directly into the `visual-craft` package to capture visual preferences in ~2 minutes at **`$0.00` cost** (0 LLM tokens, 0 external API calls, 0 gallery scraping).

## How It Works

1. Reads `style-catalog.yaml` (`ui` or `deck` axes: polarity, chromatic temperature, typography pairing, layout archetype, visual density) using pure Python stdlib.
2. Generates `rounds` side-by-side preview pairs (default `8`, range `1..16`, explicit deterministic `seed`), guaranteeing at least `2` differing axes per pair.
3. Opens a local-only swipe interface (`127.0.0.1` ephemeral port):
   - `Left Arrow`: Pick Option A
   - `Right Arrow`: Pick Option B
   - `Down Arrow`: Dislike both
   - `Space`: Skip
   - Optional 1-click reason chips (allowlisted): positive (`crisp-hierarchy`, `warm-contrast`, `airy-spacing` — attached **only** to winning `like` entries) and negative (`low-contrast`, `cramped-layout`, `too-busy` — attached **only** to losing/disliked entries, deduplicated on `neither` rounds), plus an optional 1-line note (attached once per round and treated strictly as untrusted data inside `<untrusted_calibration_anchors>`).
4. Atomically validates and appends all picks in one locked batch into `taste-feedback.jsonl` (default `.visual-craft/taste-feedback.jsonl`, overridable via `VISUAL_CRAFT_FEEDBACK_PATH`; paths outside cwd/temp also require `VISUAL_CRAFT_ALLOWED_ROOTS`) via `append_feedback_batch` (`O_CREAT | O_RDWR | O_NOFOLLOW`, `flock(LOCK_EX)`, `0o600`, `fsync`).

## Offline Mode

- Export a standalone HTML file with zero server: `visual-craft taste-quiz --static-html quiz.html` (writes atomically via `mkstemp` + `os.fchmod(0o644)` + `os.replace`, embeds `<meta http-equiv="Content-Security-Policy">` with `script-src 'sha256-...'`, and prints the generated `seed` and `pairs_sha256`).
- Import saved JSON picks into the feedback log: `visual-craft taste-quiz --modality <ui|deck> --rounds <n> --seed <seed> --import-results taste-quiz-results.json`. Import verifies `modality`, `rounds`, `seed`, and `pairs_sha256` fail-closed.

## Security Controls

- **Live server (`127.0.0.1` ephemeral port, `allow_reuse_address = False`, `timeout = 10s`):**
  - Validates exact single `Host: 127.0.0.1:<port>` on `GET` and `POST`, plus `Origin` and `Sec-Fetch-Site` on `POST` (`403` on mismatch — DNS rebinding protection).
  - Per-session 32-byte CSPRNG CSRF token (`X-VC-Token`, `hmac.compare_digest`), single-submission lock (`409` on replay), rejects duplicate headers and `Transfer-Encoding`, enforces ASCII `Content-Length` (`<= 65536` bytes, `413` if oversized), reads body outside `submit_lock`, strict JSON rejecting `NaN`/`Infinity`/duplicate keys/`RecursionError` (`400`), and `done_event.set()` in `finally` on disconnect.
  - Sends HTTP headers: `Content-Security-Policy` (`default-src 'none'; style-src 'unsafe-inline'; script-src 'nonce-<nonce>'; connect-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'`), `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, and `Cache-Control: no-store`.
- **Static HTML exports (`--static-html`):** Include `<meta http-equiv="Content-Security-Policy">` using `script-src 'sha256-...'` and `connect-src 'none'` plus `<meta name="referrer" content="no-referrer">` (`frame-ancestors` requires HTTP headers and therefore applies only to the live server).
- All preview cards use hardcoded local CSS tokens with zero external URLs or fonts, and all dynamic UI rendering uses safe DOM `textContent` APIs (zero `innerHTML`).
- All file paths are verified via `validate_no_symlink_path`, `O_NOFOLLOW`, `stat.S_ISREG`, and bounded reads.
