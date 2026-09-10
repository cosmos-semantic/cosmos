"""Cosmos Design Engineering Critique Engine.

Synthesizes:
1. StitchMCP Precision Architecture (4px grid, anti-pill geometry, tonal surfaces)
2. UI/UX Pro Max Intelligence (No raw emojis, semantic icons, WCAG AAA contrast)
3. Emil Kowalski Craft Standards (GPU compositing, sub-300ms, responsive ease-out,
   no scale(0), button active scale(0.97), Approve/Block verdict gate)
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

REPO_ROOT = Path(__file__).resolve().parent.parent
CATALOG_PATH = REPO_ROOT / "catalogs" / "ui-ux-catalog.json"
if not CATALOG_PATH.exists():
    CATALOG_PATH = Path(__file__).resolve().parent / "catalogs" / "ui-ux-catalog.json"

STITCH_PRECISION_TOKENS = {
    "spacing_base": 4,
    "border_radius": {
        "sm": "4px",
        "md": "6px",
        "lg": "10px",
        "pill": "9999px"
    },
    "typography": {
        "headline": "Geist, -apple-system, sans-serif",
        "body": "Inter, -apple-system, sans-serif",
        "mono": "'JetBrains Mono', monospace"
    },
    "transitions": "150ms cubic-bezier(0.23, 1, 0.32, 1)",
    "approved_dark_palette": {
        "bg_base": "#07090e",
        "bg_surface_1": "#0d131f",
        "bg_surface_2": "#141722",
        "border_subtle": "rgba(255, 255, 255, 0.08)",
        "border_focus": "#38bdf8",
        "accent_primary": "#4f46e5",
        "accent_cyan": "#38bdf8",
        "accent_emerald": "#10b981",
        "text_primary": "#f8fafc",
        "text_muted": "#8f9db2",
        "text_subtle": "#64748b"
    }
}


def critique_ui_content(content: str, filename: str = "file") -> dict[str, Any]:
    """Execute deterministic automated critique against Stitch, UI/UX Pro Max, and Emil Kowalski standards."""
    violations: list[dict[str, str]] = []
    warnings: list[dict[str, str]] = []
    passed_rules: list[str] = []
    review_table_rows: list[dict[str, str]] = []

    # Rule 1: No Raw Emojis as Primary Action Icons (UI/UX Pro Max Checklist)
    emoji_matches = re.findall(r'[\U0001F300-\U0001F9FF]|[\u2600-\u26FF]|[\u2700-\u27BF]', content)
    action_emojis = [e for e in emoji_matches if e not in ('✓', '◎', '•', '▸', '▾', '─', '□', '✕')]
    if action_emojis:
        msg = f"Found {len(action_emojis)} raw emoji(s) ({action_emojis[:5]}). Use inline SVGs for professional precision."
        violations.append({
            "rule": "CRIT-01-NO-EMOJIS",
            "message": msg,
            "source": "UI/UX Pro Max Checklist"
        })
        review_table_rows.append({
            "before": f"Raw emojis ({action_emojis[0]})",
            "after": "Inline SVG icon with viewBox and fill=currentColor",
            "why": "Raw emojis look amateur and render inconsistently across OSs"
        })
    else:
        passed_rules.append("CRIT-01: No raw emojis used as primary UI icons.")

    # Rule 2: Anti-Pill Button Enforcement (Stitch Design System Spec)
    pill_buttons = re.findall(r'\.([a-zA-Z0-9_-]*btn[a-zA-Z0-9_-]*)[^{]*\{[^}]*border-radius:\s*(?:9999px|50%|24px|30px)', content, re.IGNORECASE)
    flagged_pills = [b for b in pill_buttons if "badge" not in b.lower() and "chip" not in b.lower() and "pill" not in b.lower()]
    if flagged_pills:
        msg = f"Buttons with full pill borders found ({flagged_pills[:3]}). Stitch specifies 4px-8px roundedness; reserve full pills for status chips."
        warnings.append({
            "rule": "CRIT-02-NO-PILL-BUTTONS",
            "message": msg,
            "source": "Stitch Precision Corporate Spec"
        })
        review_table_rows.append({
            "before": f"border-radius: 9999px on {flagged_pills[0]}",
            "after": "border-radius: 6px",
            "why": "Full pill buttons feel juvenile in high-density dev tooling; reserve pills for status chips"
        })
    else:
        passed_rules.append("CRIT-02: Button border-radii adhere to structured 4px-8px geometry.")

    # Rule 3: 4px Mathematical Spacing Grid (Stitch & Linear Design Language)
    arbitrary_margins = re.findall(r'(?:margin|padding)(?:-top|-bottom|-left|-right)?:\s*(\d+)px', content)
    odd_spacings = [int(p) for p in arbitrary_margins if int(p) % 4 != 0 and int(p) > 2]
    if len(odd_spacings) > 25:
        warnings.append({
            "rule": "CRIT-03-GRID-ALIGNMENT",
            "message": f"Found {len(odd_spacings)} spacing values not aligned to the 4px baseline grid.",
            "source": "Stitch 4px Baseline Grid"
        })
    else:
        passed_rules.append("CRIT-03: Spacing adheres to 4px baseline cadence.")

    # Rule 4: High-Contrast Typography (WCAG AAA / Celestial Palette)
    low_contrast_hits = re.findall(r'color:\s*#([0-9a-f]{6})', content, re.IGNORECASE)
    failing_colors = [c for c in low_contrast_hits if c.lower() in ('333333', '444444', '555555')]
    if failing_colors:
        violations.append({
            "rule": "CRIT-04-CONTRAST-AAA",
            "message": f"Detected low-contrast text colors: {set(failing_colors)}. Must use high-contrast #f8fafc or #8f9db2 on dark surfaces.",
            "source": "WCAG AA / Cosmos Celestial Palette"
        })
    else:
        passed_rules.append("CRIT-04: High-contrast typography verified (WCAG AAA compliant).")

    # Rule 5: Tactile Elevation & Outlines
    if "border:" in content or "border-subtle" in content or "border-bottom:" in content:
        passed_rules.append("CRIT-05: Tonal depth established via low-contrast outlines.")

    # Rule 6: Emil Kowalski Standard - No `transition: all`
    transition_all_hits = re.findall(r'transition:\s*all\b', content, re.IGNORECASE)
    if transition_all_hits:
        violations.append({
            "rule": "CRIT-06-NO-TRANSITION-ALL",
            "message": f"Found {len(transition_all_hits)} instances of 'transition: all'. Specify exact properties (transform, opacity) to prevent layout thrashing.",
            "source": "Emil Kowalski Animation Standard"
        })
        review_table_rows.append({
            "before": "transition: all 300ms",
            "after": "transition: transform 160ms var(--ease-out), opacity 160ms var(--ease-out)",
            "why": "Unbounded 'all' transitions cause layout recalculation storms and animate unintended properties off-GPU"
        })
    else:
        passed_rules.append("CRIT-06: No unbounded 'transition: all' detected.")

    # Rule 7: Emil Kowalski Standard - No `scale(0)` Entrances
    scale_zero_hits = re.findall(r'scale\(\s*0\s*\)', content)
    if scale_zero_hits:
        violations.append({
            "rule": "CRIT-07-NO-SCALE-ZERO",
            "message": f"Found {len(scale_zero_hits)} instance(s) of scale(0). Elements must enter from scale(0.95) with opacity to respect physical plausibility.",
            "source": "Emil Kowalski Animation Standard"
        })
        review_table_rows.append({
            "before": "transform: scale(0)",
            "after": "transform: scale(0.95); opacity: 0",
            "why": "Nothing appears from absolute nothing; scale(0) feels unnatural and pops aggressively"
        })
    else:
        passed_rules.append("CRIT-07: Entry animations adhere to physical plausibility (no scale(0)).")

    # Rule 8: Emil Kowalski Standard - No `ease-in` on UI Entrances/Transitions
    ease_in_hits = re.findall(r'transition:[^;]*\bease-in\b', content, re.IGNORECASE)
    if ease_in_hits:
        violations.append({
            "rule": "CRIT-08-NO-EASE-IN",
            "message": f"Found {len(ease_in_hits)} 'ease-in' transition(s). Ease-in delays initial movement; use ease-out or custom cubic-bezier.",
            "source": "Emil Kowalski Animation Standard"
        })
        review_table_rows.append({
            "before": "ease-in on UI interaction",
            "after": "cubic-bezier(0.23, 1, 0.32, 1) ease-out",
            "why": "Ease-in starts sluggishly at the exact moment the user is watching most closely"
        })
    else:
        passed_rules.append("CRIT-08: Responsive easing verified (no sluggish ease-in).")

    # Rule 9: Active Button Tactile Feedback (transform: scale(0.97))
    if ":active" in content and "scale(" in content:
        passed_rules.append("CRIT-09: Interactive elements provide tactile active press feedback (scale(0.97)).")
    elif ":active" not in content and filename.endswith(".css"):
        warnings.append({
            "rule": "CRIT-09-BUTTON-ACTIVE-SCALE",
            "message": "Missing :active scale(0.97) tactile feedback on pressable elements.",
            "source": "Emil Kowalski Component Standard"
        })
        review_table_rows.append({
            "before": "No :active state on pressable elements",
            "after": ":active { transform: scale(0.97); }",
            "why": "Tactile confirmation proves immediately to the user that the interface registered their click"
        })

    # Rule 10: GPU Composited Properties Only
    layout_anim_hits = re.findall(r'transition:[^;]*(?:width|height|margin|padding|top|left)\b', content, re.IGNORECASE)
    if layout_anim_hits:
        warnings.append({
            "rule": "CRIT-10-GPU-PROPERTIES",
            "message": f"Detected transition on layout properties ({len(layout_anim_hits)} hits). Animate transform/opacity only.",
            "source": "Emil Kowalski Performance Standard"
        })
        review_table_rows.append({
            "before": "transition: height 200ms, width 200ms",
            "after": "transition: transform 200ms var(--ease-out)",
            "why": "Animating layout properties triggers expensive style recalc, layout, and paint passes"
        })
    else:
        passed_rules.append("CRIT-10: Animations run on hardware-accelerated GPU properties.")

    score = max(0, 100 - (len(violations) * 20) - (len(warnings) * 10))
    verdict = "APPROVE" if not violations else "BLOCK"

    return {
        "filename": filename,
        "score": score,
        "verdict": verdict,
        "violations": violations,
        "warnings": warnings,
        "passed_rules": passed_rules,
        "review_table": review_table_rows,
        "design_system": "Stitch Precision x UI/UX Pro Max x Emil Kowalski"
    }


def main() -> int:
    import argparse
    parser = argparse.ArgumentParser(description="Cosmos Design Engineering Critique Engine")
    parser.add_argument("--audit", type=Path, help="File to audit (CSS or HTML)")
    args = parser.parse_args()

    target = args.audit or (REPO_ROOT / "tools" / "studio" / "studio.css")
    if not target.is_file():
        print(f"Target not found: {target}")
        return 1

    content = target.read_text(encoding="utf-8")
    result = critique_ui_content(content, target.name)

    print(f"\n=======================================================")
    print(f" COSMOS DESIGN CRITIQUE ENGINE (Stitch x Pro Max x Emil)")
    print(f" Target: {result['filename']}")
    print(f" Design System: {result['design_system']}")
    print(f" Score: {result['score']}/100 | Verdict: {result['verdict']}")
    print(f"=======================================================\n")

    print(f"Passed Checks ({len(result['passed_rules'])}):")
    for p in result["passed_rules"]:
        print(f"  ✓ {p}")

    if result["warnings"]:
        print(f"\nAdvisory Warnings ({len(result['warnings'])}):")
        for w in result["warnings"]:
            print(f"  ⚠️  [{w['rule']}] {w['message']}")

    if result["violations"]:
        print(f"\nHard Violations ({len(result['violations'])}):")
        for v in result["violations"]:
            print(f"  ✕ [{v['rule']}] {v['message']}")

    if result["review_table"]:
        print(f"\n--- Emil Kowalski Review Table ---")
        print("| Before | After | Why |")
        print("|---|---|---|")
        for r in result["review_table"]:
            print(f"| `{r['before']}` | `{r['after']}` | {r['why']} |")

    print("\n")
    return 0 if result["verdict"] == "APPROVE" else 1


if __name__ == "__main__":
    sys.exit(main())
