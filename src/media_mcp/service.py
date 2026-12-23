"""Tool implementations. Synchronous and host-agnostic so they can be unit/integration tested directly."""

from __future__ import annotations

import json
import logging
import math
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor, wait
from pathlib import Path
from typing import Any

from mcp.types import CallToolResult

from . import compose, contact_sheet, foundry_http, images, imaging, manifest, media_ops, speech, storage, textcards, themes, video
from .config import get_settings
from .results import ok

log = logging.getLogger("media_mcp")

DRAFT_SIZES = {"16:9": "1280x720", "9:16": "720x1280", "1:1": "1024x1024"}
LINK_HOURS = 24
MAX_WAIT_SECONDS = 150
SELECT_BUDGET_SECONDS = 160
LETTERS = "ABCDEFGH"

CAMERA_MOTIONS = {
    "dolly_in", "dolly_out", "dolly_left", "dolly_right",
    "pan_left", "pan_right", "track_forward", "track_back",
    "crane_up", "crane_down", "jib_up", "jib_down",
    "orbit", "static", "focus_shift",
}

_LTX_CAMERA_MAP = {
    "dolly_in": "dolly_in",
    "dolly_out": "dolly_out",
    "dolly_left": "dolly_left",
    "dolly_right": "dolly_right",
    "pan_left": "dolly_left",
    "pan_right": "dolly_right",
    "track_forward": "dolly_in",
    "track_back": "dolly_out",
    "crane_up": "jib_up",
    "crane_down": "jib_down",
    "jib_up": "jib_up",
    "jib_down": "jib_down",
    "static": "static",
    "focus_shift": "focus_shift",
}

_OPPOSING_MOTIONS = {
    ("pan_left", "pan_right"), ("pan_right", "pan_left"),
    ("dolly_left", "dolly_right"), ("dolly_right", "dolly_left"),
    ("dolly_in", "dolly_out"), ("dolly_out", "dolly_in"),
    ("track_forward", "track_back"), ("track_back", "track_forward"),
    ("crane_up", "crane_down"), ("crane_down", "crane_up"),
    ("jib_up", "jib_down"), ("jib_down", "jib_up"),
}


def validate_camera_continuity(scenes: list[dict[str, Any]]) -> list[str]:
    """Flag jarring adjacent camera-motion reversals or long runs of static shots."""
    warnings: list[str] = []
    motions = [str(s.get("camera_motion") or "").strip().lower() for s in scenes]
    for i in range(1, len(motions)):
        prev_m, curr_m = motions[i - 1], motions[i]
        if prev_m and curr_m and (prev_m, curr_m) in _OPPOSING_MOTIONS:
            warnings.append(
                f"Scene {scenes[i - 1].get('id')} ({prev_m}) -> {scenes[i].get('id')} ({curr_m}) reverses camera direction abruptly."
            )
    static_run = 0
    for i, m in enumerate(motions):
        if m == "static":
            static_run += 1
            if static_run == 3:
                warnings.append(f"3+ consecutive static shots ending at {scenes[i].get('id')}; add camera motion for flow.")
        else:
            static_run = 0
    return warnings


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def parse_json_arg(value: Any, name: str) -> Any:
    """MCP clients send objects/arrays either as JSON values or JSON strings."""
    if value is None or value == "":
        return None
    if isinstance(value, str):
        try:
            return json.loads(value)
        except json.JSONDecodeError as exc:
            raise ValueError(f"{name} must be valid JSON: {exc}") from exc
    return value


def as_list(value: Any, name: str) -> list:
    parsed = parse_json_arg(value, name)
    if parsed is None:
        return []
    if isinstance(parsed, str):
        return [parsed]
    if not isinstance(parsed, list):
        raise ValueError(f"{name} must be an array.")
    return parsed


def _view(asset: dict[str, Any], link: bool = True) -> dict[str, Any]:
    view = {"id": asset["id"], "kind": asset["kind"], "label": asset.get("label"), "content_type": asset["content_type"]}
    for key in ("width", "height", "duration", "scene_id", "has_audio"):
        if key in asset.get("meta", {}):
            view[key] = asset["meta"][key]
    if link:
        view["url"] = storage.media_link(asset["path"], LINK_HOURS)
    return view


def _link(asset: dict[str, Any], description: str = "") -> dict[str, str]:
    return {
        "url": storage.media_link(asset["path"], LINK_HOURS),
        "name": asset.get("label") or asset["id"],
        "mime_type": asset["content_type"],
        "description": description,
    }


def _size(value: str) -> tuple[int, int]:
    try:
        width, height = (int(x) for x in value.lower().split("x"))
    except (ValueError, AttributeError) as exc:
        raise ValueError("size must look like 1920x1080.") from exc
    if width % 2 or height % 2 or not (320 <= width <= 3840 and 320 <= height <= 3840):
        raise ValueError("size must use even numbers between 320 and 3840 (e.g. 1920x1080 or 1080x1920).")
    return width, height


def _generation_size(width: int, height: int) -> str:
    """Closest gpt-image-2 size (multiples of 16) for a target output size; output is cover-cropped afterwards."""
    w16, h16 = math.ceil(width / 16) * 16, math.ceil(height / 16) * 16
    while w16 * h16 > 8_294_400:
        w16, h16 = w16 - 16, h16 - 16 * h16 // w16
    size = f"{w16}x{h16}"
    images.parse_size(size)
    return size


# ---------------------------------------------------------------------------
# projects
# ---------------------------------------------------------------------------

def create_project(title: str, brief: str = "") -> CallToolResult:
    created = manifest.create(title.strip() or "untitled", brief)
    return ok(
        f"Created project {created['project_id']}. Pass this project_id to every other tool.",
        {"project_id": created["project_id"], "title": created["title"]},
    )


def get_project(project_id: str, include_links: bool = True) -> CallToolResult:
    data = manifest.get(project_id)
    assets = sorted(data["assets"].values(), key=lambda a: a["created_at"])[-60:]
    jobs = [
        {k: job.get(k) for k in ("id", "model", "status", "duration", "label", "asset_id", "stem_id", "poster_id")}
        for job in data["jobs"].values()
    ]
    storyboards = {
        sb_id: {
            "contact_sheet": sb.get("contact_sheet"),
            "scenes": [
                {"id": s["id"], "title": s.get("title"), "variants": [v["label"] for v in s["variants"]], "pick": s.get("pick")}
                for s in sb["scenes"]
            ],
        }
        for sb_id, sb in data["storyboards"].items()
    }
    summary = {
        "project_id": data["project_id"],
        "title": data["title"],
        "brief": data.get("brief", ""),
        "usage": data["usage"],
        "selections": data["selections"],
        "storyboards": storyboards,
        "jobs": jobs,
        "assets": [_view(a, link=include_links) for a in assets],
    }
    return ok(f"Project {project_id}: {len(data['assets'])} assets, {len(jobs)} video jobs.", summary)


_IMPORT_MIME_BY_EXT = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".mp4": "video/mp4",
    ".mov": "video/mp4",
    ".webm": "video/mp4",
    ".mkv": "video/mp4",
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
    ".m4a": "audio/mpeg",
    ".aac": "audio/mpeg",
    ".ogg": "audio/mpeg",
}
MAX_IMPORT_BYTES = 200 * 1024 * 1024


