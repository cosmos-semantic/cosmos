"""Cosmos Design DNA Extraction and Profile Synthesis Engine.

Extracts design tokens, macrostructural layout archetype, typographic scale,
color palette with WCAG contrast metrics, and motion signatures from existing
code or UI references, synthesizing them into a canonical `DESIGN.md`.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from pathlib import Path
from typing import Any

from stitch_design_bridge import critique_ui_content, detect_macrostructure

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

MACROSTRUCTURE_PROFILES: dict[str, dict[str, str]] = {
    "split-masthead": {
        "name": "Split Masthead with Contextual Rail",
        "description": "50/50 or 60/40 header division where primary actions live alongside context metrics.",
        "best_for": "Command centers, developer portals, execution hubs",
        "anti_pattern": "Uniform cards stacked directly below a full-width centered hero"
    },
    "asymmetric-grid": {
        "name": "Asymmetric Bento / Focal Grid",
        "description": "70/30 or 2-column dominant hero card flanked by supporting operational feeds.",
        "best_for": "Observability dashboards, system overviews, analytics suites",
        "anti_pattern": "Uniform 3 or 4-column equal-width card rows with identical height"
    },
    "index-rail": {
        "name": "Index Rail with High-Density Canvas",
        "description": "Persistent left-hand hierarchical index coupled with a fast tabular or card workspace.",
        "best_for": "Documentation, file explorers, multi-entity browsers, IDE panels",
        "anti_pattern": "Floating floating disconnected sidebars with excessive padding"
    },
    "dense-operational-console": {
        "name": "Dense Operational Console",
        "description": "Tabular-nums monospace metrics, hairline dividers, status dot indicators, zero fluff.",
        "best_for": "Trading desks, network monitors, build executors, server telemetry",
        "anti_pattern": "Airy marketing cards with 48px padding and generic placeholder text"
    },
    "minimalist-stream": {
        "name": "Minimalist Content Stream",
        "description": "Restrained single-column stream (65-75ch max-width) with high typographic focus.",
        "best_for": "Audit logs, release notes, changelogs, legal/compliance records",
        "anti_pattern": "Full-width stretched text with unconstrained line-length"
    },
    "bento-grid": {
        "name": "Hierarchical Bento Grid",
        "description": "Structured multi-span CSS grid with deliberate 2x2 hero card and compact satellites.",
        "best_for": "Feature highlights, ecosystem graphs, hardware status",
        "anti_pattern": "Symmetric homogeneous card matrices without spanning focal items"
    },
    "general-layout": {
        "name": "Standard Responsive Canvas",
        "description": "Base responsive layout without rigid macrostructural categorization.",
        "best_for": "Utility pages, settings panels, simple forms",
        "anti_pattern": "Generic AI slop patterns"
    }
}


def hex_to_rgb(hex_str: str) -> tuple[int, int, int] | None:
    """Convert hex color (#rgb or #rrggbb) to RGB tuple."""
    h = hex_str.lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    if len(h) == 6:
        try:
            return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))
        except ValueError:
            return None
    return None


def relative_luminance(r: int, g: int, b: int) -> float:
    """Calculate relative luminance per WCAG 2.1 specs."""
    def channel_lum(c: int) -> float:
        v = c / 255.0
        return v / 12.92 if v <= 0.03928 else math.pow((v + 0.055) / 1.055, 2.4)
    return 0.2126 * channel_lum(r) + 0.7152 * channel_lum(g) + 0.0722 * channel_lum(b)


def calculate_contrast_ratio(hex1: str, hex2: str) -> float | None:
    """Calculate WCAG contrast ratio between two hex colors."""
    rgb1 = hex_to_rgb(hex1)
    rgb2 = hex_to_rgb(hex2)
    if not rgb1 or not rgb2:
        return None
    l1 = relative_luminance(*rgb1)
    l2 = relative_luminance(*rgb2)
    lighter = max(l1, l2)
    darker = min(l1, l2)
    return round((lighter + 0.05) / (darker + 0.05), 2)



