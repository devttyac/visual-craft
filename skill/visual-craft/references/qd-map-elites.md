# Quality-Diversity Exploration (`qd-map-elites` & Style Ledger)

Optimizing a single aesthetic score narrows future outputs toward one style. `visual-craft` maintains a multi-dimensional behavioral archive persisted by default at `.visual-craft/creative-style-ledger.jsonl` (overridable via `VISUAL_CRAFT_LEDGER_PATH` or `--ledger`) so consecutive deliverables explore distinct stylistic niches.

## Five Behavioral Axes

1. `layout_archetype` — structural skeleton (e.g., editorial-column, asymmetric-split, swiss-grid, bento-telemetry, timeline-stream, canvas-diagram).
2. `polarity` — light/dark surface temperature (warm-paper-light, cool-editorial-light, high-contrast-ink-dark, tinted-neutral-light, monochrome-accent).
3. `typography_pairing` — characterful display/body/mono pairing (avoiding ungrounded `Inter` + `JetBrains Mono` defaults).
4. `chromatic_temperature` — hue/chroma strategy in OKLCH space (warm-ochre-ink, deep-teal-stone, crisp-cobalt-paper, vermilion-slate, sage-charcoal).
5. `visual_density` — whitespace and element packing (editorial-airy, balanced-analytical, dense-telemetry, typographic-minimal).

## Operational Rules

- **Production Randomness & Reproducibility:** `visual-craft sample` draws from `secrets.SystemRandom()` weighted inversely by appearances in the last `5` ledger entries, and records the exact drawn `seed` in the ledger for auditability. `--seed` is reserved for unit tests and diagnostics.
- **Distance & Escalation Threshold:** `visual-craft check-ledger` flags `exit 2` (`WARN_ESCALATE_V2`) when `>= 75%` of behavioral axes overlap with any of the last `5` ledger entries. `visual-verifier` (V2) adjudicates whether the brief genuinely justifies that similarity or demands a `PUSHBACK`.
- **Locked Brand-Family Exemption:** Passing `--brand-family <name>` matching a locked `DESIGN.md` exempts palette/typography similarity warnings while still tracking layout diversity.
- **Clarity Overrides Novelty:** Never sacrifice readability, domain comprehension, or user brief requirements purely to chase an exotic niche.
- **Atomic Ledger Persistence:** The ledger file initializes with mode `0o600` and appends under `fcntl.flock(LOCK_EX)`. Corrupt JSONL lines fail closed (`exit 1`).
