---
allow: []
fonts:
  - Newsreader
  - Plus Jakarta Sans
  - Georgia
  - Helvetica Neue
colors:
  - "#faf8f5"
  - "#18181b"
  - "#27272a"
  - "#0f4c5c"
contrast_pairs:
  - fg: "#18181b"
    bg: "#faf8f5"
    large: false
  - fg: "#27272a"
    bg: "#faf8f5"
    large: false
  - fg: "#0f4c5c"
    bg: "#faf8f5"
    large: false
---

# Example Design System

Warm editorial paper polarity used by the runnable fixtures in `examples/`.

- Only frontmatter keys (`allow`, `fonts`, `colors`, `contrast_pairs`) authorize tokens during `visual-craft compliance --design-md`.
- Body prose colors (for example `#ff00aa`) are ignored by the compliance gate so documentation examples never silently whitelist unsafe tokens.