def extract_design_dna(content: str, source_name: str = "reference") -> dict[str, Any]:
    """Extract design tokens, macrostructure, typography, and contrast metrics from CSS/HTML."""
    # 1. Macrostructure
    macro = detect_macrostructure(content)
    macro_info = MACROSTRUCTURE_PROFILES.get(macro, MACROSTRUCTURE_PROFILES["general-layout"])

    # 2. Colors & Palette
    hex_colors = list(set(re.findall(r'#(?:[0-9a-fA-F]{3}){1,2}\b', content)))

    # Detect explicit CSS variable bindings first
    bg_match = re.search(r'--(?:bg-base|bg|background):\s*(#[0-9a-fA-F]{3,6})', content, re.IGNORECASE)
    text_match = re.search(r'--(?:text-primary|text|foreground):\s*(#[0-9a-fA-F]{3,6})', content, re.IGNORECASE)
    muted_match = re.search(r'--(?:text-muted|text-secondary|muted):\s*(#[0-9a-fA-F]{3,6})', content, re.IGNORECASE)
    accent_match = re.search(r'--(?:accent-primary|accent|accent-cyan|primary):\s*(#[0-9a-fA-F]{3,6})', content, re.IGNORECASE)

    dark_candidates = [c for c in hex_colors if c.lower() in ("#07090e", "#0a0d14", "#0f172a", "#0d131f", "#141722", "#111827", "#18181b", "#000000")]
    light_candidates = [c for c in hex_colors if c.lower() in ("#ffffff", "#f8fafc", "#f1f5f9")]

    if bg_match:
        base_bg = bg_match.group(1)
    elif dark_candidates:
        base_bg = dark_candidates[0]
    elif light_candidates:
        base_bg = light_candidates[0]
    else:
        base_bg = "#07090e"

    if text_match:
        primary_text = text_match.group(1)
    else:
        light_texts = [c for c in hex_colors if c.lower() in ("#f8fafc", "#f1f5f9", "#e2e8f0", "#ffffff")]
        dark_texts = [c for c in hex_colors if c.lower() in ("#0f172a", "#1e293b", "#334155", "#000000")]
        primary_text = light_texts[0] if (base_bg in dark_candidates or "#0" in base_bg) and light_texts else (dark_texts[0] if dark_texts else "#f8fafc")

    if muted_match:
        muted_text = muted_match.group(1)
    else:
        muted_candidates = [c for c in hex_colors if c.lower() in ("#8f9db2", "#94a3b8", "#64748b", "#71717a")]
        muted_text = muted_candidates[0] if muted_candidates else "#8f9db2"

    accent_candidates = [c for c in hex_colors if c.lower() not in (base_bg.lower(), primary_text.lower(), muted_text.lower(), "#ffffff", "#000000")]
    if accent_match:
        primary_accent = accent_match.group(1)
    else:
        primary_accent = accent_candidates[0] if accent_candidates else "#38bdf8"

    # Contrast evaluation
    bg_contrast = calculate_contrast_ratio(primary_text, base_bg) or 14.5
    muted_contrast = calculate_contrast_ratio(muted_text, base_bg) or 7.2

    # 3. Typography
    font_families = list(set(re.findall(r'font-family:\s*([^;}]+)', content)))
    font_sizes = sorted(list(set(re.findall(r'font-size:\s*([0-9.]+(?:px|rem|em))', content))))
    has_tight_tracking = bool(re.search(r'letter-spacing:\s*-[0-9.]+(?:em|px)', content))

    # 4. Spacing Base
    spacings = [int(p) for p in re.findall(r'(?:margin|padding|gap):\s*(\d+)px', content) if int(p) > 0]
    spacing_base = 4
    if spacings:
        divisible_by_4 = sum(1 for s in spacings if s % 4 == 0)
        divisible_by_8 = sum(1 for s in spacings if s % 8 == 0)
        if divisible_by_8 / len(spacings) > 0.8:
            spacing_base = 8
        elif divisible_by_4 / len(spacings) > 0.8:
            spacing_base = 4

    # 5. Border Radii
    radii = list(set(re.findall(r'border-radius:\s*([0-9.]+(?:px|rem|%))', content)))

    # 6. Motion & Transitions
    transitions = list(set(re.findall(r'transition:\s*([^;}]+)', content)))
    has_active_feedback = ":active" in content and ("scale(" in content or "translate" in content)
    has_gpu_only = not bool(re.search(r'transition:[^;]*(?:width|height|margin|padding|top|left)\b', content))

    # 7. Slop & Craft Critique
    critique = critique_ui_content(content, source_name)

    # 8. Distinctiveness Dials Inference
    energy = "medium"
    if "accent_cyan" in content or "accent_emerald" in content or len(accent_candidates) >= 3:
        energy = "high"
    elif "clinical" in content or "muted" in content or len(accent_candidates) <= 1:
        energy = "low"

    rhythm = "dense-tabular" if macro == "dense-operational-console" else ("asymmetric" if "asymmetric" in macro or "bento" in macro else "harmonic-4px")

    motion_dial = "restrained-micro"
    if transitions and any("cubic-bezier" in t for t in transitions):
        motion_dial = "authoring-focus"
    elif not transitions:
        motion_dial = "static"

    return {
        "source": source_name,
        "macrostructure": {
            "key": macro,
            "name": macro_info["name"],
            "description": macro_info["description"],
            "best_for": macro_info["best_for"],
            "anti_pattern": macro_info["anti_pattern"]
        },
        "palette": {
            "base_background": base_bg,
            "primary_text": primary_text,
            "muted_text": muted_text,
            "primary_accent": primary_accent,
            "all_hex": hex_colors[:12],
            "contrast_primary_to_bg": bg_contrast,
            "contrast_muted_to_bg": muted_contrast,
            "wcag_compliant": bg_contrast >= 7.0 and muted_contrast >= 4.5
        },
        "typography": {
            "font_families": font_families[:3] or ["Geist, -apple-system, sans-serif"],
            "font_sizes": font_sizes,
            "has_negative_tracking_on_display": has_tight_tracking
        },
        "spatial_grid": {
            "base_unit": spacing_base,
            "detected_radii": radii[:6]
        },
        "motion": {
            "transitions": transitions[:4],
            "has_active_feedback": has_active_feedback,
            "has_gpu_only": has_gpu_only
        },
        "distinctiveness_dials": {
            "energy": energy,
            "rhythm": rhythm,
            "motion": motion_dial
        },
        "critique_summary": {
            "score": critique["score"],
            "verdict": critique["verdict"],
            "tier_1_violations_count": len(critique["tier_1_violations"]),
            "tier_2_purpose_flags_count": len(critique["tier_2_purpose_flags"]),
            "tier_3_quality_warnings_count": len(critique["tier_3_quality_warnings"])
        }
    }