def import_asset(
    project_id: str,
    source: str,
    kind: str = "",
    label: str = "",
) -> CallToolResult:
    """Import a local file (local storage mode) or HTTPS URL (image, video, or audio) into the project."""
    manifest.get(project_id)
    src = (source or "").strip()
    if not src:
        raise ValueError("source path or https URL is required.")

    if src.startswith("https://"):
        raw = storage.fetch_url(src)
        source_name = Path(src.split("?", 1)[0]).name or "imported"
        ext = Path(source_name).suffix.lower()
    else:
        if get_settings().storage_backend != "local":
            raise ValueError("Local file imports are only available when STORAGE_BACKEND=local; pass an https:// URL.")
        path = Path(src).expanduser().resolve()
        if not path.is_file():
            raise ValueError(f"Local file not found: {src}")
        if path.stat().st_size > MAX_IMPORT_BYTES:
            raise ValueError(f"File exceeds {MAX_IMPORT_BYTES // (1024 * 1024)} MB import limit.")
        raw = path.read_bytes()
        source_name = path.name
        ext = path.suffix.lower()

    mime = _IMPORT_MIME_BY_EXT.get(ext, "")
    req_kind = (kind or "").strip().lower()
    if not mime:
        if req_kind in ("image", "reference", "character_sheet"):
            mime = "image/png"
        elif req_kind == "video":
            mime = "video/mp4"
        elif req_kind in ("audio", "audio_stem", "narration", "music"):
            mime = "audio/mpeg"
        else:
            raise ValueError(f"Unsupported file extension '{ext or '(none)'}'. Supported: {', '.join(sorted(_IMPORT_MIME_BY_EXT))}.")

    eff_label = (label or Path(source_name).stem).strip() or "imported"

    if mime.startswith("image/"):
        png = imaging.to_png(raw, max_edge=3840)
        width, height = imaging.size_of(png)
        prefix = "chr" if req_kind == "character_sheet" else ("ref" if req_kind == "reference" else "img")
        asset_kind = req_kind if req_kind in ("character_sheet", "reference", "image") else "image"
        asset = manifest.save_asset(
            project_id, png, "image/png", kind=asset_kind, prefix=prefix, folder="images",
            meta={"width": width, "height": height, "imported": True, "source_name": source_name},
            label=eff_label,
        )
        return ok(
            f"Imported image {asset['id']} ({width}x{height}) from {source_name}.",
            {"project_id": project_id, "asset": _view(asset)},
            thumbnails=[imaging.thumbnail_jpeg(png, 512)],
            links=[_link(asset, f"Imported image ({source_name})")],
        )

    if mime.startswith("video/"):
        with tempfile.TemporaryDirectory() as tmp:
            clip_path = Path(tmp) / f"import{ext or '.mp4'}"
            clip_path.write_bytes(raw)
            info = media_ops.probe(clip_path)
            lead_in_s = media_ops.detect_static_lead_in(clip_path)
            poster_path = Path(tmp) / "poster.jpg"
            media_ops.poster(clip_path, poster_path)
            stem_path = Path(tmp) / "stem.wav"
            has_stem = media_ops.extract_audio(clip_path, stem_path)
            meta = {
                "duration": round(info["duration"], 3),
                "width": info["width"],
                "height": info["height"],
                "fps": info.get("fps", 0.0),
                "has_audio": info["has_audio"],
                "static_lead_in_s": lead_in_s,
                "imported": True,
                "source_name": source_name,
            }
            clip_asset = manifest.save_asset(
                project_id, raw, "video/mp4", kind="video", prefix="vid", folder="videos",
                meta=meta, label=eff_label,
            )
            poster_bytes = poster_path.read_bytes()
            poster_asset = manifest.save_asset(
                project_id, poster_bytes, "image/jpeg", kind="poster", prefix="pst", folder="posters",
                meta={"video": clip_asset["id"]}, label=f"{eff_label} poster",
            )
            stem_asset = None
            if has_stem:
                stem_asset = manifest.save_asset(
                    project_id, stem_path.read_bytes(), "audio/wav", kind="audio_stem", prefix="stm", folder="audio",
                    meta={"video": clip_asset["id"], "duration": meta["duration"]}, label=f"{eff_label} audio",
                )
        links = [_link(clip_asset, f"Imported video ({source_name})")]
        if stem_asset:
            links.append(_link(stem_asset, "Extracted audio stem (WAV)"))
        return ok(
            f"Imported video {clip_asset['id']} ({meta['duration']:.2f}s, {meta['width']}x{meta['height']}, audio={meta['has_audio']}) from {source_name}.",
            {
                "project_id": project_id,
                "asset": _view(clip_asset),
                "poster": _view(poster_asset, link=False),
                "audio_stem": _view(stem_asset) if stem_asset else None,
            },
            thumbnails=[imaging.thumbnail_jpeg(poster_bytes, 640)],
            links=links,
        )

    # Audio import
    with tempfile.TemporaryDirectory() as tmp:
        audio_path = Path(tmp) / f"import{ext or '.mp3'}"
        audio_path.write_bytes(raw)
        info = media_ops.probe(audio_path)
    prefix = "stm" if req_kind == "audio_stem" else "aud"
    asset_kind = req_kind if req_kind in ("audio_stem", "narration", "music", "audio") else "audio"
    audio_asset = manifest.save_asset(
        project_id, raw, mime, kind=asset_kind, prefix=prefix, folder="audio",
        meta={"duration": round(info["duration"], 3), "imported": True, "source_name": source_name},
        label=eff_label,
    )
    return ok(
        f"Imported audio {audio_asset['id']} ({info['duration']:.2f}s) from {source_name}.",
        {"project_id": project_id, "asset": _view(audio_asset)},
        links=[_link(audio_asset, f"Imported audio ({source_name})")],
    )


# ---------------------------------------------------------------------------
# images
# ---------------------------------------------------------------------------

def generate_image(
    project_id: str,
    prompt: str,
    size: str = "1536x864",
    quality: str = "medium",
    model: str = "final",
    count: int = 1,
    reference_assets: Any = None,
    mask_asset: str = "",
    label: str = "",
) -> CallToolResult:
    refs = [manifest.read_asset_bytes(project_id, ref)[0] for ref in as_list(reference_assets, "reference_assets")]
    mask = manifest.read_asset_bytes(project_id, mask_asset)[0] if mask_asset else None
    if refs:
        outputs = images.edit(prompt, refs, size=size, quality=quality, n=count, model=model, mask=mask)
    else:
        outputs = images.generate(prompt, size=size, quality=quality, n=count, model=model)
    width, height = images.parse_size(size)
    saved = []
    for i, data in enumerate(outputs):
        saved.append(
            manifest.save_asset(
                project_id, data, "image/png", kind="image", prefix="img", folder="images",
                meta={"model": images.resolve_deployment(model), "prompt": prompt, "size": size, "quality": quality,
                      "width": width, "height": height, "references": as_list(reference_assets, "reference_assets")},
                label=(f"{label}-{i + 1}" if label and len(outputs) > 1 else label) or None,
            )
        )
    manifest.add_usage(project_id, images=len(outputs))
    return ok(
        f"Generated {len(saved)} image(s) with {images.resolve_deployment(model)}.",
        {"project_id": project_id, "assets": [_view(a) for a in saved]},
        thumbnails=[imaging.thumbnail_jpeg(d, 512) for d in outputs],
        links=[_link(a) for a in saved],
    )


def generate_character_sheet(
    project_id: str,
    character_description: str,
    medium_style: str = "",
    theme: str = "",
    size: str = "1536x864",
    quality: str = "high",
    label: str = "character-sheet",
    source_reference: str = "",
) -> CallToolResult:
    """Generate a locked 3-view character turnaround reference sheet (chr-...) to keep a hero visually consistent."""
    if not (character_description or "").strip():
        raise ValueError("character_description is required.")
    theme_obj = themes.get_theme(theme) if theme else None
    effective_medium = (medium_style or (theme_obj["medium_style"] if theme_obj else "")).strip()
    prompt = (
        f"Character design turnaround reference sheet, three full-body views side by side (front view, "
        f"three-quarter view, side profile) on a clean neutral studio backdrop, even flat studio lighting, "
        f"consistent proportions, outfit, accessories and colors across all three views, no text or labels.\n"
        f"Character: {character_description.strip()}"
    )
    if effective_medium:
        prompt += f"\nVisual medium: {effective_medium}"
    if source_reference:
        src_bytes, _ = manifest.read_asset_bytes(project_id, source_reference)
        outputs = images.edit(prompt, [src_bytes], size=size, quality=quality, n=1, model="final")
    else:
        outputs = images.generate(prompt, size=size, quality=quality, n=1, model="final")
    width, height = images.parse_size(size)
    asset = manifest.save_asset(
        project_id,
        outputs[0],
        "image/png",
        kind="character_ref",
        prefix="chr",
        folder="references",
        meta={
            "model": images.resolve_deployment("final"),
            "character_description": character_description.strip(),
            "medium_style": effective_medium,
            "theme": theme_obj["id"] if theme_obj else "",
            "source_reference": source_reference or None,
            "width": width,
            "height": height,
        },
        label=label or "character-sheet",
    )
    manifest.add_usage(project_id, images=1)
    return ok(
        f"Character turnaround sheet ready: {asset['id']}. Pass it as `character_reference` into "
        "visualize_storyboard and select_references to lock visual consistency across every shot.",
        {"project_id": project_id, "character_reference": _view(asset)},
        thumbnails=[imaging.thumbnail_jpeg(outputs[0], 768)],
        links=[_link(asset, "Character turnaround reference sheet")],
    )


def _compose_scene_prompt(scene: dict[str, Any], medium_style: str) -> str:
    parts = [scene["prompt"].strip()]
    framing_bits = []
    if scene.get("shot_size"):
        framing_bits.append(f"{scene['shot_size']} shot")
    if scene.get("camera_angle"):
        framing_bits.append(f"{scene['camera_angle'].replace('_', ' ')} camera angle")
    if framing_bits:
        parts.append("Framing: " + ", ".join(framing_bits))
    if scene.get("scene_lighting"):
        parts.append(f"Lighting & palette: {scene['scene_lighting']}")
    if medium_style:
        parts.append(f"Visual medium: {medium_style}")
    return "\n".join(parts)


# ---------------------------------------------------------------------------
# visualize (previz)
# ---------------------------------------------------------------------------

