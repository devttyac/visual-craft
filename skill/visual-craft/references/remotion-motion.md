# Remotion, VHS & Motion Graphics Reference

This reference defines the optional closed-loop execution workflow for `visual-craft` motion modalities (`modality: "gif"` and `modality: "video"`, `max_renders = 3`).

---

## 1. Optional Isolated Workspace & Supply-Chain Controls

- **Location:** `./remotion/` (overridable via `VISUAL_CRAFT_REMOTION_DIR` or `--remotion-dir`).
- **Pinned Starter Packages (`remotion/package.json`):** `@remotion/cli@4.0.234`, `@remotion/renderer@4.0.234`, `remotion@4.0.234`, `react@18.3.1`, `react-dom@18.3.1`, `typescript@5.7.2`.
- **Safe Install & Render Wrapper (`visual-craft remotion`):**
  1. Generate a lockfile (`npm --prefix remotion install --package-lock-only --ignore-scripts`), then install via `visual-craft remotion install`, which validates `package-lock.json`, runs `npm ci --ignore-scripts`, and restores execute bits on platform compositor binaries (`remotion`, `ffmpeg`, `ffprobe`).
  2. Render via `visual-craft remotion render --composition <CompositionId> --out <out.mp4>`, which validates composition IDs and output paths, uses an available signed Playwright/Chrome executable (`VISUAL_CRAFT_REMOTION_BROWSER` override supported), and restricts Chromium egress to localhost (`--proxy-server=http://127.0.0.1:9 --proxy-bypass-list=127.0.0.1,localhost`).

---

## 2. Authoring Engines

1. **Remotion TSX (`remotion/src/`):**
   - Best for title sequences, data motion stories, kinetic typography, and architecture reveals.
   - Register `<Composition>` entries in `remotion/src/Root.tsx` using palette tokens from the locked Shape Brief.
   - Enforce `fps >= 24`, intentional easing (`interpolate` / `spring`), typographic hierarchy, and safe margins (`>= 6%`).
2. **VHS Terminal Capture (`vhs`):**
   - Best for crisp CLI demos and developer workflow loops.
   - Use deterministic `.tape` scripts with explicit font size, padding, palette matching the Shape Brief polarity, and steady typing cadence.
3. **High-Quality Two-Pass GIF Conversion (`ffmpeg`):**
   `ffmpeg -y -v error -i <in.mp4> -vf "fps=15,scale=960:-1:flags=lanczos,split[s0][s1];[s0]palettegen=max_colors=128[p];[s1][p]paletteuse=dither=bayer" <out.gif>`

---

## 3. Probe, 6-Frame Contact Sheet & V1 Motion Gates

Every rendered `.mp4`, `.webm`, or `.gif` runs through deterministic V1 before V2:

1. **Metadata Probe & 6-Frame Contact Sheet:**
   `visual-craft render --target <media_path> --out-dir <preview_dir> --json`
   Uses `ffprobe` and `ffmpeg` (discovered on `PATH`) to extract 6 evenly spaced frames, compute grayscale `stddev`, and compose a `3x2` labeled `keyframes.png` contact sheet (`<= 1920x720`).
2. **Deterministic V1 Thresholds:**
   `visual-craft audit --target <media_path> --preview-dir <preview_dir> --json`
   - Duration: `.gif <= 15.0s`, `.mp4`/`.webm <= 60.0s`.
   - Frame rate: `fps >= 8.0`.
   - File size: `.gif <= 15 MiB`, `.mp4`/`.webm <= 50 MiB`.
   - Blank keyframe guard: fewer than `3` blank frames out of `6` (`stddev < 2.0`).
3. **Ledger Deduplication:**
   `visual-craft check-ledger --artifact <media_path> --preview <keyframes.png> --modality <gif|video> --axes-json '<json>'`

---

## 4. Isolated V2 Critique (`max_renders = 3`)

- Pass `keyframes.png`, sanitized user brief, sanitized V1 JSON, and calibration anchors inside a 4-item StruQ bundle to `visual-verifier`.
- `visual-verifier` checks visual progression from tile `1` to `6`, contrast/legibility, zero text clipping, absence of frozen/empty holds, and CREA `CI >= 20`.
