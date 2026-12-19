#!/usr/bin/env python3
"""Demonstrate the isolated 4-item HND-04 V2 bundle and bounded Canvas State machine."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

from visual_craft import image_providers, vc_common


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="vc_hnd04_example_") as tmpdir:
        preview_png = Path(tmpdir) / "preview.png"
        image_providers.generate_image(
            prompt="Architectural cardstock prism study on warm paper backdrop",
            output_path=preview_png,
            provider_name="mock",
            aspect_ratio="16:9",
            image_size="1K",
            mime_type="image/png",
            allowed_roots=(Path(tmpdir),),
        )

        # Start with a fresh Canvas State for an image deliverable (max_renders=3).
        state = {
            "slug": "prism-hero-example",
            "modality": "image",
            "renders_used": 0,
            "patch_rounds_used": 0,
            "resets_used": 0,
            "consecutive_stagnant_originality": 0,
            "status": "running",
        }

        v1_report = {
            "status": "PASS",
            "image_metrics": {"width": 1024, "height": 576},
            "findings": [],
        }

        # Advance state from V1 PASS -> awaiting_v2.
        state = vc_common.advance_canvas_state(state, v1_status="PASS")
        print(f"After V1 PASS: status={state['status']} action={state['action']}")

        # Build the strict 4-item StruQ XML bundle for read-only visual-verifier.
        # Passing extra_keys (such as code diffs or generator reasoning) raises ValueError.
        bundle = vc_common.build_hnd04_bundle(
            user_brief="Create a crisp architectural prism hero image on warm paper.",
            png_paths=[str(preview_png)],
            v1_reports=v1_report,
            calibration_anchors=[
                "Reject garbled pseudo-text, plastic neon gradients, and cluttered symmetry."
            ],
        )
        print("\n--- HND-04 Bundle ---")
        print(bundle)

        # Record a simulated V2 APPROVE verdict.
        state = vc_common.advance_canvas_state(state, v1_status="PASS", v2_verdict="APPROVE")
        print("\n--- Final State ---")
        print(json.dumps(state, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
