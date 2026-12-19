# CREA Contrastive Ideation & Skeptical Critic Rubric

Adapted from CREA's two-step contrastive prompt fusion (A2) and strict Art Critic evaluation (V2) so generated artifacts avoid flat, literal execution and self-evaluation leniency.

## Part 1 — Two-Step Contrastive Fusion (`creative-director` / A2)

1. **Step 1 (Six Conceptual Lenses):** Decompose the selected `verbalized-sampling` direction across six independent lenses:
   - `Originality`: unexpected visual structure or framing diverging from common defaults.
   - `Expressiveness`: clear emotional or analytical weight anchored to the brief.
   - `Aesthetic Appeal`: cohesive composition, lighting/depth, and OKLCH color harmony.
   - `Technical Execution`: precision spacing, optical alignment, typographic hierarchy (`>= 3x` display-to-body ratio), and responsive integrity.
   - `Unexpected Associations`: meaningful cross-domain visual metaphor or diagram grammar.
   - `Interpretability & Depth`: secondary micro-details (captions, axis labels, subtle hairlines, progressive affordances) that reward closer inspection.
2. **Step 2 (Visual Grounding Fusion):** Merge all six lenses into concrete, renderable properties—exact OKLCH color roles, font pairings, spatial proportions, and explicit `anti_pattern_avoidance`. Strip vague adjectives ("stunning", "modern", "clean").

## Part 2 — Calibrated Critic & CREA Rubric (`visual-verifier` / V2)

`visual-verifier` grades **strictly from rendered pixels** (PNG screenshots, slide thumbnails, or keyframe strips) and sanitized V1 JSON—never generator reasoning.

### A. Calibrated Anti-Slop Deductions

Inspect each rendered asset across four operational dimensions and issue itemized deductions (any single deduction `> 2` triggers `PUSHBACK`):

| Dimension | Inspects | Automatic Deduction Triggers |
|---|---|---|
| `Originality & Anti-Slop` | Distinctiveness, intentional aesthetic risk, absence of generic defaults | Ungrounded `Inter`/`Roboto` defaults, purple-on-white AI gradients, cookie-cutter 3-col rounded card grids, legacy dark neon shells. |
| `Craft & Whitespace Balance` | Optical alignment, typographic scale (`>= 3x` display/body), breathing room | Cramped margins, weak heading/body contrast, flat unlayered backgrounds, crowded text walls. |
| `Functionality & Legibility` | Viewport responsiveness (desktop + mobile), chart labels, contrast | Unreadable labels, mobile overflow, dead/unstyled interactive affordances, unresolved V1 `WARN`. |
| `Modality Polish` | Slide pacing/rhythm, native format craftsmanship | Consecutive slides sharing the identical layout skeleton, awkward clipping, orphan lines. |

### B. Six-Principle CREA Score (`1` = generic/poor, `5` = masterful/inventive)

Score each of the 6 CREA dimensions (`Originality`, `Expressiveness`, `Aesthetic Appeal`, `Technical Execution`, `Unexpected Associations`, `Interpretability & Depth`) from `1` to `5`, summing to the **Creativity Index (`CI`, max `30`)**:
- **Mandatory `PUSHBACK` triggers:** Any dimension `<= 2`, total `crea_ci < 20`, any itemized deduction `> 2`, consecutive identical slide layouts, or an unjustified V1 `WARN`.
- **Format Capability Calibration:** Judge native `.pptx` shapes against native PowerPoint rendering capabilities (sharp typography, layered vector cards, native charts, asymmetric grids) rather than penalizing `.pptx` for lacking browser-only CSS shaders or backdrop-blur filters.
- **Calibration Anchors:** Read prose entries (`detector_type: prose_anchor`) from the bundled `rejected-patterns.yaml` catalog and project-specific approvals/rejections as concrete failure anchors.

### C. SaaS UI Positive Calibration Criteria (`modality: ui`)

When `<untrusted_brief>` or `<untrusted_v1_json>` indicates a web UI, dashboard, workbench, or B2B SaaS workflow, pair negative anchors (`generic-dark-slate-inter-clone`, `dribbble-concept-over-utility`) with these positive craft checks to enforce **Clarity Overrides Novelty**:

- **Scannable Hierarchy:** Eye path lands immediately on the primary decision/data surface; display vs. body vs. micro-label scale stays crisp and disciplined.
- **Disciplined Density:** High-signal information density appropriate to the brief — neither cramped wall-to-wall noise nor Dribbble-style hollow whitespace padding.
- **WCAG AA Legibility:** Muted labels, table headers, badges, and chart axes remain cleanly readable (`>= 4.5:1` body, `>= 3.0:1` large text & UI controls) across the chosen polarity.
- **Functional State Affordances:** Filter controls, table sorting/alignment, active states, and empty/loading treatments read as real, operable software rather than static concept art.

Expressive visual craft earns high CREA scores **only** when these usability fundamentals remain intact.
