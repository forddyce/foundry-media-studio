"""Curated visual theme presets, framing/lighting diversity validators, and shot-type model routing."""

from __future__ import annotations

from typing import Any

SHOT_SIZES = ("ECU", "CU", "MCU", "MS", "WIDE", "EXTREME_WIDE", "AERIAL")

CAMERA_ANGLES = (
    "eye_level",
    "pov",
    "low_angle",
    "high_angle",
    "over_the_shoulder",
    "top_down",
    "dutch_angle",
    "worms_eye",
)

SHOT_TYPES = (
    "character",
    "action",
    "landscape",
    "architecture",
    "product",
    "abstract",
    "title_card",
    "callout",
    "map",
)

SHOT_TYPE_ROUTING: dict[str, dict[str, str]] = {
    "character": {"model": "kling-v3-pro", "reason": "Strongest character acting, expression, and native SFX."},
    "action": {"model": "kling-v3-pro", "reason": "Fluid dynamic subject motion and synchronized sound effects."},
    "landscape": {"model": "ltx-pro", "reason": "High-detail environments and camera sweeps at lower cost."},
    "architecture": {"model": "ltx-pro", "reason": "Clean structural geometry and controlled camera moves."},
    "product": {"model": "minimax-h3-max", "reason": "Reference-faithful product framing and controlled motion."},
    "abstract": {"model": "ltx-fast", "reason": "Fast, economical texture/energy B-roll."},
    "title_card": {"model": "motion_graphic", "reason": "Deterministic Pillow/FFmpeg card — crisp exact text, $0 video cost."},
    "callout": {"model": "motion_graphic", "reason": "Deterministic UI/stat callout overlay — exact typography, $0 video cost."},
    "map": {"model": "motion_graphic", "reason": "Deterministic route/map graphic — clean labels, $0 video cost."},
}

THEMES: dict[str, dict[str, Any]] = {
    "photoreal_handheld_doc": {
        "id": "photoreal_handheld_doc",
        "name": "Photorealistic Handheld Documentary",
        "medium_style": (
            "35mm handheld documentary cinematography, natural film grain, shallow depth of field, "
            "authentic candid framing, subtle lens texture, zero CGI sheen"
        ),
        "lighting_progression": [
            "cool crisp early-morning blue daylight through tall windows",
            "overcast neutral-silver ambient exterior light",
            "bright high-contrast midday directional sunlight with soft bounce",
            "warm late-afternoon golden rim light with long shadows",
            "moody dusk practical tungsten lamps against deep twilight blue",
        ],
        "recommended_transitions": ["fade", "dissolve", "whip_right"],
        "avoid": "plastic 3D renders, overly saturated HDR, symmetrical stock-photo poses",
    },
    "editorial_mixed_media": {
        "id": "editorial_mixed_media",
        "name": "Editorial Mixed-Media Collage",
        "medium_style": (
            "tactile editorial mixed-media art direction combining cut-paper textures, risograph halftone accents, "
            "studio photography cutouts, and bold Swiss grid composition"
        ),
        "lighting_progression": [
            "clean cream paper studio daylight with soft contact shadows",
            "vibrant cobalt and coral duotone editorial studio lighting",
            "high-key stark white tabletop strobe with crisp cutout edges",
            "warm ochre and terracotta gallery spotlighting",
            "deep charcoal background with vivid electric cyan and amber accents",
        ],
        "recommended_transitions": ["wipeleft", "wiperight", "slideleft", "whip_left"],
        "avoid": "muddy gradients, generic corporate stock vectors, photoreal clutter",
    },
    "clean_2d_motion": {
        "id": "clean_2d_motion",
        "name": "Clean 2D Motion Graphics",
        "medium_style": (
            "modern flat-plus-depth 2D editorial vector illustration, crisp geometric shapes, subtle matte grain, "
            "generous negative space, sleek Swiss motion-design aesthetic"
        ),
        "lighting_progression": [
            "bright airy off-white canvas with cool slate and cobalt accents",
            "soft mint and ice-blue midtone palette with subtle drop shadows",
            "crisp high-contrast navy canvas with luminous teal highlights",
            "warm sunlit sand and coral-orange accent palette",
            "sleek midnight indigo backdrop with radiant electric-blue focal glow",
        ],
        "recommended_transitions": ["slideleft", "slideright", "wipeup", "smoothleft"],
        "avoid": "busy 3D realism, cluttered backgrounds, model-rendered text",
    },
    "architectural_tilt_shift": {
        "id": "architectural_tilt_shift",
        "name": "Architectural Tilt-Shift",
        "medium_style": (
            "precision miniature tilt-shift photography, ultra-selective shallow focus plane, crisp architectural lines, "
            "tactile scale-model clarity, elevated vantage points"
        ),
        "lighting_progression": [
            "misty pastel dawn light with soft cool atmospheric haze",
            "bright clear mid-morning architectural daylight, crisp shadows",
            "neutral overcast diffused light highlighting material textures",
            "dramatic low golden-hour raking light across rooftops and facades",
            "twilight blue hour with glowing miniature city windows and street trails",
        ],
        "recommended_transitions": ["dissolve", "zoomin", "smoothright"],
        "avoid": "flat eye-level clutter, heavy motion blur, warped perspective",
    },
    "cinematic_anamorphic": {
        "id": "cinematic_anamorphic",
        "name": "Cinematic Anamorphic",
        "medium_style": (
            "widescreen anamorphic cinema lens look, subtle horizontal bokeh, rich filmic contrast, "
            "intentional foreground depth layers, theatrical production design"
        ),
        "lighting_progression": [
            "cool misty dawn cyan ambient light with soft atmospheric depth",
            "clean neutral-steel interior architectural daylight",
            "crisp high-key afternoon sunbeams cutting through haze",
            "rich amber golden-hour backlight with subtle anamorphic flare",
            "dramatic neon-accented night skyline with wet reflective surfaces",
        ],
        "recommended_transitions": ["fade", "fadeblack", "whip_right", "smoothleft"],
        "avoid": "flat webcam lighting, cartoon shading, centered static framing",
    },
    "stylized_isometric_3d": {
        "id": "stylized_isometric_3d",
        "name": "Stylized Isometric 3D",
        "medium_style": (
            "stylized tactile 3D isometric diorama, physically based matte-and-glass materials, "
            "crisp silhouette readability, clean miniature product world"
        ),
        "lighting_progression": [
            "soft cool morning studio key light with icy blue fill",
            "clean neutral daylight studio with crisp softbox reflections",
            "bright afternoon warm-white top light with subtle teal bounce",
            "golden-hour directional rim light casting long soft shadows",
            "deep indigo night diorama lit by glowing UI accents and practicals",
        ],
        "recommended_transitions": ["smoothleft", "zoomin", "dissolve"],
        "avoid": "noisy hyper-realistic clutter, dark unreadable silhouettes",
    },
}