def visualize_storyboard(
    project_id: str,
    scenes: Any,
    variants: int = 3,
    style: str = "",
    aspect_ratio: str = "16:9",
    quality: str = "low",
    medium_style: str = "",
    theme: str = "",
    character_reference: str = "",
) -> CallToolResult:
    scene_list = as_list(scenes, "scenes")
    if not 1 <= len(scene_list) <= 6:
        raise ValueError("Provide 1-6 scenes, each {id, title, prompt}.")
    variants = max(1, min(int(variants), 4))
    if aspect_ratio not in DRAFT_SIZES:
        raise ValueError(f"aspect_ratio must be one of {list(DRAFT_SIZES)}.")
    size = DRAFT_SIZES[aspect_ratio]
    storyboard_id = manifest.new_id("sb")

    theme_obj = themes.get_theme(theme) if theme else None
    effective_medium = (medium_style or style or (theme_obj["medium_style"] if theme_obj else "")).strip()
    char_bytes = manifest.read_asset_bytes(project_id, character_reference)[0] if character_reference else None

    normalized = []
    for i, scene in enumerate(scene_list):
        if isinstance(scene, str):
            scene = {"prompt": scene}
        if not scene.get("prompt"):
            raise ValueError("Every scene needs a prompt.")
        cam = str(scene.get("camera_motion") or "").strip().lower()
        if cam and cam not in CAMERA_MOTIONS:
            raise ValueError(f"camera_motion '{cam}' must be one of {sorted(CAMERA_MOTIONS)}.")
        shot_size = themes.normalize_shot_size(scene.get("shot_size"))
        camera_angle = themes.normalize_camera_angle(scene.get("camera_angle"))
        shot_type = themes.normalize_shot_type(scene.get("shot_type"))
        lighting = str(scene.get("scene_lighting") or "").strip()
        if not lighting and theme_obj:
            prog = theme_obj["lighting_progression"]
            lighting = prog[i % len(prog)]
        entry: dict[str, Any] = {
            "id": str(scene.get("id") or f"s{i + 1}"),
            "title": scene.get("title") or f"Scene {i + 1}",
            "prompt": scene["prompt"],
            "recommended_model": themes.recommend_model_for_shot(shot_type)["model"],
        }
        if cam:
            entry["camera_motion"] = cam
        if shot_size:
            entry["shot_size"] = shot_size
        if camera_angle:
            entry["camera_angle"] = camera_angle
        if shot_type:
            entry["shot_type"] = shot_type
        if lighting:
            entry["scene_lighting"] = lighting
        normalized.append(entry)

    continuity_warnings = validate_camera_continuity(normalized)
    diversity_warnings = themes.validate_framing_diversity(normalized, effective_medium)

    def run_scene(index_scene: tuple[int, dict]) -> list[tuple[str, dict, bytes]]:
        index, scene = index_scene
        full_prompt = _compose_scene_prompt(scene, effective_medium)
        if char_bytes is not None:
            full_prompt += "\nKeep the exact character design, outfit and proportions from the reference turnaround sheet."
            outputs = images.edit(full_prompt, [char_bytes], size=size, quality=quality, n=variants, model="draft")
        else:
            outputs = images.generate(full_prompt, size=size, quality=quality, n=variants, model="draft")
        rows = []
        for v, data in enumerate(outputs):
            label = f"S{index + 1}-{LETTERS[v]}"
            asset = manifest.save_asset(
                project_id, data, "image/png", kind="draft", prefix="drf", folder="drafts",
                meta={"storyboard_id": storyboard_id, "scene_id": scene["id"], "prompt": full_prompt, "size": size},
                label=label,
            )
            rows.append((label, asset, data))
        return rows

    with ThreadPoolExecutor(max_workers=min(3, len(normalized))) as pool:
        results = list(pool.map(run_scene, enumerate(normalized)))

    sheet_rows, record_scenes, total = [], [], 0
    for (index, scene), variants_out in zip(enumerate(normalized), results):
        total += len(variants_out)
        sheet_rows.append({"title": f"S{index + 1} · {scene['title']}", "cells": [{"label": l, "image": d} for l, _, d in variants_out]})
        record_scenes.append({**scene, "variants": [{"label": l, "asset_id": a["id"]} for l, a, _ in variants_out]})

    sheet = contact_sheet.build(sheet_rows)
    sheet_asset = manifest.save_asset(
        project_id, sheet, "image/jpeg", kind="contact_sheet", prefix="cs", folder="contact-sheets",
        meta={"storyboard_id": storyboard_id}, label=f"{storyboard_id} contact sheet",
    )
    record = {
        "id": storyboard_id,
        "aspect_ratio": aspect_ratio,
        "style": effective_medium,
        "medium_style": effective_medium,
        "theme": theme_obj["id"] if theme_obj else "",
        "character_reference": character_reference or "",
        "created_at": manifest.now_iso(),
        "scenes": record_scenes,
        "contact_sheet": sheet_asset["id"],
    }

    def _store(data: dict) -> None:
        data["storyboards"][storyboard_id] = record

    manifest.update(project_id, _store)
    manifest.add_usage(project_id, images=total)
    return ok(
        "Contact sheet ready. Show it to the user and ask them to pick one label per scene (for example S1-B, S2-A), "
        "then call select_references with those labels.",
        {
            "project_id": project_id,
            "storyboard_id": storyboard_id,
            "theme": record["theme"] or None,
            "medium_style": effective_medium,
            "character_reference": character_reference or None,
            "contact_sheet": _view(sheet_asset),
            "scenes": [
                {
                    "id": s["id"],
                    "title": s["title"],
                    "labels": [v["label"] for v in s["variants"]],
                    "recommended_model": s.get("recommended_model"),
                    **{k: s[k] for k in ("shot_size", "camera_angle", "camera_motion", "shot_type", "scene_lighting") if s.get(k)},
                }
                for s in record_scenes
            ],
            **({"continuity_warnings": continuity_warnings} if continuity_warnings else {}),
            **({"diversity_warnings": diversity_warnings} if diversity_warnings else {}),
        },
        thumbnails=[imaging.thumbnail_jpeg(sheet, 1400, quality=78)],
        links=[_link(sheet_asset, "Storyboard contact sheet")],
    )


def select_references(
    project_id: str,
    storyboard_id: str,
    picks: Any,
    final_size: str = "1920x1080",
    refine: bool = True,
    notes: str = "",
    force: bool = False,
    character_reference: str = "",
) -> CallToolResult:
    data = manifest.get(project_id)
    storyboard = data["storyboards"].get(storyboard_id)
    if not storyboard:
        raise ValueError(f"Storyboard '{storyboard_id}' not found in project {project_id}.")
    labels = [str(p).strip().upper() for p in as_list(picks, "picks")]
    by_label = {v["label"]: (scene, v["asset_id"]) for scene in storyboard["scenes"] for v in scene["variants"]}
    unknown = [l for l in labels if l not in by_label]
    if unknown:
        raise ValueError(f"Unknown labels {unknown}. Valid labels: {sorted(by_label)}")
    width, height = _size(final_size)
    gen_size = _generation_size(width, height)
    effective_char_ref = character_reference or storyboard.get("character_reference") or ""
    char_bytes = manifest.read_asset_bytes(project_id, effective_char_ref)[0] if effective_char_ref else None
    medium_style = storyboard.get("medium_style") or storyboard.get("style", "")

    # Re-calls skip picks that were already finalized (refinements can outlast one tool call).
    done: dict[str, dict] = {}
    for label in labels:
        scene, _ = by_label[label]
        ref_id = data["selections"].get(scene["id"])
        ref = data["assets"].get(ref_id) if ref_id else None
        if not force and ref and ref["label"] == f"{label} final" and ref["meta"].get("width") == width:
            done[label] = ref
    todo = [l for l in labels if l not in done]

    def finalize(label: str) -> dict:
        scene, asset_id = by_label[label]
        draft, _ = manifest.read_asset_bytes(project_id, asset_id)
        if refine:
            ref_inputs = [draft] + ([char_bytes] if char_bytes is not None else [])
            char_note = " Preserve the exact character design, outfit and proportions from the second reference image." if char_bytes is not None else ""
            prompt = (
                f"{_compose_scene_prompt(scene, medium_style)}\n"
                "Recreate this exact composition, framing, layout and lighting as a polished, high-detail final frame. "
                f"Keep it free of logos and gibberish text.{char_note} {notes}"
            ).strip()
            output = images.edit(prompt, ref_inputs, size=gen_size, quality="high", model="final")[0]
        else:
            output = draft
        final = imaging.cover_resize(output, width, height)
        asset = manifest.save_asset(
            project_id, final, "image/png", kind="reference", prefix="ref", folder="references",
            meta={"storyboard_id": storyboard_id, "scene_id": scene["id"], "from_draft": asset_id, "width": width,
                  "height": height, "refined": refine, "prompt": scene["prompt"],
                  "character_reference": effective_char_ref or None,
                  "recommended_model": scene.get("recommended_model")},
            label=f"{label} final",
        )

        def _store(doc: dict) -> None:
            doc["selections"][scene["id"]] = asset["id"]
            for s in doc["storyboards"][storyboard_id]["scenes"]:
                if s["id"] == scene["id"]:
                    s["pick"] = label
            if refine:
                doc["usage"]["images"] = doc["usage"].get("images", 0) + 1

        manifest.update(project_id, _store)
        return asset

    pending: list[str] = []
    if todo:
        pool = ThreadPoolExecutor(max_workers=min(3, len(todo)))
        futures = {pool.submit(finalize, label): label for label in todo}
        finished, not_done = wait(futures, timeout=SELECT_BUDGET_SECONDS)
        pool.shutdown(wait=False)  # stragglers keep running and record their pick when done
        for future in finished:
            done[futures[future]] = future.result()
        pending = [futures[f] for f in not_done]

    ordered = [(label, done[label]) for label in labels if label in done]
    thumbs = [imaging.thumbnail_jpeg(storage.download_bytes(a["path"])[0], 512) for _, a in ordered]
    summary = f"Prepared {len(ordered)} reference frame(s) at {width}x{height}."
    if pending:
        summary += f" Still refining {pending}; call select_references again with the same picks in a minute to collect them."
    summary += " Use the ref-... ids as `image` in start_video (mode=image) and as segments in render_animatic / compose_video."
    return ok(
        summary,
        {"project_id": project_id, "pending": pending,
         "references": [{"label": l, "scene_id": a["meta"]["scene_id"], **_view(a)} for l, a in ordered]},
        thumbnails=thumbs,
    )


