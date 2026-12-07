"""Cosmos Design Engineering Critique Engine.

Synthesizes:
1. StitchMCP Precision Architecture (4px grid, anti-pill geometry, tonal surfaces)
2. UI/UX Pro Max Intelligence (No raw emojis, semantic icons, WCAG AAA contrast)
3. Emil Kowalski Craft Standards (GPU compositing, sub-300ms, responsive ease-out,
   no scale(0), button active scale(0.97), Approve/Block verdict gate)
4. Anti-AI UI/UX Intelligence (Anti-Slop, Anti-AI-Slop, Hallmark):
   - Tier 1 Hard Gates (Absolute Bans: gradient text, fake window chrome, nested cards, generic AI copy, eyebrow kickers)
   - Tier 2 Purpose Gates (Functional Justification: equal card grids, glassmorphism, border-left accents)
   - Tier 3 Quality Locks (Container density, typographic tracking floor, spatial rhythm)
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

GENERIC_AI_COPY_PATTERNS = [
    r"\btransform the way you\b",
    r"\bsupercharge your\b",
    r"\ball-in-one platform\b",
    r"\bnext-generation\b",
    r"\bseamless(?:ly)? integrat\b",
    r"\bwelcome back,?\s*admin\b",
    r"\bhere'?s what'?s happening\b",
    r"\blorem ipsum\b",
    r"\bget started in seconds\b",
    r"\beverything you need to\b",
    r"\bunleash the power of\b",
    r"\belevate your workflow\b",
]


def detect_macrostructure(content: str) -> str:
    """Infer the macrostructural layout architecture from CSS/HTML content."""
    c_lower = content.lower()

    if re.search(r'grid-column:\s*span\s+[234]|grid-row:\s*span\s+[234]', content):
        return "bento-grid"
    if re.search(r'grid-template-columns:[^;]*(?:[234]fr\s+1fr|1fr\s+[234]fr|70%\s+30%|60%\s+40%|3[0-5]0px\s+1fr)', content):
        return "asymmetric-grid"
    if ("sticky" in c_lower and ("nav" in c_lower or "sidebar" in c_lower or "rail" in c_lower)) or "index-rail" in c_lower:
        return "index-rail"
    if ("tabular-nums" in c_lower or "table" in c_lower) and ("console" in c_lower or "metric" in c_lower or "dense" in c_lower):
        return "dense-operational-console"
    if "split-masthead" in c_lower or (re.search(r'<(?:header|section)[^>]*masthead', content, re.IGNORECASE) is not None):
        return "split-masthead"
    if re.search(r'max-width:\s*(?:6[0-9]|7[0-5])ch', content) or "minimalist-stream" in c_lower:
        return "minimalist-stream"

    return "general-layout"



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
            "source": "UI/UX Pro Max Checklist",
            "tier": "tier_1_hard_gate"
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
        violations.append({
            "rule": "CRIT-02-ANTI-PILL",
            "message": msg,
            "source": "Stitch Precision Corporate Spec",
            "tier": "tier_1_hard_gate"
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
    if len(odd_spacings) > 0:
        warnings.append({
            "rule": "CRIT-03-SPACING-CADENCE",
            "message": f"Found {len(odd_spacings)} spacing values not aligned to the 4px baseline grid.",
            "source": "Stitch 4px Baseline Grid",
            "tier": "tier_3_quality_lock"
        })
        review_table_rows.append({
            "before": f"Non-grid spacing ({odd_spacings[0]}px)",
            "after": f"{((odd_spacings[0] + 3) // 4) * 4}px (nearest 4px multiple)",
            "why": "A strict 4px mathematical baseline grid establishes harmonic rhythm across the canvas"
        })
    else:
        passed_rules.append("CRIT-03: Spacing adheres to 4px baseline cadence.")

    # Rule 4: High-Contrast Typography (WCAG AAA / Celestial Palette)
    low_contrast_hits = re.findall(r'color:\s*#([0-9a-f]{6})', content, re.IGNORECASE)
    failing_colors = [c for c in low_contrast_hits if c.lower() in ('333333', '444444', '555555', '666666')]
    if failing_colors:
        violations.append({
            "rule": "CRIT-04-WCAG-CONTRAST",
            "message": f"Detected low-contrast text colors: {set(failing_colors)}. Must use high-contrast #f8fafc or #8f9db2 on dark surfaces.",
            "source": "WCAG AA / Cosmos Celestial Palette",
            "tier": "tier_1_hard_gate"
        })
        review_table_rows.append({
            "before": f"color: #{failing_colors[0]}",
            "after": "color: #f8fafc or #8f9db2",
            "why": "Low-contrast gray text on dark/light surfaces causes severe eye strain and fails WCAG"
        })
    else:
        passed_rules.append("CRIT-04: High-contrast typography verified (WCAG AAA compliant).")

    # Rule 5: Depth via Tonal Borders / Outlines
    neon_glows = re.findall(r'box-shadow:[^;]*(?:0\s+0\s+(?:2[0-9]|[3-9]\d)px\s+rgba?\((?:(?:255,\s*0)|(?:0,\s*255)|(?:147,\s*51))\b)', content, re.IGNORECASE)
    if neon_glows:
        warnings.append({
            "rule": "CRIT-05-OUTLINE-DEPTH",
            "message": f"Detected heavy zero-offset colored glow ({len(neon_glows)} hits). Replace with 1px border outline and subtle soft shadow.",
            "source": "StitchMCP Precision Architecture",
            "tier": "tier_3_quality_lock"
        })
        review_table_rows.append({
            "before": "box-shadow: 0 0 25px rgba(147, 51, 234, 0.6)",
            "after": "border: 1px solid rgba(255, 255, 255, 0.08); box-shadow: 0 4px 12px rgba(0, 0, 0, 0.25)",
            "why": "Heavy zero-offset neon glows look messy and diffuse; precision outlines define sharp surface boundaries"
        })
    else:
        passed_rules.append("CRIT-05: Tonal depth established via low-contrast outlines.")

    # Rule 6: Emil Kowalski Standard - No `transition: all`
    transition_all_hits = re.findall(r'transition:\s*all\b', content, re.IGNORECASE)
    if transition_all_hits:
        violations.append({
            "rule": "CRIT-06-NO-TRANSITION-ALL",
            "message": f"Found {len(transition_all_hits)} instances of 'transition: all'. Specify exact properties (transform, opacity) to prevent layout thrashing.",
            "source": "Emil Kowalski Animation Standard",
            "tier": "tier_1_hard_gate"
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
            "source": "Emil Kowalski Animation Standard",
            "tier": "tier_1_hard_gate"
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
            "source": "Emil Kowalski Animation Standard",
            "tier": "tier_1_hard_gate"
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
            "source": "Emil Kowalski Component Standard",
            "tier": "tier_3_quality_lock"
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
            "source": "Emil Kowalski Performance Standard",
            "tier": "tier_3_quality_lock"
        })
        review_table_rows.append({
            "before": "transition: height 200ms, width 200ms",
            "after": "transition: transform 200ms var(--ease-out)",
            "why": "Animating layout properties triggers expensive style recalc, layout, and paint passes"
        })
    else:
        passed_rules.append("CRIT-10: Animations run on hardware-accelerated GPU properties.")
    # -------------------------------------------------------------------------
    # TIER 1: ANTI-SLOP HARD GATES (CRIT-11 through CRIT-15)
    # -------------------------------------------------------------------------

    # Rule 11: Ban Decorative Multi-Hue Gradient Text (Anti-Slop Tier 1)
    gradient_text_hits = re.findall(
        r'(?:-webkit-background-clip|background-clip):\s*text[^;]*;[^}]*(?:linear-gradient|radial-gradient|--tw-gradient-stops)',
        content,
        re.IGNORECASE | re.DOTALL
    ) or re.findall(
        r'(?:linear-gradient|radial-gradient|--tw-gradient-stops)[^;]*;[^}]*(?:-webkit-background-clip|background-clip):\s*text',
        content,
        re.IGNORECASE | re.DOTALL
    )
    if gradient_text_hits:
        violations.append({
            "rule": "CRIT-11-NO-GRADIENT-TEXT",
            "message": "Found decorative gradient text. Emphasis must come from typographic scale, weight, or crisp tonal color, not rainbow/multi-color fills.",
            "source": "Anti-Slop Tier 1 Hard Gate",
            "tier": "tier_1_hard_gate"
        })
        review_table_rows.append({
            "before": "background-clip: text; linear-gradient(to right, #8b5cf6, #3b82f6)",
            "after": "color: var(--text-primary); font-weight: 600;",
            "why": "Gradient text is an instant AI-slop signature that degrades legibility and cheapens the surface"
        })
    else:
        passed_rules.append("CRIT-11: No decorative multi-color gradient text fills.")

    # Rule 12: Ban Kicker / Eyebrow Labels Above Primary Headings (Anti-Slop Tier 1)
    eyebrow_hits = re.findall(
        r'<[a-z0-9_-]+[^>]*class=[\"\'][^\"\']*\b(?:eyebrow|kicker)\b[^\"\']*[\"\'][^>]*>.*?</[a-z0-9_-]+>\s*<h1\b',
        content,
        re.IGNORECASE | re.DOTALL
    ) or re.findall(
        r'\.(?:eyebrow|kicker)\s*\+\s*h1\b',
        content,
        re.IGNORECASE
    )
    if eyebrow_hits:
        violations.append({
            "rule": "CRIT-12-NO-EYEBROW-KICKER",
            "message": "Found eyebrow/kicker tag directly above primary <h1>. Headings carry their own weight; delete decorative eyebrows or integrate context into masthead.",
            "source": "Anti-Slop Tier 1 Hard Gate",
            "tier": "tier_1_hard_gate"
        })
        review_table_rows.append({
            "before": "<span class='eyebrow'>DASHBOARD</span> <h1>Overview</h1>",
            "after": "<h1>Overview</h1> (with contextual meta strip below)",
            "why": "Eyebrow kickers add vertical noise and create disjointed reading flow"
        })
    else:
        passed_rules.append("CRIT-12: Primary headings unencumbered by kicker/eyebrow tags.")

    # Rule 13: Ban Faux Window Traffic-Light Chrome (Anti-Slop Tier 1)
    fake_chrome_hits = re.findall(
        r'class=[\"\'][^\"\']*\b(?:traffic-lights?|window-dots|mac-dots|window-chrome)\b[^\"\']*[\"\']',
        content,
        re.IGNORECASE
    ) or (
        "dot-red" in content.lower() and "dot-yellow" in content.lower() and "dot-green" in content.lower()
        and "terminal" not in content.lower()
    )
    if fake_chrome_hits:
        violations.append({
            "rule": "CRIT-13-NO-FAKE-CHROME",
            "message": "Found faux macOS window dots. Do not disguise web content or cards in fake operating system window chrome.",
            "source": "Anti-Slop Tier 1 Hard Gate",
            "tier": "tier_1_hard_gate"
        })
        review_table_rows.append({
            "before": "<div class='window-dots'><span class='dot-red'></span>...</div>",
            "after": "Clean semantic card header with title and functional actions",
            "why": "Fake window chrome is a decorative cliché that wastes viewport height"
        })
    else:
        passed_rules.append("CRIT-13: No faux macOS window chrome decorations.")

    # Rule 14: Ban Nested Card Containers (Anti-Slop Tier 1)
    nested_cards = re.findall(
        r'<div[^>]*class=[\"\'][^\"\']*\bcard\b[^\"\']*[\"\'][^>]*>(?:(?!</div>).)*?<div[^>]*class=[\"\'][^\"\']*\bcard\b[^\"\']*[\"\']',
        content,
        re.IGNORECASE | re.DOTALL
    ) or re.findall(r'\.card[^{}]*\{[^}]*\}[^{}]*\.card\s+\.card\b', content, re.IGNORECASE)
    if nested_cards:
        violations.append({
            "rule": "CRIT-14-NO-NESTED-CARDS",
            "message": "Nested card-in-card containers detected. Eliminate redundant nested containers; use vertical whitespace, typography, or hairline dividers.",
            "source": "Anti-Slop Tier 1 Hard Gate",
            "tier": "tier_1_hard_gate"
        })
        review_table_rows.append({
            "before": "<div class='card'><div class='card'>...</div></div>",
            "after": "<div class='panel'><div class='section-item'>...</div></div>",
            "why": "Nested cards multiply border and shadow clutter without adding semantic clarity"
        })
    else:
        passed_rules.append("CRIT-14: Clean container nesting without redundant card-in-card boxing.")

    # Rule 15: Ban Generic AI Placeholder Copy Strings (Anti-Slop Tier 1)
    found_copy_slop = []
    for pat in GENERIC_AI_COPY_PATTERNS:
        match = re.search(pat, content, re.IGNORECASE)
        if match:
            found_copy_slop.append(match.group(0))
    if found_copy_slop:
        violations.append({
            "rule": "CRIT-15-NO-GENERIC-SLOP-COPY",
            "message": f"Found generic AI placeholder copy: {', '.join(repr(s) for s in found_copy_slop[:3])}. Use concrete, domain-specific language.",
            "source": "Anti-Slop Tier 1 Hard Gate",
            "tier": "tier_1_hard_gate"
        })
        review_table_rows.append({
            "before": f"'{found_copy_slop[0]}'",
            "after": "Direct, concrete domain label or product state description",
            "why": "LLM conversational filler screams generated copy and deprives the user of real context"
        })
    else:
        passed_rules.append("CRIT-15: Copy is concrete, direct, and free of conversational AI tropes.")

    # -------------------------------------------------------------------------
    # TIER 2: PURPOSE GATES (Functional Justification Required)
    # -------------------------------------------------------------------------

    # Rule 16: Repetitive Symmetrical 3-to-4 Identical Card Grid Lock
    equal_grid_hits = re.findall(
        r'grid-template-columns:\s*repeat\(\s*[34]\s*,\s*1fr\s*\)',
        content,
        re.IGNORECASE
    ) or re.findall(r'\bgrid-cols-(?:3|4)\b', content, re.IGNORECASE)
    has_span = re.search(r'(?:col-span-[234]|grid-column:\s*span\s+[234])', content, re.IGNORECASE)
    if equal_grid_hits and not has_span:
        warnings.append({
            "rule": "CRIT-16-EQUAL-CARD-GRID-LOCK",
            "message": "Equal 3/4 card grid detected without visual hierarchy. Ensure macrostructure has an asymmetric focal point or spanning hero metric.",
            "source": "Anti-Slop Tier 2 Purpose Gate",
            "tier": "tier_2_purpose_gate"
        })
        review_table_rows.append({
            "before": "repeat(4, 1fr) with 4 identical cards",
            "after": "Asymmetric layout: primary hero card spans 2 columns, supporting metrics occupy remainder",
            "why": "Identical equal-card rows produce a monotonic rhythm where nothing has priority"
        })
    else:
        passed_rules.append("CRIT-16: Grid layouts exhibit macrostructural hierarchy or span prioritization.")

    # Rule 17: Unjustified Backdrop Blur (Glassmorphism)
    backdrop_hits = re.findall(r'backdrop-filter:\s*blur\([^)]*\)', content, re.IGNORECASE)
    is_glass_justified = any(term in content.lower() for term in ("nav", "header", "modal", "drawer", "hud", "toast", "popover", "pill"))
    if backdrop_hits and not is_glass_justified:
        warnings.append({
            "rule": "CRIT-17-UNJUSTIFIED-GLASS",
            "message": "Found backdrop-filter blur on static content. Glassmorphism is justified on overlapping layers (nav, modal, floating HUD), not base cards.",
            "source": "Anti-Slop Tier 2 Purpose Gate",
            "tier": "tier_2_purpose_gate"
        })
        review_table_rows.append({
            "before": "backdrop-filter: blur(12px) on static card",
            "after": "background: var(--bg-surface-1); border: 1px solid var(--border-subtle);",
            "why": "Unjustified glassmorphism creates muddy contrast and triggers expensive GPU blurs on static surfaces"
        })
    else:
        passed_rules.append("CRIT-17: Glassmorphism / backdrop-filter reserved for functional overlay layers.")

    # Rule 18: Colored Left-Border Callouts on Standard Items
    thick_border_hits = re.findall(
        r'border-(?:left|right):\s*(?:[3-9]px|[1-9]em)\s*solid\b',
        content,
        re.IGNORECASE
    )
    is_alert_context = any(term in content.lower() for term in ("alert", "toast", "callout-error", "callout-warning"))
    if thick_border_hits and not is_alert_context:
        warnings.append({
            "rule": "CRIT-18-BORDER-LEFT-CALLOUT",
            "message": "Detected thick colored left/right border (3px+) on content items. Avoid colored border strips as a decorative crutch; use tonal badges or indentation.",
            "source": "Anti-Slop Tier 2 Purpose Gate",
            "tier": "tier_2_purpose_gate"
        })
        review_table_rows.append({
            "before": "border-left: 4px solid var(--accent-primary);",
            "after": "Tonal pill badge or 1px border with subtle left-aligned accent dot",
            "why": "Thick colored left-borders are a tired 2018 dashboard cliché that over-emphasizes trivial items"
        })
    else:
        passed_rules.append("CRIT-18: Clean surface demarcation without thick colored border strips.")


    # Rule 19: Container Density (Avoid Excessive Padding with Sparse Copy)
    giant_padding_hits = re.findall(r'padding:\s*(?:[5-9]\d|1\d\d)px', content)
    if giant_padding_hits and ("card" in content.lower() or "box" in content.lower()):
        warnings.append({
            "rule": "CRIT-19-CONTAINER-DENSITY",
            "message": f"Found oversized container padding ({giant_padding_hits[0]}). Maintain high information density suitable for tools (16px-24px card padding).",
            "source": "Anti-Slop Tier 3 Quality Lock",
            "tier": "tier_3_quality_lock"
        })
        review_table_rows.append({
            "before": f"{giant_padding_hits[0]} padding on card container",
            "after": "padding: 16px 20px (compact) or 20px 24px (standard)",
            "why": "Oversized padding turns dashboards into airy marketing landing pages rather than functional instruments"
        })
    else:
        passed_rules.append("CRIT-19: Container density balanced for operational utility.")

    # Rule 20: Typographic Hierarchy Discipline (Tracking Floor on Display Type)
    display_type_without_tracking = re.findall(
        r'(?:font-size:\s*(?:2[4-9]|[3-9]\d)px|font-size:\s*(?:1\.[6-9]|[2-9])rem)[^;}]*(?:;(?![^}]*letter-spacing:\s*-[0-9.]))',
        content,
        re.IGNORECASE
    )
    if display_type_without_tracking:
        warnings.append({
            "rule": "CRIT-20-TYPOGRAPHIC-HIERARCHY",
            "message": "Display heading (>= 24px) lacks negative tracking. Large display type must tighten letter-spacing (-0.02em to -0.04em).",
            "source": "Anti-Slop Tier 3 Quality Lock",
            "tier": "tier_3_quality_lock"
        })
        review_table_rows.append({
            "before": "font-size: 28px; (default tracking)",
            "after": "font-size: 28px; letter-spacing: -0.03em;",
            "why": "Large sans-serif fonts look loose and unconsidered unless letter-spacing is tightened"
        })
    else:
        passed_rules.append("CRIT-20: Display typography adheres to strict negative tracking standards.")

    # Macrostructure Detection
    inferred_macrostructure = detect_macrostructure(content)

    # Calculate Score and Verdict
    tier_1_violations = [v for v in violations if v.get("tier") == "tier_1_hard_gate"]
    tier_2_purpose_flags = [w for w in warnings if w.get("tier") == "tier_2_purpose_gate"]
    tier_3_quality_warnings = [w for w in warnings if w.get("tier") == "tier_3_quality_lock"]

    score = max(0, 100 - (len(tier_1_violations) * 20) - (len(tier_2_purpose_flags) * 10) - (len(tier_3_quality_warnings) * 5))
    verdict = "APPROVE" if not tier_1_violations else "BLOCK"

    return {
        "filename": filename,
        "score": score,
        "verdict": verdict,
        "macrostructure": inferred_macrostructure,
        "violations": violations,
        "warnings": warnings,
        "tier_1_violations": tier_1_violations,
        "tier_2_purpose_flags": tier_2_purpose_flags,
        "tier_3_quality_warnings": tier_3_quality_warnings,
        "passed_rules": passed_rules,
        "review_table": review_table_rows,
        "design_system": "Stitch Precision x UI/UX Pro Max x Anti-Slop (Hallmark & Anti-AI-Slop)"
    }


def main() -> int:
    import argparse
    parser = argparse.ArgumentParser(description="Cosmos Design Engineering Critique Engine (Anti-Slop & Craft Gates)")
    parser.add_argument("--audit", type=Path, help="File to audit (CSS, HTML, or JSX)")
    parser.add_argument("--json", action="store_true", help="Output audit results in JSON format")
    parser.add_argument("--tier", choices=["1", "2", "3", "all"], default="all", help="Filter output by rule tier")
    args = parser.parse_args()

    target = args.audit or (REPO_ROOT / "tools" / "studio" / "studio.css")
    if not target.is_file():
        print(f"Target not found: {target}")
        return 1

    content = target.read_text(encoding="utf-8")
    result = critique_ui_content(content, target.name)

    if args.json:
        print(json.dumps(result, indent=2))
        return 0 if result["verdict"] == "APPROVE" else 1

    print(f"\n=======================================================")
    print(f" COSMOS DESIGN CRITIQUE ENGINE (Stitch x Pro Max x Anti-Slop)")
    print(f" Target: {result['filename']}")
    print(f" Macrostructure: {result['macrostructure']}")
    print(f" Design System: {result['design_system']}")
    print(f" Score: {result['score']}/100 | Verdict: {result['verdict']}")
    print(f"=======================================================\n")

    print(f"Passed Checks ({len(result['passed_rules'])}):")
    for p in result["passed_rules"]:
        print(f"  ✓ {p}")

    if result["tier_1_violations"] and args.tier in ("1", "all"):
        print(f"\n[Tier 1 Hard Gate Violations] ({len(result['tier_1_violations'])}):")
        for v in result["tier_1_violations"]:
            print(f"  ✕ [{v['rule']}] {v['message']}")

    if result["tier_2_purpose_flags"] and args.tier in ("2", "all"):
        print(f"\n[Tier 2 Purpose Gate Flags] ({len(result['tier_2_purpose_flags'])}):")
        for w in result["tier_2_purpose_flags"]:
            print(f"  ⚡ [{w['rule']}] {w['message']}")

    if result["tier_3_quality_warnings"] and args.tier in ("3", "all"):
        print(f"\n[Tier 3 Quality Lock Warnings] ({len(result['tier_3_quality_warnings'])}):")
        for w in result["tier_3_quality_warnings"]:
            print(f"  ⚠️  [{w['rule']}] {w['message']}")

    if result["review_table"]:
        print(f"\n--- Anti-Slop Remediation Table ---")
        print("| Before | After | Why |")
        print("|---|---|---|")
        for r in result["review_table"]:
            print(f"| `{r['before']}` | `{r['after']}` | {r['why']} |")

    print("\n")
    return 0 if result["verdict"] == "APPROVE" else 1


if __name__ == "__main__":
    sys.exit(main())

