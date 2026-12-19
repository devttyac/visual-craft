#!/usr/bin/env python3
"""Generate a clean 2-slide native editable .pptx deck matching examples/design-system/DESIGN.md."""

from __future__ import annotations

import argparse
from pathlib import Path

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.util import Inches, Pt

BG = RGBColor(0xFA, 0xF8, 0xF5)
INK = RGBColor(0x18, 0x18, 0x1B)
MUTED = RGBColor(0x27, 0x27, 0x2A)
ACCENT = RGBColor(0x0F, 0x4C, 0x5C)


def build_deck(output_path: Path) -> Path:
    prs = Presentation()
    prs.slide_width = Inches(13.333)
    prs.slide_height = Inches(7.5)

    # Slide 1 — Hero Statement
    s1 = prs.slides.add_slide(prs.slide_layouts[6])
    fill1 = s1.background.fill
    fill1.solid()
    fill1.fore_color.rgb = BG

    kicker = s1.shapes.add_textbox(Inches(0.8), Inches(1.8), Inches(11.5), Inches(0.6))
    kicker.name = "hero_kicker"
    kr = kicker.text_frame.paragraphs[0].add_run()
    kr.text = "VISUAL CRAFT EXAMPLE DECK"
    kr.font.name = "Helvetica Neue"
    kr.font.size = Pt(14)
    kr.font.color.rgb = ACCENT

    title = s1.shapes.add_textbox(Inches(0.8), Inches(2.5), Inches(11.5), Inches(1.8))
    title.name = "hero_title"
    tr = title.text_frame.paragraphs[0].add_run()
    tr.text = "Deterministic Quality Gates\nfor Native Slide Decks"
    tr.font.name = "Georgia"
    tr.font.size = Pt(44)
    tr.font.color.rgb = INK

    sub = s1.shapes.add_textbox(Inches(0.8), Inches(4.6), Inches(9.5), Inches(0.9))
    sub.name = "hero_subtitle"
    sr = sub.text_frame.paragraphs[0].add_run()
    sr.text = "Editable shapes, explicit safe margins, verified contrast, and zero unintended overlaps."
    sr.font.name = "Helvetica Neue"
    sr.font.size = Pt(18)
    sr.font.color.rgb = MUTED

    s1.notes_slide.notes_text_frame.text = "Slide 1 introduces the closed-loop .pptx quality contract."

    # Slide 2 — Asymmetric Split
    s2 = prs.slides.add_slide(prs.slide_layouts[6])
    fill2 = s2.background.fill
    fill2.solid()
    fill2.fore_color.rgb = BG

    heading = s2.shapes.add_textbox(Inches(0.8), Inches(0.7), Inches(11.5), Inches(0.9))
    heading.name = "split_heading"
    hr = heading.text_frame.paragraphs[0].add_run()
    hr.text = "Three Checks Before Release"
    hr.font.name = "Georgia"
    hr.font.size = Pt(34)
    hr.font.color.rgb = INK

    left_col = s2.shapes.add_textbox(Inches(0.8), Inches(2.0), Inches(7.0), Inches(4.2))
    left_col.name = "split_body"
    lines = [
        "1. Archive safety: block macros, external rels, and DTD/ENTITY.",
        "2. Geometry audit: reject off-slide bounds and unmarked overlaps.",
        "3. Token compliance: verify fonts, colors, and contrast pairs.",
    ]
    for idx, line in enumerate(lines):
        p = left_col.text_frame.paragraphs[0] if idx == 0 else left_col.text_frame.add_paragraph()
        p.space_after = Pt(14)
        run = p.add_run()
        run.text = line
        run.font.name = "Helvetica Neue"
        run.font.size = Pt(18)
        run.font.color.rgb = MUTED

    metric_card = s2.shapes.add_textbox(Inches(8.4), Inches(2.0), Inches(4.1), Inches(3.4))
    metric_card.name = "metric_card [overlap:intended]"
    mr = metric_card.text_frame.paragraphs[0].add_run()
    mr.text = "16:9 Native"
    mr.font.name = "Georgia"
    mr.font.size = Pt(30)
    mr.font.color.rgb = ACCENT
    mp = metric_card.text_frame.add_paragraph()
    mpr = mp.add_run()
    mpr.text = "Every shape stays editable in PowerPoint and Keynote."
    mpr.font.name = "Helvetica Neue"
    mpr.font.size = Pt(14)
    mpr.font.color.rgb = MUTED

    s2.notes_slide.notes_text_frame.text = "Slide 2 summarizes archive, geometry, and token checks."

    output_path.parent.mkdir(parents=True, exist_ok=True)
    prs.save(str(output_path))
    return output_path


def main() -> int:
    parser = argparse.ArgumentParser(description="Build a 2-slide sample .pptx deck.")
    parser.add_argument("--output", default="sample_deck.pptx", help="Output .pptx file path")
    args = parser.parse_args()
    out = build_deck(Path(args.output))
    print(f"Wrote sample deck: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