def render_animatic(
    project_id: str,
    storyboard_id: str = "",
    scene_durations: Any = None,
    narration_asset: str = "",
    script: str = "",
    captions: bool = True,
    size: str = "1280x720",
    end_card_text: str = "",
    pacing: str = "dynamic",
) -> CallToolResult:
    data = manifest.get(project_id)
    if not data["storyboards"]:
        raise ValueError("No storyboard yet; call visualize_storyboard first.")
    sb = data["storyboards"].get(storyboard_id) if storyboard_id else max(data["storyboards"].values(), key=lambda s: s["created_at"])
    if not sb:
        raise ValueError(f"Storyboard '{storyboard_id}' not found.")
    width, height = _size(size)
    frames = [data["selections"].get(s["id"]) or s["variants"][0]["asset_id"] for s in sb["scenes"]]

    with tempfile.TemporaryDirectory() as tmp:
        tmpdir = Path(tmp)
        narration_track, narration_meta = None, {}
        if narration_asset:
            audio, asset = manifest.read_asset_bytes(project_id, narration_asset)
            narration_path = tmpdir / "narration.audio"
            narration_path.write_bytes(audio)
            narration_meta = (asset or {}).get("meta", {})
            narration_track = compose.AudioTrack(path=narration_path, start=0.3)
            narration_duration = narration_meta.get("duration") or media_ops.probe(narration_path)["duration"]
        durations = [float(d) for d in as_list(scene_durations, "scene_durations")]
        if not durations:
            total = (narration_duration + 0.9) if narration_asset else 2.5 * len(frames)
            if (pacing or "dynamic").lower() == "even":
                durations = [round(total / len(frames) + (0.4 if i < len(frames) - 1 else 0), 2) for i in range(len(frames))]
            else:
                durations = compose.dynamic_durations(len(frames), total, overlap=0.4)
        if len(durations) != len(frames):
            raise ValueError(f"scene_durations needs {len(frames)} values.")

        motions = ["zoom_in", "pan_right", "zoom_out", "pan_left"]
        segments = []
        for i, (asset_id, dur) in enumerate(zip(frames, durations)):
            img, _ = manifest.read_asset_bytes(project_id, asset_id)
            path = tmpdir / f"frame{i}.png"
            path.write_bytes(img)
            segments.append(compose.Segment(kind="image", path=path, duration=dur, motion=motions[i % 4],
                                            transition=0.4 if i < len(frames) - 1 else 0.0))
        _, total = compose.segment_starts(segments)

        overlays = []
        cap_items = []
        if captions and script and narration_track:
            cap_items = compose.caption_items(script, narration_meta.get("segments") or media_ops.speech_segments(narration_track.path), 0.3, total)
            overlays += _caption_overlays(cap_items, width, height, tmpdir)
        if end_card_text:
            png = tmpdir / "endcard.png"
            data, x, y = textcards.render_overlay_cropped(width, height, end_card_text, style="cta", accent_color="#0F6CBD")
            png.write_bytes(data)
            overlays.append(compose.Overlay(path=png, start=max(total - 2.5, 0), end=total, x=x, y=y))

        spec = compose.RenderSpec(width=width, height=height, fps=25, segments=segments, overlays=overlays,
                                  narration=narration_track, crf=23, preset="veryfast")
        out = tmpdir / "animatic.mp4"
        compose.render(spec, out)
        poster = tmpdir / "poster.jpg"
        media_ops.poster(out, poster)
        asset = manifest.save_asset(project_id, out.read_bytes(), "video/mp4", kind="animatic", prefix="anm", folder="animatics",
                                    meta={"storyboard_id": sb["id"], "duration": total, "frames": frames, "width": width, "height": height},
                                    label=f"{sb['id']} animatic")
        poster_bytes = poster.read_bytes()
    return ok(
        f"Animatic ready ({total:.1f}s). Review it with the user before spending on video generation.",
        {"project_id": project_id, "animatic": _view(asset), "frames": frames, "duration": total, "captions": cap_items},
        thumbnails=[imaging.thumbnail_jpeg(poster_bytes, 640)],
        links=[_link(asset, "Animatic preview (MP4)")],
    )


def _is_bottom(position: Any) -> bool:
    """True when an overlay sits where captions go (named 'bottom' or a fraction >= 0.8 of the frame height)."""
    if position == "bottom":
        return True
    try:
        return float(position) >= 0.8
    except (TypeError, ValueError):
        return False


def _caption_overlays(
    items: list[tuple[str, float, float]],
    width: int,
    height: int,
    tmpdir: Path,
    occupied_bottom: list[tuple[float, float]] | None = None,
) -> list[compose.Overlay]:
    """Render captions at the bottom, moving to the top while another overlay occupies the bottom."""
    overlays = []
    for i, (text, start, end) in enumerate(items):
        clash = any(start < b and a < end for a, b in (occupied_bottom or []))
        png = tmpdir / f"caption{i}.png"
        data, x, y = textcards.render_overlay_cropped(width, height, text, style="caption", position="top" if clash else "bottom")
        png.write_bytes(data)
        overlays.append(compose.Overlay(path=png, start=start, end=end, fade=0.12, x=x, y=y))
    return overlays


# ---------------------------------------------------------------------------
# video / B-roll
# ---------------------------------------------------------------------------

def _video_input_url(project_id: str, ref: str, provider: str) -> str:
    """Resolve an asset id or https URL for video generation.

    When calling cloud fal.ai from a local server, localhost media URLs aren't reachable externally,
    so local image assets are sent inline as data URIs (natively supported by fal.ai).
    """
    link = manifest.asset_link(project_id, ref, hours=3)
    if provider == "fal" and storage.is_local_url(link):
        raw, asset = manifest.read_asset_bytes(project_id, ref)
        ct = (asset or {}).get("content_type", "image/png")
        if ct.startswith("image/"):
            return storage.to_data_uri(imaging.to_png(raw, max_edge=2048), "image/png")
        return storage.to_data_uri(raw, ct)
    return link