def list_themes() -> list[dict[str, Any]]:
    return list(THEMES.values())


def get_theme(theme_id: str) -> dict[str, Any]:
    key = (theme_id or "").strip().lower().replace("-", "_")
    theme = THEMES.get(key)
    if not theme:
        raise ValueError(f"Unknown theme '{theme_id}'. Choose one of: {', '.join(THEMES)}.")
    return theme


def normalize_shot_size(value: str | None) -> str:
    raw = (value or "").strip().upper().replace("-", "_").replace(" ", "_")
    aliases = {"CLOSE_UP": "CU", "EXTREME_CLOSE_UP": "ECU", "MEDIUM_CLOSE_UP": "MCU", "MEDIUM": "MS", "ESTABLISHING": "WIDE"}
    raw = aliases.get(raw, raw)
    if raw and raw not in SHOT_SIZES:
        raise ValueError(f"shot_size '{value}' must be one of {list(SHOT_SIZES)}.")
    return raw


def normalize_camera_angle(value: str | None) -> str:
    raw = (value or "").strip().lower().replace("-", "_").replace(" ", "_")
    if raw and raw not in CAMERA_ANGLES:
        raise ValueError(f"camera_angle '{value}' must be one of {list(CAMERA_ANGLES)}.")
    return raw


def normalize_shot_type(value: str | None) -> str:
    raw = (value or "").strip().lower().replace("-", "_").replace(" ", "_")
    aliases = {"TITLE": "title_card", "END_CARD": "title_card", "UI": "callout", "STAT": "callout", "BROLL": "landscape"}
    raw = aliases.get(raw, raw)
    if raw and raw not in SHOT_TYPES:
        raise ValueError(f"shot_type '{value}' must be one of {list(SHOT_TYPES)}.")
    return raw


def recommend_model_for_shot(shot_type: str | None) -> dict[str, str]:
    normalized = normalize_shot_type(shot_type) if shot_type else ""
    if normalized and normalized in SHOT_TYPE_ROUTING:
        return {"shot_type": normalized, **SHOT_TYPE_ROUTING[normalized]}
    return {"shot_type": normalized or "general", "model": "kling-v3-pro", "reason": "General-purpose cinematic default with native SFX."}


def validate_framing_diversity(scenes: list[dict[str, Any]], medium_style: str = "") -> list[str]:
    """Flag repetitive framing (3+ consecutive identical shot_size/camera_angle) or lighting sameness."""
    warnings: list[str] = []

    def _check_run(field: str, label: str) -> None:
        run_val, run_len = "", 0
        for s in scenes:
            val = str(s.get(field) or "").strip().lower()
            if val and val == run_val:
                run_len += 1
                if run_len == 3:
                    warnings.append(
                        f"3+ consecutive scenes use the same {label} ('{val}') ending at {s.get('id')}; vary framing to avoid visual sameness."
                    )
            else:
                run_val = val
                run_len = 1 if val else 0

    _check_run("shot_size", "shot_size")
    _check_run("camera_angle", "camera_angle")
    _check_run("scene_lighting", "scene_lighting")

    # Flag if 3+ scenes have no per-scene lighting AND medium_style bakes in a fixed time-of-day/lighting
    if len(scenes) >= 3:
        lit_count = sum(1 for s in scenes if str(s.get("scene_lighting") or "").strip())
        fixed_lighting_terms = ("golden hour", "golden-hour", "sunset", "neon night", "warm glow")
        if lit_count == 0 and any(term in (medium_style or "").lower() for term in fixed_lighting_terms):
            warnings.append(
                "medium_style fixes one lighting mood across all scenes without per-scene `scene_lighting`; "
                "split lighting per scene (e.g. cool morning -> neutral studio -> golden hour -> twilight) for visual variety."
            )
    return warnings