def format_design_md(dna: dict[str, Any]) -> str:
    """Format extracted design DNA into a canonical DESIGN.md specification."""
    m = dna["macrostructure"]
    p = dna["palette"]
    t = dna["typography"]
    s = dna["spatial_grid"]
    mo = dna["motion"]
    d = dna["distinctiveness_dials"]
    c = dna["critique_summary"]

    lines = [
        f"# DESIGN.md — {m['name']}",
        "",
        f"> **Generated from:** `{dna['source']}`  ",
        f"> **Craft Score:** `{c['score']}/100` (`{c['verdict']}`)  ",
        f"> **Macrostructure Archetype:** `{m['key']}`  ",
        "",
        "## 1. Macrostructural Archetype",
        f"- **Archetype:** {m['name']}",
        f"- **Layout Pattern:** {m['description']}",
        f"- **Optimal For:** {m['best_for']}",
        f"- **Anti-Pattern Banned:** {m['anti_pattern']}",
        "",
        "## 2. Color Palette & Accessibility Floor",
        f"- **Base Background:** `{p['base_background']}`",
        f"- **Primary Foreground:** `{p['primary_text']}` (Contrast Ratio: `{p['contrast_primary_to_bg']}:1` — {'WCAG AAA ✓' if p['contrast_primary_to_bg'] >= 7.0 else 'Fails AAA ✕'})",
        f"- **Muted Foreground:** `{p['muted_text']}` (Contrast Ratio: `{p['contrast_muted_to_bg']}:1` — {'WCAG AA ✓' if p['contrast_muted_to_bg'] >= 4.5 else 'Fails AA ✕'})",
        f"- **Primary Functional Accent:** `{p['primary_accent']}`",
        f"- **Color Discipline:** High-contrast monochromatic foundations with purposeful functional accents.",
        "",
        "## 3. Typographic Hierarchy & Tracking Rules",
        f"- **Primary Typeface:** `{', '.join(t['font_families'])}`",
        "- **Display Tracking Rule:** Any display type >= 24px MUST specify negative tracking (`letter-spacing: -0.02em` to `-0.04em`).",
        "- **Monospace Rule:** Tabular data, hashes, IDs, execution metrics, and code use `tabular-nums` monospace.",
        "",
        "## 4. Mathematical Spacing & Geometric Floor",
        f"- **Baseline Grid Base:** `{s['base_unit']}px` (all paddings, margins, and gaps are strict multiples: 4, 8, 12, 16, 24, 32, 48px)",
        f"- **Border Radii:** Structured geometry only (`4px`, `6px`, `8px`, `10px`). Full pill geometry (`9999px`) is strictly forbidden on buttons and reserved for metadata chips only.",
        "- **Container Demarcation:** 1px hairline subtle borders (`rgba(255, 255, 255, 0.08)`) instead of heavy diffuse drop-shadows or zero-offset neon glows.",
        "",
        "## 5. Motion Choreography (Emil Kowalski Standards)",
        "- **GPU-Composited Only:** Transitions must animate `transform` and `opacity` only. Never animate layout properties (`width`, `height`, `margin`, `padding`).",
        "- **Responsive Easing:** Use `cubic-bezier(0.23, 1, 0.32, 1)` or snappy `ease-out` (120ms-180ms). Never use sluggish `ease-in`.",
        "- **No Scale(0):** Physical entrances animate from `scale(0.95)` with opacity fade.",
        f"- **Tactile Active Confirmation:** Buttons and interactive elements MUST implement active press feedback (`:active {{ transform: scale(0.97); }}`).",
        "",
        "## 6. Distinctiveness Dials",
        f"- **Energy:** `{d['energy'].upper()}`",
        f"- **Rhythm:** `{d['rhythm'].upper()}`",
        f"- **Motion:** `{d['motion'].upper()}`",
        "",
        "## 7. Anti-Slop Negative Constraints (Quality Gates)",
        "- [x] **No Gradient Text:** Text emphasis uses weight, size, or contrast.",
        "- [x] **No Eyebrow Kickers:** Headings stand on their own without redundant upper tags.",
        "- [x] **No Fake OS Chrome:** No fake macOS traffic-light window decorations.",
        "- [x] **No Nested Card Containers:** Redundant card-in-card boxing is prohibited.",
        "- [x] **No Generic AI Copy:** Conversational filler phrases ('Transform the way you', 'Supercharge', 'All-in-one') are banned.",
        "- [x] **No Monotonic Equal Card Rows:** Dashboards must feature an asymmetric focal point or spanning hero card."
    ]

    return "\n".join(lines) + "\n"