def start_video(
    project_id: str,
    prompt: str,
    model: str = "ltx-fast",
    mode: str = "text",
    duration: int = 6,
    image: str = "",
    end_image: str = "",
    aspect_ratio: str = "16:9",
    resolution: str = "",
    generate_audio: bool = True,
    sound_design: str = "",
    negative_prompt: str = "",
    camera_motion: str = "",
    references: Any = None,
    label: str = "",
) -> CallToolResult:
    settings = get_settings()
    spec = video.get_model(model)
    manifest.get(project_id)  # validates the project exists
    full_prompt = prompt.strip()
    cam_norm = (camera_motion or "").strip().lower()
    ltx_cam = None
    if cam_norm:
        if cam_norm not in CAMERA_MOTIONS:
            raise ValueError(f"camera_motion '{camera_motion}' must be one of {sorted(CAMERA_MOTIONS)}.")
        if spec.key.startswith("ltx") and cam_norm in _LTX_CAMERA_MAP:
            ltx_cam = _LTX_CAMERA_MAP[cam_norm]
        else:
            readable = cam_norm.replace("_", " ")
            if readable not in full_prompt.lower():
                full_prompt += f"\nCamera motion: smooth {readable}."
    if sound_design and generate_audio:
        full_prompt += f"\nAudio: {sound_design.strip()}"
    image_url = _video_input_url(project_id, image, settings.video_provider) if image else None
    end_url = _video_input_url(project_id, end_image, settings.video_provider) if end_image else None
    refs = []
    for ref in as_list(references, "references"):
        refs.append({"type": ref.get("type", "image"), "url": _video_input_url(project_id, ref["asset"], settings.video_provider)})
    route, payload = video.build_payload(
        spec, settings.video_deployments[spec.key], full_prompt, int(duration), mode,
        resolution=resolution or None, aspect_ratio=aspect_ratio or None, generate_audio=generate_audio,
        image_url=image_url, end_image_url=end_url, negative_prompt=negative_prompt or None,
        camera_motion=ltx_cam, references=refs or None,
    )
    used = manifest.reserve_daily_video_seconds(int(duration), settings.max_video_seconds_per_day)
    try:
        submitted = video.submit(spec, route, payload)
    except Exception:
        manifest.reserve_daily_video_seconds(-int(duration), settings.max_video_seconds_per_day)
        raise
    job_id = manifest.new_id("job")
    job = {
        "id": job_id, "model": spec.key, "deployment": settings.video_deployments[spec.key], "route": route,
        **submitted, "status": "IN_QUEUE", "mode": mode, "prompt": prompt, "sound_design": sound_design,
        "duration": int(duration), "image": image, "end_image": end_image, "aspect_ratio": aspect_ratio,
        "generate_audio": generate_audio, "label": label, "created_at": manifest.now_iso(),
    }

    def _store(doc: dict) -> None:
        doc["jobs"][job_id] = job

    manifest.update(project_id, _store)
    return ok(
        f"Started {spec.key} {mode}-to-video job {job_id} ({duration}s). Call get_video(project_id, job_id, wait_seconds=120) "
        "to collect it; generation usually takes 1-5 minutes.",
        {"project_id": project_id, "job_id": job_id, "model": spec.key, "status": "IN_QUEUE", "daily_video_seconds_used": used,
         "daily_video_seconds_limit": settings.max_video_seconds_per_day},
    )


def get_video(project_id: str, job_id: str, wait_seconds: int = 60) -> CallToolResult:
    data = manifest.get(project_id)
    job = data["jobs"].get(job_id)
    if not job:
        raise ValueError(f"Job '{job_id}' not found in project {project_id}.")
    if job.get("asset_id"):
        return _video_done(project_id, job, data)

    deadline = time.monotonic() + max(0, min(int(wait_seconds), MAX_WAIT_SECONDS))
    while True:
        status = video.status(job)
        state = str(status.get("status", "UNKNOWN")).upper()
        if state == "COMPLETED":
            break
        if state in video.TERMINAL_FAILURES:
            _set_job(project_id, job_id, status=state, error=str(status)[:500])
            raise RuntimeError(f"Video job {job_id} ended with {state}: {str(status)[:300]}")
        if time.monotonic() >= deadline:
            _set_job(project_id, job_id, status=state)
            return ok(
                f"Job {job_id} is {state}. Call get_video again (wait_seconds up to {MAX_WAIT_SECONDS}).",
                {"project_id": project_id, "job_id": job_id, "status": state, "queue_position": status.get("queue_position")},
            )
        time.sleep(5)

    result = video.result(job)
    url = (result.get("video") or {}).get("url")
    if not url:
        raise RuntimeError(f"Completed job has no video URL: {str(result)[:300]}")
    clip = video.download(url)

    with tempfile.TemporaryDirectory() as tmp:
        clip_path = Path(tmp) / "clip.mp4"
        clip_path.write_bytes(clip)
        info = media_ops.probe(clip_path)
        lead_in_s = media_ops.detect_static_lead_in(clip_path)
        poster_path = Path(tmp) / "poster.jpg"
        media_ops.poster(clip_path, poster_path)
        stem_path = Path(tmp) / "stem.wav"
        has_stem = media_ops.extract_audio(clip_path, stem_path)
        label = job.get("label") or job_id
        meta = {"job_id": job_id, "model": job["model"], "prompt": job["prompt"], "sound_design": job.get("sound_design"),
                "duration": round(info["duration"], 3), "width": info["width"], "height": info["height"],
                "fps": info.get("fps", 0.0), "has_audio": info["has_audio"], "static_lead_in_s": lead_in_s}
        clip_asset = manifest.save_asset(project_id, clip, "video/mp4", kind="video", prefix="vid", folder="videos", meta=meta, label=label)
        poster_asset = manifest.save_asset(project_id, poster_path.read_bytes(), "image/jpeg", kind="poster", prefix="pst",
                                           folder="posters", meta={"video": clip_asset["id"]}, label=f"{label} poster")
        stem_asset = None
        if has_stem:
            stem_asset = manifest.save_asset(project_id, stem_path.read_bytes(), "audio/wav", kind="audio_stem", prefix="stm",
                                             folder="audio", meta={"video": clip_asset["id"], "duration": meta["duration"]},
                                             label=f"{label} native audio")
    _set_job(project_id, job_id, status="COMPLETED", asset_id=clip_asset["id"], poster_id=poster_asset["id"],
             stem_id=stem_asset["id"] if stem_asset else None, actual_duration=meta["duration"])
    manifest.add_usage(project_id, video_seconds=meta["duration"])
    return _video_done(project_id, manifest.get(project_id)["jobs"][job_id], manifest.get(project_id))


def _set_job(project_id: str, job_id: str, **fields: Any) -> None:
    def _store(doc: dict) -> None:
        doc["jobs"][job_id].update({k: v for k, v in fields.items()})

    manifest.update(project_id, _store)


def _video_done(project_id: str, job: dict, data: dict) -> CallToolResult:
    clip = manifest.find_asset(data, job["asset_id"])
    poster = manifest.find_asset(data, job["poster_id"])
    stem = manifest.find_asset(data, job["stem_id"]) if job.get("stem_id") else None
    poster_bytes, _ = storage.download_bytes(poster["path"])
    links = [_link(clip, "Generated clip (MP4)")] + ([_link(stem, "Native audio / SFX stem (WAV)")] if stem else [])
    return ok(
        f"Clip ready: {clip['id']} ({clip['meta'].get('duration')}s, audio={clip['meta'].get('has_audio')}). "
        "Use the clip id as a compose_video segment; its native audio becomes the SFX bed.",
        {"project_id": project_id, "job_id": job["id"], "status": "COMPLETED", "video": _view(clip),
         "audio_stem": _view(stem) if stem else None, "poster": _view(poster, link=False)},
        thumbnails=[imaging.thumbnail_jpeg(poster_bytes, 640)],
        links=links,
    )


def _enqueue_video_job(payload: dict[str, Any]) -> bool:
    """Enqueue a video job payload into Azure Storage Queue `video-jobs` when available. Returns False locally."""
    import os

    queue_uri = os.environ.get("AzureWebJobsStorage__queueServiceUri")
    if not queue_uri or get_settings().storage_backend != "azure":
        return False
    try:
        from azure.storage.queue import QueueClient
    except ImportError:
        return False
    from .auth import get_credential

    client = QueueClient(account_url=queue_uri, queue_name="video-jobs", credential=get_credential())
    try:
        client.create_queue()
    except Exception:  # noqa: BLE001
        pass
    client.send_message(json.dumps(payload))
    return True


