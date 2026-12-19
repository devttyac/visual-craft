# Image Generation Reference

This reference defines the closed-loop Text-to-Image execution contract for `visual-craft` (`modality: "image"`, `max_renders = 3`).

---

## 1. Pluggable Image Providers (`visual-craft image`)

| Provider | Configuration | Behavior |
|---|---|---|
| `gemini` *(default)* | `GEMINI_API_KEY` env var (optional `VISUAL_CRAFT_GEMINI_MODEL` override) | Calls Google Gemini Interactions API directly over public HTTPS (`x-goog-api-key` header, `ProxyHandler({})`, zero HTTP redirects). Never logs keys or raw error bodies. |
| `http-proxy` | `--proxy-url` or `VISUAL_CRAFT_IMAGE_PROXY_URL` | Sends JSON request strictly to a loopback `http://` URL (`127.0.0.1`, `::1`, or `localhost`). Designed for deployments that isolate provider API keys inside a local key proxy. |
| `mock` | None (offline) | Deterministically generates valid PNG/JPEG/WEBP raster images matching requested aspect ratio and size for CI and pipeline testing. |

### Shared Validation Contract

- `prompt`: non-empty string, `1..4000` chars, zero NUL/control/`Cf`/surrogate chars.
- `aspect_ratio`: `{"1:1", "3:4", "4:3", "9:16", "16:9"}` (default `"16:9"`).
- `image_size`: `{"1K", "2K"}` (default `"1K"`).
- `mime_type`: `{"image/png", "image/jpeg", "image/webp"}` (default `"image/png"`).
- Response & file limits: JSON response `<= 20 MiB`, decoded image `1..14 MiB`, strict magic-byte check matching `mime_type`, symlink-safe root-contained target path, TOCTOU parent re-check, atomic write (`0644`).
- Example:
  `visual-craft image --provider mock --prompt "Architectural paper prism study" --output out.png --aspect-ratio 16:9`

---

## 2. Shape Brief to Image Prompt Mapping

Translate `creative-director`'s `HND-01` Shape Brief literally (avoiding buzzword adjectives such as "stunning", "photorealistic 8k", or "hyper-detailed AI art"):

1. **Subject & Narrative Frame:** Exact focal subject, camera angle, lens perspective, and foreground/background separation.
2. **Material & Medium Finish:** Physical texture and craft finish (e.g., matte architectural cardstock, medium-format grain, silkscreen ink, anodized metal).
3. **Lighting & Polarity:** Directional light quality and shadow falloff.
4. **Chromatic Anchors:** Express color temperature in descriptive pigment/material terms (not raw CSS strings rendered as garbled text).
5. **Negative Constraints:** Explicitly exclude generic neon cyber-gradients, glossy plastic blobs, garbled pseudo-text, and cluttered symmetry.

---

## 3. Deterministic V1 Image Checks

Run V1 before dispatching isolated V2 (`visual-verifier`):

1. `visual-craft audit --target <image_path> --json`
   - Rejects symlinks and enforces allowed-root containment.
   - Allowed extensions: `.png`, `.jpg`, `.jpeg`, `.webp`.
   - Byte size: `0 < file_bytes <= 15 MiB`.
   - Minimum resolution: `min(width, height) >= 512`.
   - Non-blank guard: grayscale `stddev >= 2.0`.
2. `visual-craft check-ledger --artifact <image_path> --preview <image_path> --modality image --axes-json '<json>'`
   - Enforces SHA-256 exact duplicate check and 8x8 dHash near-duplicate check.

---

## 4. Isolated V2 Critique & Bounded Pushback (`max_renders = 3`)

- Pass strictly the 4-item StruQ bundle built via `visual_craft.vc_common.build_hnd04_bundle(...)`.
- `visual-verifier` inspects the rendered image for composition balance, material craft, prompt fidelity, absence of garbled text/artifacts, and CREA 6-principle scoring (`CI >= 20`, no dimension `<= 2`).
- Maximum render cap is `max_renders = 3`. On cap hit without `APPROVE`, transition to `status: "halted_unresolved"`.
