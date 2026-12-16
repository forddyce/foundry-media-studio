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

from . import compose, contact_sheet, images, imaging, manifest, media_ops, speech, storage, textcards, video
from .config import get_settings
from .results import ok

log = logging.getLogger("media_mcp")

DRAFT_SIZES = {"16:9": "1280x720", "9:16": "720x1280", "1:1": "1024x1024"}
LINK_HOURS = 24
MAX_WAIT_SECONDS = 150
SELECT_BUDGET_SECONDS = 160
LETTERS = "ABCDEFGH"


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
) -> CallToolResult:
    scene_list = as_list(scenes, "scenes")
    if not 1 <= len(scene_list) <= 6:
        raise ValueError("Provide 1-6 scenes, each {id, title, prompt}.")
    variants = max(1, min(int(variants), 4))
    if aspect_ratio not in DRAFT_SIZES:
        raise ValueError(f"aspect_ratio must be one of {list(DRAFT_SIZES)}.")
    size = DRAFT_SIZES[aspect_ratio]
    storyboard_id = manifest.new_id("sb")

    normalized = []
    for i, scene in enumerate(scene_list):
        if isinstance(scene, str):
            scene = {"prompt": scene}
        if not scene.get("prompt"):
            raise ValueError("Every scene needs a prompt.")
        normalized.append({"id": str(scene.get("id") or f"s{i + 1}"), "title": scene.get("title") or f"Scene {i + 1}", "prompt": scene["prompt"]})

    def run_scene(index_scene: tuple[int, dict]) -> list[tuple[str, dict, bytes]]:
        index, scene = index_scene
        full_prompt = f"{scene['prompt']}\nVisual style: {style}" if style else scene["prompt"]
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
    record = {"id": storyboard_id, "aspect_ratio": aspect_ratio, "style": style, "created_at": manifest.now_iso(),
              "scenes": record_scenes, "contact_sheet": sheet_asset["id"]}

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
            "contact_sheet": _view(sheet_asset),
            "scenes": [{"id": s["id"], "title": s["title"], "labels": [v["label"] for v in s["variants"]]} for s in record_scenes],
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
            prompt = (
                f"{scene['prompt']}\nVisual style: {storyboard.get('style', '')}\n"
                "Recreate this exact composition, framing, layout and color palette as a polished, high-detail final frame. "
                f"Keep it free of logos and gibberish text. {notes}"
            ).strip()
            output = images.edit(prompt, [draft], size=gen_size, quality="high", model="final")[0]
        else:
            output = draft
        final = imaging.cover_resize(output, width, height)
        asset = manifest.save_asset(
            project_id, final, "image/png", kind="reference", prefix="ref", folder="references",
            meta={"storyboard_id": storyboard_id, "scene_id": scene["id"], "from_draft": asset_id, "width": width,
                  "height": height, "refined": refine, "prompt": scene["prompt"]},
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
            durations = [round(total / len(frames) + (0.4 if i < len(frames) - 1 else 0), 2) for i in range(len(frames))]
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
    if sound_design and generate_audio:
        full_prompt += f"\nAudio: {sound_design.strip()}"
    image_url = manifest.asset_link(project_id, image, hours=3) if image else None
    end_url = manifest.asset_link(project_id, end_image, hours=3) if end_image else None
    refs = []
    for ref in as_list(references, "references"):
        refs.append({"type": ref.get("type", "image"), "url": manifest.asset_link(project_id, ref["asset"], hours=3)})
    route, payload = video.build_payload(
        spec, settings.video_deployments[spec.key], full_prompt, int(duration), mode,
        resolution=resolution or None, aspect_ratio=aspect_ratio or None, generate_audio=generate_audio,
        image_url=image_url, end_image_url=end_url, negative_prompt=negative_prompt or None,
        camera_motion=camera_motion or None, references=refs or None,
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
        poster_path = Path(tmp) / "poster.jpg"
        media_ops.poster(clip_path, poster_path)
        stem_path = Path(tmp) / "stem.wav"
        has_stem = media_ops.extract_audio(clip_path, stem_path)
        label = job.get("label") or job_id
        meta = {"job_id": job_id, "model": job["model"], "prompt": job["prompt"], "sound_design": job.get("sound_design"),
                "duration": round(info["duration"], 3), "width": info["width"], "height": info["height"], "has_audio": info["has_audio"]}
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
            document = ssml or speech.build_ssml(text, voice, style or None, rate)
            audio, content_type = speech.synthesize_ssml(document, audio_format)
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

def compose_video(project_id: str, timeline: Any, label: str = "final") -> CallToolResult:
    tl = parse_json_arg(timeline, "timeline")
    if not isinstance(tl, dict):
        raise ValueError("timeline must be an object; see the media://catalog resource for the schema.")
    width, height = _size(tl.get("size", "1920x1080"))
    fps = int(tl.get("fps", 25))
    if fps not in (24, 25, 30):
        raise ValueError("fps must be 24, 25 or 30.")
    draft = tl.get("quality") == "draft"
    seg_specs = tl.get("segments") or []
    if not seg_specs:
        raise ValueError("timeline.segments is required.")

    with tempfile.TemporaryDirectory() as tmp:
        tmpdir = Path(tmp)
        segments: list[compose.Segment] = []
        for i, seg in enumerate(seg_specs):
            payload, asset = manifest.read_asset_bytes(project_id, seg["asset"])
            content_type = (asset or {}).get("content_type", "")
            ref = str(seg["asset"]).lower()
            looks_video = content_type.startswith("video") or ref.startswith(("vid-", "anm-", "fin-")) or ".mp4" in ref or ".mov" in ref
            kind = seg.get("kind") or ("video" if looks_video else "image")
            path = tmpdir / f"seg{i}.{'mp4' if kind == 'video' else 'png'}"
            path.write_bytes(payload)
            has_audio = media_ops.probe(path)["has_audio"] if kind == "video" else False
            segments.append(compose.Segment(
                kind=kind, path=path, duration=float(seg["duration"]), trim_start=float(seg.get("trim_start", 0)),
                motion=seg.get("motion", "zoom_in" if kind == "image" else "none"), transition=float(seg.get("transition", 0)),
                keep_audio=bool(seg.get("keep_audio", True)), audio_gain_db=float(seg.get("audio_gain_db", 0)), has_audio=has_audio,
            ))
        _, total = compose.segment_starts(segments)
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

        tracks = []
        for k, tr in enumerate(tl.get("audio_tracks") or []):
            audio, _ = manifest.read_asset_bytes(project_id, tr["asset"])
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
        )
        out = tmpdir / "final.mp4"
        compose.render(spec, out)
        info = media_ops.probe(out)
        poster_path = tmpdir / "poster.jpg"
        media_ops.poster(out, poster_path, at=max(info["duration"] - 1.0, 0))
        final_asset = manifest.save_asset(project_id, out.read_bytes(), "video/mp4", kind="final", prefix="fin", folder="finals",
                                          meta={"duration": round(info["duration"], 3), "width": info["width"], "height": info["height"],
                                                "has_audio": info["has_audio"], "timeline": tl}, label=label)
        poster_bytes = poster_path.read_bytes()
        srt_asset = None
        if cap_items:
            srt_asset = manifest.save_asset(project_id, compose.to_srt(cap_items).encode(), "application/x-subrip", kind="captions",
                                            prefix="srt", folder="finals", meta={"video": final_asset["id"]}, label=f"{label} captions")
    links = [_link(final_asset, "Final video (MP4)")] + ([_link(srt_asset, "Captions (SRT)")] if srt_asset else [])
    return ok(
        f"Rendered {final_asset['id']}: {info['duration']:.2f}s at {info['width']}x{info['height']}, loudness target "
        f"{spec.loudness_lufs} LUFS.",
        {"project_id": project_id, "final": _view(final_asset), "captions": _view(srt_asset) if srt_asset else None,
         "duration": round(info["duration"], 3), "caption_items": cap_items},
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
        "images": {
            "final": {"deployment": settings.image_final_deployment, "sizes": "WxH, multiples of 16, up to 3840, 0.65-8.3 MP",
                      "quality": ["low", "medium", "high"]},
            "draft": {"deployment": settings.image_draft_deployment, "use": "visualize_storyboard drafts",
                      "quality": ["low", "medium", "high", "xhigh", "max", "auto"]},
        },
        "video": video.describe_models(),
        "audio": {"default_voice": settings.default_voice, "formats": list(speech.OUTPUT_FORMATS),
                  "sound_effects": "Native synchronized audio from kling-v3-pro / ltx-* clips; no standalone SFX or music model exists in Foundry."},
        "limits": {"max_video_seconds_per_day": settings.max_video_seconds_per_day, "max_timeline_seconds": 180,
                   "get_video_max_wait_seconds": MAX_WAIT_SECONDS},
        "timeline_schema": {
            "size": "1920x1080", "fps": 25, "quality": "final|draft",
            "segments": [{"asset": "vid-xxxxxxxx | ref-xxxxxxxx | https://...", "duration": 3.5, "trim_start": 0.0,
                          "motion": "none|zoom_in|zoom_out|pan_left|pan_right (images)", "transition": 0.4,
                          "keep_audio": True, "audio_gain_db": 0}],
            "overlays": [{"text": "Build AI agents", "style": "title|subtitle|cta|url|caption|label", "start": 7.0, "end": 10.0,
                          "position": "top|center|lower_third|bottom or a 0-1 fraction of frame height (e.g. 0.22)",
                          "align": "center|left|right", "color": "#FFFFFF", "accent_color": "#0F6CBD", "scale": 1.0}],
            "narration": {"asset": "aud-xxxxxxxx", "start": 0.3, "gain_db": 0, "captions": True, "script": "optional override"},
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