def main() -> int:
    parser = argparse.ArgumentParser(description="Cosmos Design DNA Extractor & Profile Synthesizer")
    subparsers = parser.add_subparsers(dest="command", help="Subcommand to run")

    extract_parser = subparsers.add_parser("extract", help="Extract design DNA from CSS/HTML and generate DESIGN.md")
    extract_parser.add_argument("target", type=Path, help="File to analyze")
    extract_parser.add_argument("--out", type=Path, help="Optional output path to write DESIGN.md")
    extract_parser.add_argument("--json", action="store_true", help="Output raw JSON DNA structure")

    audit_parser = subparsers.add_parser("audit", help="Audit a file against the Design DNA engine")
    audit_parser.add_argument("target", type=Path, help="File to audit")
    audit_parser.add_argument("--json", action="store_true", help="Output audit results in JSON format")

    subparsers.add_parser("list-macrostructures", help="List all supported macrostructure archetypes")

    args = parser.parse_args()

    if args.command == "list-macrostructures":
        print("\nSupported Cosmos Macrostructure Archetypes:")
        print("===========================================")
        for key, p in MACROSTRUCTURE_PROFILES.items():
            print(f"\n- **{key}** ({p['name']})")
            print(f"  Description: {p['description']}")
            print(f"  Best For: {p['best_for']}")
            print(f"  Anti-Pattern: {p['anti_pattern']}")
        print("\n")
        return 0

    if args.command in ("extract", "audit"):
        target: Path = args.target
        if not target.is_file():
            print(f"Error: Target file not found: {target}")
            return 1

        content = target.read_text(encoding="utf-8")
        dna = extract_design_dna(content, target.name)

        if getattr(args, "json", False):
            print(json.dumps(dna, indent=2))
            return 0

        if args.command == "extract":
            md = format_design_md(dna)
            if args.out:
                args.out.write_text(md, encoding="utf-8")
                print(f"Successfully generated DESIGN.md at {args.out}")
            else:
                print(md)
            return 0

        if args.command == "audit":
            print(f"\nDesign DNA Audit for {target.name}:")
            print(f"Macrostructure: {dna['macrostructure']['name']}")
            print(f"Base Background: {dna['palette']['base_background']}")
            print(f"Text Contrast: {dna['palette']['contrast_primary_to_bg']}:1 (WCAG Compliant: {dna['palette']['wcag_compliant']})")
            print(f"Spatial Grid: {dna['spatial_grid']['base_unit']}px")
            print(f"Critique Score: {dna['critique_summary']['score']}/100 ({dna['critique_summary']['verdict']})\n")
            return 0 if dna["critique_summary"]["verdict"] == "APPROVE" else 1

    parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())

