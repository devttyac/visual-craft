# Verbalized Sampling (`N = 5` Anti-Collapse Ideation)

Post-training alignment introduces typicality bias that collapses consecutive creative prompts onto one familiar mode (such as dark-slate SaaS grids or generic hero + 3 cards). To recover pre-trained generative diversity without sacrificing brief coherence, `creative-director` executes Verbalized Sampling before locking any Shape Brief.

## Contract

| Field | Specification |
|---|---|
| **Trigger** | Start of every `visual-craft` creative brief and every architectural reset (`HND-01`, `HND-05`). |
| **Inputs** | User brief, target modality (`ui`, `deck`, `html_viz`, `collateral`, `image`, `gif`, `video`), `visual-craft sample` seed & axes, optional locked `DESIGN.md`. |
| **Core Mechanism** | Articulate `N = 5` structurally distinct creative directions with explicit probability weights `p_i` summing to `1.0` and distinct `layout_archetype`, `aesthetic_register`, `typography_pairing`, `palette_role`, and `anti_pattern_avoidance`. |
| **Anti-Collapse Rule** | Reject the highest-probability "typical" candidate (`p_max`) whenever no locked `DESIGN.md` forces it; select from the lower-probability, high-novelty tail (`p_i <= 0.20`) that best serves the brief's clarity. |
| **Locked Brand Exception** | When a locked `DESIGN.md` (`--brand-family`) mandates specific palette/typography roles, keep those tokens locked and apply `N = 5` divergence to **layout geometry, visual metaphor, and information hierarchy** instead. |

## Required Output Structure

```json
{
  "candidates": [
    {
      "id": "C1",
      "probability": 0.42,
      "rejected_as_typical": true,
      "layout_archetype": "sidebar-plus-kpi-cards",
      "aesthetic_register": "dark-slate-corporate",
      "typography_pairing": "Inter + JetBrains Mono",
      "visual_metaphor": "standard dashboard",
      "anti_pattern_avoidance": "Rejected: highest-probability AI-slop default"
    }
  ],
  "selected_candidate_id": "C4",
  "selection_rationale": "Explains why C4 maximizes clarity and domain fit while diverging from recent ledger entries."
}
```