def start_video_batch(
    project_id: str,
    jobs: Any,
    max_concurrency: int = 2,
    wait_for_completion: bool = True,
    wait_seconds: int = 120,
    max_retries: int = 3,
    use_queue: bool = False,
) -> CallToolResult:
    """Submit a batch of 1-12 video jobs with bounded concurrency and exponential backoff on rate limits.

    In Azure with `use_queue=True`, dispatches jobs to the `video-jobs` Storage Queue worker.
    Otherwise submits concurrently (up to `max_concurrency`, 1-4) and optionally waits for completion.
    """
    job_specs = as_list(jobs, "jobs")
    if not 1 <= len(job_specs) <= 12:
        raise ValueError("Provide 1-12 job objects in `jobs`.")
    manifest.get(project_id)
    workers = max(1, min(int(max_concurrency or 2), 4))
    retries = max(1, min(int(max_retries or 3), 5))
    batch_id = manifest.new_id("bat")

    if use_queue:
        queued = []
        for idx, spec in enumerate(job_specs):
            msg = {"batch_id": batch_id, "index": idx, "project_id": project_id, "spec": spec}
            if not _enqueue_video_job(msg):
                raise ValueError("Azure Storage Queue is not configured; omit use_queue=True for inline batch execution.")
            queued.append({"index": idx, "label": spec.get("label") or f"shot-{idx + 1}", "status": "QUEUED"})
        return ok(
            f"Enqueued {len(queued)} video job(s) to Azure Storage Queue (batch {batch_id}). Call get_project to check progress.",
            {"project_id": project_id, "batch_id": batch_id, "mode": "queue", "jobs": queued},
        )

    def _submit_one(index_spec: tuple[int, dict[str, Any]]) -> dict[str, Any]:
        idx, spec = index_spec
        label = str(spec.get("label") or f"shot-{idx + 1}")
        last_err = ""
        for attempt in range(retries):
            try:
                res = start_video(
                    project_id,
                    prompt=spec["prompt"],
                    model=spec.get("model") or "ltx-fast",
                    mode=spec.get("mode") or ("image" if spec.get("image") else "text"),
                    duration=int(spec.get("duration") or 6),
                    image=spec.get("image") or "",
                    end_image=spec.get("end_image") or "",
                    aspect_ratio=spec.get("aspect_ratio") or "16:9",
                    resolution=spec.get("resolution") or "",
                    generate_audio=spec.get("generate_audio", True) is not False,
                    sound_design=spec.get("sound_design") or "",
                    negative_prompt=spec.get("negative_prompt") or "",
                    camera_motion=spec.get("camera_motion") or "",
                    references=spec.get("references"),
                    label=label,
                )
                return {"index": idx, "label": label, "job_id": res.structured_content["job_id"], "status": "IN_QUEUE"}
            except foundry_http.FoundryError as exc:
                last_err = str(exc)
                if exc.status in (429, 500, 502, 503, 504) and attempt < retries - 1:
                    time.sleep(min(30.0, 2.0 ** (attempt + 1)))
                    continue
                return {"index": idx, "label": label, "status": "FAILED", "error": last_err}
            except Exception as exc:  # noqa: BLE001
                return {"index": idx, "label": label, "status": "FAILED", "error": str(exc)}
        return {"index": idx, "label": label, "status": "FAILED", "error": last_err}

    with ThreadPoolExecutor(max_workers=workers) as pool:
        submitted = list(pool.map(_submit_one, enumerate(job_specs)))

    if wait_for_completion:
        deadline = time.monotonic() + max(0, min(int(wait_seconds or 120), MAX_WAIT_SECONDS))
        for item in submitted:
            if item.get("status") == "FAILED" or not item.get("job_id"):
                continue
            rem = max(0, int(deadline - time.monotonic()))
            try:
                polled = get_video(project_id, item["job_id"], wait_seconds=rem)
                sc = polled.structured_content
                item["status"] = sc.get("status", item["status"])
                if sc.get("video"):
                    item["video"] = sc["video"]
                    item["audio_stem"] = sc.get("audio_stem")
            except Exception as exc:  # noqa: BLE001
                item["status"] = "FAILED"
                item["error"] = str(exc)

    completed = [j for j in submitted if j["status"] == "COMPLETED"]
    failed = [j for j in submitted if j["status"] == "FAILED"]
    pending = [j for j in submitted if j["status"] not in ("COMPLETED", "FAILED")]

    def _store_batch(doc: dict[str, Any]) -> None:
        doc.setdefault("batches", {})[batch_id] = {
            "id": batch_id,
            "created_at": manifest.now_iso(),
            "jobs": [{"index": j["index"], "label": j["label"], "job_id": j.get("job_id"), "status": j["status"]} for j in submitted],
        }

    manifest.update(project_id, _store_batch)
    return ok(
        f"Batch {batch_id}: {len(completed)} completed, {len(pending)} pending, {len(failed)} failed (concurrency={workers}).",
        {
            "project_id": project_id,
            "batch_id": batch_id,
            "mode": "inline",
            "completed": len(completed),
            "pending": len(pending),
            "failed": len(failed),
            "jobs": submitted,
        },
    )


def qa_check(
    project_id: str,
    asset_ids: Any,
    vision_check: bool = False,
) -> CallToolResult:
    """Run automated QA gate (frozen lead-in detection, mid-clip freezes, black frames, audio silence) on video assets.

    Optionally extracts keyframe strips for vision-model artifact inspection when `vision_check=True` and a
    vision provider key (`OPENAI_API_KEY` or `GEMINI_API_KEY`) is configured.
    """
    ids = [str(a).strip() for a in as_list(asset_ids, "asset_ids") if str(a).strip()]
    if not ids:
        raise ValueError("Provide at least one video asset_id in `asset_ids`.")
    reports = []
    with tempfile.TemporaryDirectory() as tmp:
        tmpdir = Path(tmp)
        for idx, asset_id in enumerate(ids):
            raw, asset = manifest.read_asset_bytes(project_id, asset_id)
            path = tmpdir / f"qa_{idx}.mp4"
            path.write_bytes(raw)
            report = media_ops.analyze_clip_qa(path)
            entry: dict[str, Any] = {
                "asset_id": asset_id,
                "label": (asset or {}).get("label"),
                **report,
            }
            if vision_check:
                entry["vision_qc"] = _optional_vision_qc(path, tmpdir / f"qa_{idx}_frame.jpg")
            reports.append(entry)
    all_passed = all(r["passed"] for r in reports)
    failed_count = sum(1 for r in reports if not r["passed"])
    return ok(
        f"QA check complete: {len(reports) - failed_count}/{len(reports)} passed.",
        {"project_id": project_id, "all_passed": all_passed, "reports": reports},
    )


def _optional_vision_qc(video_path: Path, frame_path: Path) -> dict[str, Any]:
    """Optional vision-model artifact check on a mid-clip frame when an OpenAI or Gemini API key is configured."""
    import base64
    import requests

    settings = get_settings()
    if settings.image_provider == "mock" or (not settings.openai_api_key and not settings.gemini_api_key):
        return {"status": "skipped", "reason": "No vision API key (OPENAI_API_KEY or GEMINI_API_KEY) configured."}
    media_ops.poster(video_path, frame_path)
    b64 = base64.b64encode(frame_path.read_bytes()).decode()
    prompt = (
        "Inspect this video frame for visual glitches: garbled text, unintended logos, distorted hands/faces, "
        "or heavy compression artifacts. Reply briefly with PASS or WARN followed by one concise sentence."
    )
    try:
        if settings.openai_api_key:
            resp = requests.post(
                "https://api.openai.com/v1/chat/completions",
                headers={"Authorization": f"Bearer {settings.openai_api_key}"},
                json={
                    "model": "gpt-4o-mini",
                    "max_tokens": 120,
                    "messages": [{
                        "role": "user",
                        "content": [
                            {"type": "text", "text": prompt},
                            {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}},
                        ],
                    }],
                },
                timeout=45,
            )
            if resp.status_code < 400:
                text = resp.json()["choices"][0]["message"]["content"].strip()
                return {"status": "checked", "provider": "openai", "verdict": text}
        if settings.gemini_api_key:
            resp = requests.post(
                "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent",
                headers={"x-goog-api-key": settings.gemini_api_key},
                json={
                    "contents": [{
                        "parts": [
                            {"text": prompt},
                            {"inlineData": {"mimeType": "image/jpeg", "data": b64}},
                        ]
                    }]
                },
                timeout=45,
            )
            if resp.status_code < 400:
                text = resp.json()["candidates"][0]["content"]["parts"][0]["text"].strip()
                return {"status": "checked", "provider": "gemini", "verdict": text}
    except Exception as exc:  # noqa: BLE001
        return {"status": "error", "reason": str(exc)[:200]}
    return {"status": "skipped", "reason": "Vision QC call returned non-200 status."}


# ---------------------------------------------------------------------------
# audio
# ---------------------------------------------------------------------------

def synthesize_speech(
    project_id: str,
    text: str = "",
    ssml: str = "",
    voice: str = "",
    style: str = "",
    rate_percent: int = 0,
    target_seconds: float = 0.0,
    audio_format: str = "mp3",
    label: str = "",
) -> CallToolResult:
    if not text and not ssml:
        raise ValueError("Provide text or ssml.")
    if audio_format not in speech.OUTPUT_FORMATS:
        raise ValueError("audio_format must be mp3 or wav.")
    voice = voice or get_settings().default_voice
    rate = int(rate_percent)
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / f"narration.{audio_format}"
        for _ in range(3):
            if ssml:
                audio, content_type = speech.synthesize_ssml(ssml, audio_format)
            else:
                audio, content_type = speech.synthesize_text(text, voice, style or None, rate, audio_format)
            path.write_bytes(audio)
            duration = media_ops.probe(path)["duration"]
            if ssml or not target_seconds or duration <= target_seconds + 0.05 or rate >= 35:
                break
            rate = speech.fit_rate(rate, duration, target_seconds)
        segments = media_ops.speech_segments(path)
    asset = manifest.save_asset(
        project_id, audio, content_type, kind="narration", prefix="aud", folder="audio",
        meta={"voice": voice, "style": style, "rate_percent": rate, "text": text, "duration": round(duration, 3),
              "segments": segments, "ssml": bool(ssml)},
        label=label or "narration",
    )
    manifest.add_usage(project_id, tts_characters=len(text or ssml))
    fit = ""
    if target_seconds and duration > target_seconds + 0.05:
        fit = f" Still {duration - target_seconds:.1f}s over target; shorten the script."
    return ok(
        f"Narration ready: {asset['id']} ({duration:.2f}s, voice {voice}, rate {rate:+d}%).{fit}",
        {"project_id": project_id, "narration": _view(asset), "duration": round(duration, 3), "rate_percent": rate,
         "voice": voice, "speech_segments": segments},
        links=[_link(asset, "Narration audio")],
    )


