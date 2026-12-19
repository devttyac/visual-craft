# Native Editable PowerPoint (`.pptx`) Authoring & Verification

When producing PowerPoint slides or a `.pptx` deliverable, **never rasterize whole slides into flat images inside `.pptx`**. Author natively editable slides directly via `python-pptx`, then render every slide to PNG for V1 and V2 inspection.

## Authoring Rules

1. **16:9 Widescreen Canvas:** `prs.slide_width = Inches(13.333)`, `prs.slide_height = Inches(7.5)`.
2. **No Templated Bullet Clones:** Avoid uniform title + bullet-list slides across the deck. Alternate layout archetypes (Hero Statement, Asymmetric Split, Bento Telemetry, Process Pipeline, Comparison Matrix, Big Metric Callout, Timeline Strip) and do not repeat the exact same skeleton on consecutive slides unless deliberately structured as a multi-part comparison.
3. **Explicit Geometry & Safe Margins:**
   - Keep `>= 0.6"` left/right margins (`left >= 0.6"`, `left + width <= 12.733"`) and `>= 0.45"` top/bottom margins (`top >= 0.45"`, `top + height <= 7.05"`).
   - Never overlap text boxes over other text boxes; if a decorative badge or layer intentionally overlaps a background shape, tag the overlapping shape's `shape.name` with `[overlap:intended]`.
   - Keep bullet copy scannable (max 4–5 items per zone, generous line spacing, minimum `14pt` body text and `11pt` captions/footnotes).
4. **Native Speaker Notes & Editable Shapes:** Put presenter notes in `slide.notes_slide.notes_text_frame.text`, and use native `python-pptx` text boxes, shapes, and tables/charts so every word and color remains editable.
5. **Palette & Typography Binding:** Apply the locked Shape Brief / `DESIGN.md` palette roles (converted cleanly from OKLCH to RGB) and font hierarchy (`>= 2.5x–3x` display headline vs body size).

## Mandatory Render & Perception Pipeline

1. **Render PNGs:**
   `visual-craft render --target <deck.pptx> --out-dir <preview_dir> --json`
   Uses `soffice --headless --convert-to pdf` + `pdftoppm -png -r 150`.
2. **Deterministic V1 Checks:**
   - `visual-craft audit --target <deck.pptx> --preview-dir <preview_dir> --json`
   - `visual-craft compliance --target <deck.pptx> [--design-md <DESIGN.md>] --json`
   Checks slide boundary violations, pairwise bounding-box overlaps (exempting `[overlap:intended]`), text-capacity overflow, blank-slide pixel variance, font/color tokens, and `rejected-patterns.yaml`.
3. **Isolated V2 Critique (`visual-verifier`):**
   Inspects every rendered `slide-*.png` sequentially, checking pacing, layout variety, whitespace balance, and CREA rubric calibrated to native `.pptx` capabilities.