def list_voices(locale: str = "en-US", contains: str = "", limit: int = 40) -> CallToolResult:
    voices = speech.list_voices(locale or None, contains or None, max(1, min(int(limit), 200)))
    mai_hint = "MAI-Voice-2.1 voices use names like 'en-US-Harper:MAI-Voice-2.1' (preview) and may not appear in this list."
    return ok(f"{len(voices)} voice(s) for {locale or 'all locales'}. {mai_hint}", {"voices": voices, "default_voice": get_settings().default_voice})


# ---------------------------------------------------------------------------
# final compose
# ---------------------------------------------------------------------------

def _read_audio_input(project_id: str, ref: str) -> tuple[bytes, dict[str, Any] | None]:
    """Read an audio asset id, https URL, or (in local mode) a local file path for user-supplied music."""
    if get_settings().storage_backend == "local":
        candidate = Path(ref).expanduser()
        if candidate.is_file():
            return candidate.read_bytes(), None
    return manifest.read_asset_bytes(project_id, ref)


def compose_video(project_id: str, timeline: Any, label: str = "final") -> CallToolResult:
    tl = parse_json_arg(timeline, "timeline")
    if not isinstance(tl, dict):
        raise ValueError("timeline must be an object; see the media://catalog resource for the schema.")
    width, height = _size(tl.get("size", "1920x1080"))
    fps = int(tl.get("fps", 24))
    if fps not in (24, 25, 30):
        raise ValueError("fps must be 24, 25 or 30.")
    draft = tl.get("quality") == "draft"
    auto_trim_default = bool(tl.get("auto_trim_lead_in", True))
    seg_specs = tl.get("segments") or []
    if not seg_specs:
        raise ValueError("timeline.segments is required.")

    with tempfile.TemporaryDirectory() as tmp:
        tmpdir = Path(tmp)
        segments: list[compose.Segment] = []
        auto_trimmed: dict[int, float] = {}
        for i, seg in enumerate(seg_specs):
            raw_kind = str(seg.get("kind") or "").strip().lower()
            if raw_kind == "motion_card" or (not seg.get("asset") and seg.get("card")):
                card = seg.get("card") or seg
                card_png = textcards.render_motion_card(
                    width,
                    height,
                    headline=str(card.get("headline") or card.get("text") or ""),
                    subtitle=str(card.get("subtitle") or ""),
                    items=card.get("items") or card.get("bullets"),
                    card_style=str(card.get("card_style") or card.get("style") or "title_card"),
                    bg_color=str(card.get("bg_color") or "#0B1220"),
                    accent_color=str(card.get("accent_color") or "#0F6CBD"),
                    text_color=str(card.get("text_color") or "#FFFFFF"),
                )
                path = tmpdir / f"seg{i}_card.png"
                path.write_bytes(card_png)
                segments.append(compose.Segment(
                    kind="image",
                    path=path,
                    duration=float(seg["duration"]),
                    motion=seg.get("motion", "zoom_in"),
                    transition=float(seg.get("transition", 0)),
                    transition_type=str(seg.get("transition_type", "fade") or "fade"),
                    keep_audio=False,
                    has_audio=False,
                ))
                continue

            payload, asset = manifest.read_asset_bytes(project_id, seg["asset"])
            content_type = (asset or {}).get("content_type", "")
            ref = str(seg["asset"]).lower()
            looks_video = content_type.startswith("video") or ref.startswith(("vid-", "anm-", "fin-")) or ".mp4" in ref or ".mov" in ref
            kind = raw_kind or ("video" if looks_video else "image")
            path = tmpdir / f"seg{i}.{'mp4' if kind == 'video' else 'png'}"
            path.write_bytes(payload)
            clip_info = media_ops.probe(path) if kind == "video" else {"has_audio": False, "duration": 0.0}
            has_audio = bool(clip_info["has_audio"])
            trim_start = float(seg.get("trim_start", 0))
            seg_duration = float(seg["duration"])
            speed = float(seg.get("speed", 1.0))

            # Auto-trim static I2V lead-in frames when trim_start wasn't set explicitly
            seg_auto_trim = seg.get("auto_trim_lead_in", auto_trim_default)
            if kind == "video" and seg_auto_trim and "trim_start" not in seg and trim_start == 0.0:
                cached = (asset or {}).get("meta", {}).get("static_lead_in_s")
                detected = float(cached) if cached is not None else media_ops.detect_static_lead_in(path)
                max_safe = max(0.0, float(clip_info["duration"]) - seg_duration * max(speed, 1.0))
                if detected > 0.0 and max_safe > 0.05:
                    trim_start = round(min(detected, max_safe), 3)
                    auto_trimmed[i] = trim_start

            segments.append(compose.Segment(
                kind=kind,
                path=path,
                duration=seg_duration,
                trim_start=trim_start,
                motion=seg.get("motion", "zoom_in" if kind == "image" else "none"),
                transition=float(seg.get("transition", 0)),
                transition_type=str(seg.get("transition_type", "fade") or "fade"),
                keep_audio=bool(seg.get("keep_audio", True)),
                audio_gain_db=float(seg.get("audio_gain_db", 0)),
                has_audio=has_audio,
                speed=speed,
                speed_ramp=str(seg.get("speed_ramp", "none") or "none"),
                audio_lead_in=float(seg.get("audio_lead_in", 0)),
                audio_tail_out=float(seg.get("audio_tail_out", 0)),
            ))

        # Optional music bed with server-side beat detection and optional beat-snapped cuts
        tracks: list[compose.AudioTrack] = []
        music_analysis: dict[str, Any] | None = None
        music = tl.get("music")
        if music:
            m_bytes, _ = _read_audio_input(project_id, music["asset"])
            m_path = tmpdir / "music_bed.audio"
            m_path.write_bytes(m_bytes)
            m_trim = float(music.get("trim_start", 0))
            if bool(music.get("align_cuts_to_beats", False)):
                beat_info = media_ops.detect_beats(m_path, trim_start=m_trim)
                snapped = compose.snap_segments_to_beats(
                    [s.duration for s in segments],
                    [s.transition for s in segments],
                    beat_info.get("beats") or [],
                )
                for seg_obj, new_dur in zip(segments, snapped):
                    seg_obj.duration = new_dur
                aligned_starts, _ = compose.segment_starts(segments)
                music_analysis = {
                    "bpm": beat_info["bpm"],
                    "beat_interval_s": beat_info["beat_interval_s"],
                    "bar_interval_s": beat_info["bar_interval_s"],
                    "aligned_starts": aligned_starts,
                }
            _, total_for_music = compose.segment_starts(segments)
            tracks.append(compose.AudioTrack(
                path=m_path,
                start=float(music.get("start", 0)),
                gain_db=float(music.get("gain_db", -16)),
                duck=bool(music.get("duck", True)),
                fade_in=float(music.get("fade_in", 0.4)),
                fade_out=float(music.get("fade_out", 1.2)),
                trim_start=m_trim,
                duration=float(music["duration"]) if music.get("duration") else total_for_music,
            ))

        starts, total = compose.segment_starts(segments)
        if total > 180:
            raise ValueError("Timelines are limited to 180 seconds.")

        overlays: list[compose.Overlay] = []
        occupied_bottom: list[tuple[float, float]] = []
        for j, ov in enumerate(tl.get("overlays") or []):
            style = ov.get("style", "title")
            position = ov.get("position") or textcards.STYLES.get(style, textcards.STYLES["title"])[2]
            start, end = float(ov.get("start", 0)), float(ov.get("end", total))
            if _is_bottom(position):
                occupied_bottom.append((start, end))
            png = tmpdir / f"overlay{j}.png"
            data, x, y = textcards.render_overlay_cropped(
                width, height, ov["text"], style=style, position=position,
                color=ov.get("color", "#FFFFFF"), accent_color=ov.get("accent_color"), scale=float(ov.get("scale", 1.0)),
                align=ov.get("align", "center"),
            )
            png.write_bytes(data)
            overlays.append(compose.Overlay(path=png, start=start, end=end, fade=float(ov.get("fade", 0.25)), x=x, y=y))

        narration, cap_items = None, []
        narr = tl.get("narration")
        if narr:
            audio, asset = manifest.read_asset_bytes(project_id, narr["asset"])
            narr_path = tmpdir / "narration.audio"
            narr_path.write_bytes(audio)
            start = float(narr.get("start", 0.3))
            narration = compose.AudioTrack(path=narr_path, start=start, gain_db=float(narr.get("gain_db", 0)))
            script = narr.get("script") or (asset or {}).get("meta", {}).get("text", "")
            if narr.get("captions", True) and script:
                segs = (asset or {}).get("meta", {}).get("segments") or media_ops.speech_segments(narr_path)
                cap_items = compose.caption_items(script, segs, start, total)
                overlays += _caption_overlays(cap_items, width, height, tmpdir, occupied_bottom)

        for k, tr in enumerate(tl.get("audio_tracks") or []):
            audio, _ = _read_audio_input(project_id, tr["asset"])
            tr_path = tmpdir / f"track{k}.audio"
            tr_path.write_bytes(audio)
            tracks.append(compose.AudioTrack(
                path=tr_path, start=float(tr.get("start", 0)), gain_db=float(tr.get("gain_db", -12)),
                duck=bool(tr.get("duck", True)), fade_in=float(tr.get("fade_in", 0)),
                fade_out=float(tr.get("fade_out", 0.3)), trim_start=float(tr.get("trim_start", 0)),
                duration=float(tr["duration"]) if tr.get("duration") else None,
            ))

        spec = compose.RenderSpec(
            width=width, height=height, fps=fps, segments=segments, overlays=overlays, narration=narration, tracks=tracks,
            sfx_gain_db=float(tl.get("sfx_gain_db", -8)), duck=bool(tl.get("duck", True)),
            loudness_lufs=float(tl.get("loudness_lufs", -14)), crf=23 if draft else 18, preset="veryfast" if draft else "medium",
            j_cut_seconds=float(tl.get("j_cut_seconds", 0.0)),
            transition_sfx=bool(tl.get("transition_sfx", False)),
            transition_sfx_gain_db=float(tl.get("transition_sfx_gain_db", -18.0)),
        )
        out = tmpdir / "final.mp4"
        compose.render(spec, out)
        info = media_ops.probe(out)
        poster_path = tmpdir / "poster.jpg"
        media_ops.poster(out, poster_path, at=max(info["duration"] - 1.0, 0))
        final_asset = manifest.save_asset(project_id, out.read_bytes(), "video/mp4", kind="final", prefix="fin", folder="finals",
                                          meta={"duration": round(info["duration"], 3), "width": info["width"], "height": info["height"],
                                                "fps": fps, "has_audio": info["has_audio"], "timeline": tl}, label=label)
        poster_bytes = poster_path.read_bytes()
        srt_asset = None
        if cap_items:
            srt_asset = manifest.save_asset(project_id, compose.to_srt(cap_items).encode(), "application/x-subrip", kind="captions",
                                            prefix="srt", folder="finals", meta={"video": final_asset["id"]}, label=f"{label} captions")
    links = [_link(final_asset, "Final video (MP4)")] + ([_link(srt_asset, "Captions (SRT)")] if srt_asset else [])
    return ok(
        f"Rendered {final_asset['id']}: {info['duration']:.2f}s at {info['width']}x{info['height']} ({fps}fps), loudness target "
        f"{spec.loudness_lufs} LUFS.",
        {
            "project_id": project_id,
            "final": _view(final_asset),
            "captions": _view(srt_asset) if srt_asset else None,
            "duration": round(info["duration"], 3),
            "fps": fps,
            "segment_starts": starts,
            "caption_items": cap_items,
            **({"auto_trimmed_lead_ins": auto_trimmed} if auto_trimmed else {}),
            **({"music_analysis": music_analysis} if music_analysis else {}),
        },
        thumbnails=[imaging.thumbnail_jpeg(poster_bytes, 640)],
        links=links,
    )


def guide_markdown(subject: str = "your subject", url: str = "(your call-to-action URL)", duration: str = "10",
                   audience: str = "developers", aspect: str = "16:9") -> str:
    text = (Path(__file__).parent / "guide.md").read_text(encoding="utf-8")
    return (text.replace("{{subject}}", subject).replace("{{url}}", url).replace("{{duration}}", str(duration))
            .replace("{{audience}}", audience).replace("{{aspect}}", aspect))


def get_guide() -> CallToolResult:
    """Workflow guide plus the model catalog and compose_video timeline schema (for tool-only MCP clients)."""
    return ok(guide_markdown(), catalog())


def catalog() -> dict[str, Any]:
    settings = get_settings()
    return {
        "providers": settings.provider_summary(),
        "images": {
            "provider": settings.image_provider,
            "final": {"deployment": images.resolve_deployment("final"), "sizes": "WxH, multiples of 16, up to 3840, 0.65-8.3 MP",
                      "quality": ["low", "medium", "high"]},
            "draft": {"deployment": images.resolve_deployment("draft"), "use": "visualize_storyboard drafts",
                      "quality": ["low", "medium", "high", "xhigh", "max", "auto"]},
        },
        "video": video.describe_models(),
        "audio": {"provider": settings.speech_provider, "default_voice": settings.default_voice, "formats": list(speech.OUTPUT_FORMATS),
                  "sound_effects": "Native synchronized audio from kling-v3-pro / ltx-* clips; no standalone SFX or music model exists in Foundry."},
        "limits": {"max_video_seconds_per_day": settings.max_video_seconds_per_day, "max_timeline_seconds": 180,
                   "get_video_max_wait_seconds": MAX_WAIT_SECONDS},
        "themes": [{"id": t["id"], "name": t["name"], "recommended_transitions": t["recommended_transitions"]} for t in themes.list_themes()],
        "framing_options": {"shot_sizes": list(themes.SHOT_SIZES), "camera_angles": list(themes.CAMERA_ANGLES), "camera_motions": sorted(CAMERA_MOTIONS)},
        "shot_type_routing": themes.SHOT_TYPE_ROUTING,
        "timeline_schema": {
            "size": "1920x1080", "fps": 24, "quality": "final|draft",
            "auto_trim_lead_in": True,
            "j_cut_seconds": 0.35,
            "transition_sfx": False,
            "transition_sfx_gain_db": -18.0,
            "segments": [{
                "kind": "video|image|motion_card (optional; motion_card renders deterministic title_card/callout/map for $0)",
                "asset": "vid-xxxxxxxx | ref-xxxxxxxx | https://... (omit for motion_card)", "duration": 3.0, "trim_start": 0.0,
                "card": {"card_style": "title_card|callout|map", "headline": "One Week, Six Cities", "subtitle": "Southeast Asia",
                         "items": ["Singapore", "Bangkok", "Jakarta"], "bg_color": "#0B1220", "accent_color": "#0F6CBD"},
                "auto_trim_lead_in": True,
                "motion": "none|zoom_in|zoom_out|pan_left|pan_right (images)",
                "transition": 0.35,
                "transition_type": "fade|dissolve|wipeleft|wiperight|slideleft|slideright|whip_left|whip_right|smoothleft|smoothright|zoomin|fadeblack",
                "speed": 1.0,
                "speed_ramp": "none|ramp_in|ramp_out|ease",
                "keep_audio": True, "audio_gain_db": 0,
                "audio_lead_in": 0.35, "audio_tail_out": 0.0,
            }],
            "overlays": [{"text": "Build AI agents", "style": "title|subtitle|cta|url|caption|label", "start": 7.0, "end": 10.0,
                          "position": "top|center|lower_third|bottom or a 0-1 fraction of frame height (e.g. 0.22)",
                          "align": "center|left|right", "color": "#FFFFFF", "accent_color": "#0F6CBD", "scale": 1.0}],
            "narration": {"asset": "aud-xxxxxxxx", "start": 0.3, "gain_db": 0, "captions": True, "script": "optional override"},
            "music": {"asset": "stm-xxxxxxxx | https://licensed-music.mp3 | /local/path.mp3", "gain_db": -16, "duck": True,
                      "fade_in": 0.4, "fade_out": 1.2, "trim_start": 0.0, "align_cuts_to_beats": True},
            "audio_tracks": [{"asset": "stm-xxxxxxxx | https://licensed-music.mp3", "start": 6.4, "trim_start": 3.3,
                              "duration": 0.7, "gain_db": -6, "duck": True, "fade_in": 0.05, "fade_out": 0.3,
                              "note": "reuse any SFX stem section as a hit or ambience bed"}],
            "sfx_gain_db": -8, "duck": True, "loudness_lufs": -14,
        },
        "content_rules": [
            "No real people, celebrities or brand logos in prompts; keep exact text (titles, URLs) in compose overlays.",
            "Visualize first (drafts + animatic) and get the user's pick before generating video.",
        ],
    }
