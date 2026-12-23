"""Foundry Media Studio MCP server: image, video/B-roll and audio generation on Microsoft Foundry models."""

# No `from __future__ import annotations` here: the Functions worker inspects real return annotations
# (CallToolResult) to emit structured MCP results.
import asyncio
import json
import logging
import re

import azure.functions as func
from azure.functions.decorators.core import McpPropertyType
from mcp.types import CallToolResult

from media_mcp import foundry_http, manifest, media_ops, results, service, themes

app = func.FunctionApp(http_auth_level=func.AuthLevel.FUNCTION)
log = logging.getLogger("media_mcp")

STRING, INTEGER, NUMBER, BOOLEAN, OBJECT = (
    McpPropertyType.STRING, McpPropertyType.INTEGER, McpPropertyType.FLOAT, McpPropertyType.BOOLEAN, McpPropertyType.OBJECT,
)


async def _run(fn, *args, **kwargs) -> CallToolResult:
    """Run blocking work off the worker's event loop and turn failures into MCP error results."""
    try:
        return await asyncio.to_thread(fn, *args, **kwargs)
    except (ValueError, manifest.ProjectError) as exc:
        return results.error(str(exc))
    except foundry_http.FoundryError as exc:
        return results.error(str(exc))
    except Exception as exc:  # noqa: BLE001 - surface a concise message to the agent
        log.exception("Tool %s failed", getattr(fn, "__name__", fn))
        return results.error(f"{type(exc).__name__}: {str(exc)[:600]}")


# ---------------------------------------------------------------------------
# Projects
# ---------------------------------------------------------------------------

@app.mcp_tool()
@app.mcp_tool_property(arg_name="title", description="Short project title, e.g. 'Product launch 15s promo'.", property_type=STRING)
@app.mcp_tool_property(arg_name="brief", description="Optional creative brief (audience, message, call to action, URL).", property_type=STRING, is_required=False)
async def create_project(title: str, brief: str = "") -> CallToolResult:
    """Create a media project and return its project_id. Every other tool takes this project_id; all assets
    (drafts, reference frames, clips, narration, finals), storyboard picks and video jobs are tracked in it."""
    return await _run(service.create_project, title, brief or "")


@app.mcp_tool()
@app.mcp_tool_property(arg_name="project_id", description="Project id from create_project.", property_type=STRING)
@app.mcp_tool_property(arg_name="include_links", description="Include fresh 24-hour download links (default true).", property_type=BOOLEAN, is_required=False)
async def get_project(project_id: str, include_links: bool = True) -> CallToolResult:
    """Summarize a project: assets with ids and download links, storyboards and picks, video jobs and usage counters.
    Use it to recover asset ids or refresh expired links."""
    return await _run(service.get_project, project_id, include_links is not False)


@app.mcp_tool()
@app.mcp_tool_property(arg_name="project_id", description="Project id from create_project.", property_type=STRING)
@app.mcp_tool_property(arg_name="source", description="Local file path (local mode) or https:// URL to an image, video, or audio file.", property_type=STRING)
@app.mcp_tool_property(arg_name="kind", description="Optional asset kind override: image | reference | character_sheet | video | audio | music.", property_type=STRING, is_required=False)
@app.mcp_tool_property(arg_name="label", description="Optional asset label.", property_type=STRING, is_required=False)
async def import_asset(project_id: str, source: str, kind: str = "", label: str = "") -> CallToolResult:
    """Import an external image (PNG/JPEG/WebP), video (MP4/MOV), or audio file into the project so it can be used as a reference or timeline segment."""
    return await _run(service.import_asset, project_id, source, kind or "", label or "")


# ---------------------------------------------------------------------------
# Images
# ---------------------------------------------------------------------------

@app.mcp_tool()
@app.mcp_tool_property(arg_name="project_id", description="Project id from create_project.", property_type=STRING)
@app.mcp_tool_property(arg_name="prompt", description="What to draw. Describe subject, composition, lighting, style. Avoid real people and brand logos; add exact text later with compose_video overlays.", property_type=STRING)
@app.mcp_tool_property(arg_name="size", description="WxH, both multiples of 16, e.g. 1536x864 (16:9), 1920x1088, 1088x1920, 1024x1024, up to 3840x2160.", property_type=STRING, is_required=False)
@app.mcp_tool_property(arg_name="quality", description="low | medium | high (gpt-image-2). Default medium.", property_type=STRING, is_required=False)
@app.mcp_tool_property(arg_name="model", description="'final' = gpt-image-2 (default, highest fidelity) or 'draft' = gpt-image-2.5-flare (fast, cheap).", property_type=STRING, is_required=False)
@app.mcp_tool_property(arg_name="count", description="Number of images, 1-4.", property_type=INTEGER, is_required=False)
@app.mcp_tool_property(arg_name="reference_assets", description="Optional asset ids or https URLs to edit or use as visual references (first one is the canvas).", property_type=STRING, as_array=True, is_required=False)
@app.mcp_tool_property(arg_name="mask_asset", description="Optional PNG mask asset id/URL; transparent areas are regenerated.", property_type=STRING, is_required=False)
@app.mcp_tool_property(arg_name="label", description="Optional label stored with the asset.", property_type=STRING, is_required=False)
async def generate_image(
    project_id: str,
    prompt: str,
    size: str = "1536x864",
    quality: str = "medium",
    model: str = "final",
    count: int = 1,
    reference_assets: list = None,
    mask_asset: str = "",
    label: str = "",
) -> CallToolResult:
    """Generate or edit images with gpt-image models on Microsoft Foundry. With reference_assets the images are edited/
    composed from the references. Returns asset ids, thumbnails and 24-hour download links."""
    return await _run(
        service.generate_image, project_id, prompt, size or "1536x864", quality or "medium", model or "final",
        int(count or 1), reference_assets, mask_asset or "", label or "",
    )


@app.mcp_tool()
@app.mcp_tool_property(arg_name="project_id", description="Project id from create_project.", property_type=STRING)
@app.mcp_tool_property(arg_name="character_description", description="Detailed description of the recurring hero/mascot (appearance, outfit, props, colors).", property_type=STRING)
@app.mcp_tool_property(arg_name="medium_style", description="Optional visual medium (overrides theme medium_style).", property_type=STRING, is_required=False)
@app.mcp_tool_property(arg_name="theme", description="Optional theme preset id from media://themes.", property_type=STRING, is_required=False)
@app.mcp_tool_property(arg_name="size", description="Sheet size (default 1536x864).", property_type=STRING, is_required=False)
@app.mcp_tool_property(arg_name="quality", description="low | medium | high (default high).", property_type=STRING, is_required=False)
@app.mcp_tool_property(arg_name="label", description="Optional label (default character-sheet).", property_type=STRING, is_required=False)
@app.mcp_tool_property(arg_name="source_reference", description="Optional imported photo/reference asset id to stylize into the character sheet.", property_type=STRING, is_required=False)
async def generate_character_sheet(
    project_id: str,
    character_description: str,
    medium_style: str = "",
    theme: str = "",
    size: str = "1536x864",
    quality: str = "high",
    label: str = "character-sheet",
    source_reference: str = "",
) -> CallToolResult:
    """Generate a locked 3-view character turnaround reference sheet (chr-...) to pass into visualize_storyboard and select_references."""
    return await _run(
        service.generate_character_sheet, project_id, character_description, medium_style or "", theme or "",
        size or "1536x864", quality or "high", label or "character-sheet", source_reference or "",
    )


# ---------------------------------------------------------------------------
# Visualize (previz)
# ---------------------------------------------------------------------------

@app.mcp_tool()
@app.mcp_tool_property(arg_name="project_id", description="Project id from create_project.", property_type=STRING)
@app.mcp_tool_property(arg_name="scenes", description="1-6 scenes: [{\"id\":\"s1\",\"title\":\"Hook\",\"prompt\":\"...\",\"scene_lighting\":\"...\",\"shot_size\":\"WIDE|MCU|CU|ECU|AERIAL\",\"camera_angle\":\"eye_level|low_angle|pov|top_down|over_the_shoulder\",\"camera_motion\":\"dolly_in|pan_right|orbit|static\",\"shot_type\":\"character|landscape|architecture|product|title_card|callout|map\"}].", property_type=OBJECT, as_array=True)
@app.mcp_tool_property(arg_name="variants", description="Draft variants per scene, 1-4 (default 3).", property_type=INTEGER, is_required=False)
@app.mcp_tool_property(arg_name="style", description="Backwards-compatible alias for medium_style.", property_type=STRING, is_required=False)
@app.mcp_tool_property(arg_name="aspect_ratio", description="16:9 (default), 9:16 or 1:1.", property_type=STRING, is_required=False)
@app.mcp_tool_property(arg_name="quality", description="Draft quality: low (default, cheapest) | medium | high.", property_type=STRING, is_required=False)
@app.mcp_tool_property(arg_name="medium_style", description="Shared visual medium for brand cohesion (keep per-scene lighting in each scene's scene_lighting).", property_type=STRING, is_required=False)
@app.mcp_tool_property(arg_name="theme", description="Curated theme preset id from media://themes (auto-fills medium_style & varied lighting progression).", property_type=STRING, is_required=False)
@app.mcp_tool_property(arg_name="character_reference", description="Optional character turnaround asset id (chr-...) or URL to maintain hero consistency visually.", property_type=STRING, is_required=False)
async def visualize_storyboard(
    project_id: str, scenes: list, variants: int = 3, style: str = "", aspect_ratio: str = "16:9", quality: str = "low",
    medium_style: str = "", theme: str = "", character_reference: str = "",
) -> CallToolResult:
    """VISUALIZE STEP (do this before any video generation). Renders cheap draft frames for each scene and returns
    one labeled contact sheet (S1-A, S1-B, S2-A...), framing/continuity checks, and per-scene model recommendations."""
    return await _run(
        service.visualize_storyboard, project_id, scenes, int(variants or 3), style or "", aspect_ratio or "16:9",
        quality or "low", medium_style or "", theme or "", character_reference or "",
    )


@app.mcp_tool()
@app.mcp_tool_property(arg_name="project_id", description="Project id from create_project.", property_type=STRING)
@app.mcp_tool_property(arg_name="storyboard_id", description="storyboard_id returned by visualize_storyboard.", property_type=STRING)
@app.mcp_tool_property(arg_name="picks", description="Chosen labels, one per scene, e.g. [\"S1-B\",\"S2-A\",\"S3-C\"].", property_type=STRING, as_array=True)
@app.mcp_tool_property(arg_name="final_size", description="Exact output size of the reference frames, e.g. 1920x1080 (default) or 1080x1920.", property_type=STRING, is_required=False)
@app.mcp_tool_property(arg_name="refine", description="Re-render each pick at high quality keeping the composition (default true).", property_type=BOOLEAN, is_required=False)
@app.mcp_tool_property(arg_name="notes", description="Optional tweaks applied while refining, e.g. 'warmer light, more space on the right'.", property_type=STRING, is_required=False)
@app.mcp_tool_property(arg_name="force", description="Re-render picks even if already finalized (default false).", property_type=BOOLEAN, is_required=False)
@app.mcp_tool_property(arg_name="character_reference", description="Optional chr-... reference sheet asset id (defaults to storyboard's character_reference).", property_type=STRING, is_required=False)
async def select_references(
    project_id: str, storyboard_id: str, picks: list, final_size: str = "1920x1080", refine: bool = True, notes: str = "",
    force: bool = False, character_reference: str = "",
) -> CallToolResult:
    """Lock the user's storyboard picks as reference frames at the exact final size. The returned ref-... asset ids are
    the image inputs for start_video (image-to-video) and stills for render_animatic / compose_video."""
    return await _run(
        service.select_references, project_id, storyboard_id, picks, final_size or "1920x1080", refine is not False,
        notes or "", force is True, character_reference or "",
    )


@app.mcp_tool()
@app.mcp_tool_property(arg_name="project_id", description="Project id from create_project.", property_type=STRING)
@app.mcp_tool_property(arg_name="storyboard_id", description="Storyboard to preview (default: latest).", property_type=STRING, is_required=False)
@app.mcp_tool_property(arg_name="scene_durations", description="Seconds per scene, e.g. [3.5,3.5,3.5]. Default: fit the narration or 2.5 s each.", property_type=NUMBER, as_array=True, is_required=False)
@app.mcp_tool_property(arg_name="narration_asset", description="Optional narration asset id (aud-...) from synthesize_speech.", property_type=STRING, is_required=False)
@app.mcp_tool_property(arg_name="script", description="Narration text for burned-in captions.", property_type=STRING, is_required=False)
@app.mcp_tool_property(arg_name="captions", description="Burn in captions (default true).", property_type=BOOLEAN, is_required=False)
@app.mcp_tool_property(arg_name="size", description="Preview size, default 1280x720.", property_type=STRING, is_required=False)
@app.mcp_tool_property(arg_name="end_card_text", description="Optional call-to-action text shown over the last 2.5 s.", property_type=STRING, is_required=False)
@app.mcp_tool_property(arg_name="pacing", description="Shot rhythm when scene_durations is omitted: dynamic (default, varied rhythm) or even.", property_type=STRING, is_required=False)
async def render_animatic(
    project_id: str,
    storyboard_id: str = "",
    scene_durations: list = None,
    narration_asset: str = "",
    script: str = "",
    captions: bool = True,
    size: str = "1280x720",
    end_card_text: str = "",
    pacing: str = "dynamic",
) -> CallToolResult:
    """Render a cheap animatic preview: picked frames (or first drafts) with Ken Burns motion, crossfades, temporary
    narration and captions. No video-model cost. Get the user's approval on pacing before calling start_video."""
    return await _run(
        service.render_animatic, project_id, storyboard_id or "", scene_durations, narration_asset or "", script or "",
        captions is not False, size or "1280x720", end_card_text or "", pacing or "dynamic",
    )


# ---------------------------------------------------------------------------
# Video / B-roll
# ---------------------------------------------------------------------------

@app.mcp_tool()
@app.mcp_tool_property(arg_name="project_id", description="Project id from create_project.", property_type=STRING)
@app.mcp_tool_property(arg_name="prompt", description="Motion and scene description (camera move, action, mood). Avoid real people, logos and on-screen text.", property_type=STRING)
@app.mcp_tool_property(arg_name="model", description="ltx-fast (cheap tests, 6-20 s) | ltx-pro (finals, 6/8/10 s) | kling-v3-pro (cinematic, native SFX, 3-15 s) | minimax-h3-max (reference-guided).", property_type=STRING, is_required=False)
@app.mcp_tool_property(arg_name="mode", description="text | image (animate a reference frame) | reference (minimax only).", property_type=STRING, is_required=False)
@app.mcp_tool_property(arg_name="duration", description="Seconds; must be valid for the model (see media://catalog).", property_type=INTEGER, is_required=False)
@app.mcp_tool_property(arg_name="image", description="Start frame for mode=image: a ref-/img- asset id or https URL.", property_type=STRING, is_required=False)
@app.mcp_tool_property(arg_name="end_image", description="Optional end frame (ltx, kling, minimax).", property_type=STRING, is_required=False)
@app.mcp_tool_property(arg_name="aspect_ratio", description="16:9 (default), 9:16 or 1:1 (kling).", property_type=STRING, is_required=False)
@app.mcp_tool_property(arg_name="resolution", description="ltx: 720p|1080p (fast also 1440p|2160p); minimax: 480P|768P|1080P. Use 720p for tests.", property_type=STRING, is_required=False)
@app.mcp_tool_property(arg_name="generate_audio", description="Generate synchronized native audio (sound effects/ambience). Default true.", property_type=BOOLEAN, is_required=False)
@app.mcp_tool_property(arg_name="sound_design", description="Sound cues for the native audio, e.g. 'soft whoosh, digital chimes, low synth hum, no dialogue, no music'.", property_type=STRING, is_required=False)
@app.mcp_tool_property(arg_name="negative_prompt", description="Things to avoid (kling).", property_type=STRING, is_required=False)
@app.mcp_tool_property(arg_name="camera_motion", description="Camera move for motion continuity: dolly_in|dolly_out|pan_left|pan_right|track_forward|track_back|crane_up|crane_down|orbit|static|focus_shift.", property_type=STRING, is_required=False)
@app.mcp_tool_property(arg_name="references", description="minimax reference mode: [{\"type\":\"image|video|audio\",\"asset\":\"id or https URL\"}].", property_type=OBJECT, as_array=True, is_required=False)
@app.mcp_tool_property(arg_name="label", description="Optional label for the clip.", property_type=STRING, is_required=False)
async def start_video(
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
    references: list = None,
    label: str = "",
) -> CallToolResult:
    """Start an asynchronous video / B-roll generation job on a fal model in Microsoft Foundry and return a job_id.
    Collect the result with get_video. Costs money per second: test with ltx-fast at 720p, then render finals with
    ltx-pro or kling-v3-pro from the user's picked reference frames (mode=image)."""
    return await _run(
        service.start_video, project_id, prompt, model or "ltx-fast", mode or "text", int(duration or 6), image or "",
        end_image or "", aspect_ratio or "16:9", resolution or "", generate_audio is not False, sound_design or "",
        negative_prompt or "", camera_motion or "", references, label or "",
    )


@app.mcp_tool()
@app.mcp_tool_property(arg_name="project_id", description="Project id from create_project.", property_type=STRING)
@app.mcp_tool_property(arg_name="job_id", description="job_id returned by start_video.", property_type=STRING)
@app.mcp_tool_property(arg_name="wait_seconds", description="Wait up to this many seconds for completion (0-150, default 60).", property_type=INTEGER, is_required=False)
async def get_video(project_id: str, job_id: str, wait_seconds: int = 60) -> CallToolResult:
    """Check or wait for a start_video job. When complete, stores the MP4 in the project and extracts its native audio
    (sound effects/ambience) as a separate stem. Call again if it reports the job is still running."""
    return await _run(service.get_video, project_id, job_id, int(60 if wait_seconds is None else wait_seconds))


@app.mcp_tool()
@app.mcp_tool_property(arg_name="project_id", description="Project id from create_project.", property_type=STRING)
@app.mcp_tool_property(arg_name="jobs", description="1-12 video job specs: [{\"prompt\":\"...\",\"model\":\"kling-v3-pro|ltx-pro|ltx-fast\",\"mode\":\"image|text\",\"duration\":5,\"image\":\"ref-...\",\"camera_motion\":\"...\",\"sound_design\":\"...\",\"label\":\"s1\"}].", property_type=OBJECT, as_array=True)
@app.mcp_tool_property(arg_name="max_concurrency", description="Parallel submissions (1-4, default 2) with exponential backoff on rate limits.", property_type=INTEGER, is_required=False)
@app.mcp_tool_property(arg_name="wait_for_completion", description="Poll submitted jobs until complete or wait_seconds elapses (default true).", property_type=BOOLEAN, is_required=False)
@app.mcp_tool_property(arg_name="wait_seconds", description="Max seconds to wait across the batch (0-150, default 120).", property_type=INTEGER, is_required=False)
@app.mcp_tool_property(arg_name="use_queue", description="Azure only: enqueue jobs into the provisioned `video-jobs` Storage Queue worker (default false).", property_type=BOOLEAN, is_required=False)
async def start_video_batch(
    project_id: str,
    jobs: list,
    max_concurrency: int = 2,
    wait_for_completion: bool = True,
    wait_seconds: int = 120,
    use_queue: bool = False,
) -> CallToolResult:
    """Submit a batch of video jobs with configurable concurrency, exponential backoff on 429 rate limits, or Azure Storage Queue dispatch."""
    return await _run(
        service.start_video_batch, project_id, jobs, int(max_concurrency or 2),
        wait_for_completion is not False, int(120 if wait_seconds is None else wait_seconds), 3, use_queue is True,
    )


@app.queue_trigger(arg_name="msg", queue_name="video-jobs", connection="AzureWebJobsStorage")
async def video_job_worker(msg: func.QueueMessage) -> None:
    """Background Azure Storage Queue worker for `start_video_batch(..., use_queue=True)`."""
    payload = json.loads(msg.get_body().decode("utf-8"))
    project_id = payload["project_id"]
    spec = payload["spec"]
    started = await asyncio.to_thread(
        service.start_video,
        project_id,
        spec["prompt"],
        spec.get("model") or "ltx-fast",
        spec.get("mode") or ("image" if spec.get("image") else "text"),
        int(spec.get("duration") or 6),
        spec.get("image") or "",
        spec.get("end_image") or "",
        spec.get("aspect_ratio") or "16:9",
        spec.get("resolution") or "",
        spec.get("generate_audio", True) is not False,
        spec.get("sound_design") or "",
        spec.get("negative_prompt") or "",
        spec.get("camera_motion") or "",
        spec.get("references"),
        spec.get("label") or f"shot-{payload.get('index', 0) + 1}",
    )
    if started.is_error:
        raise RuntimeError(f"Queued video job failed to start: {started.content[0].text}")
    job_id = started.structured_content["job_id"]
    await asyncio.to_thread(service.get_video, project_id, job_id, 150)


# ---------------------------------------------------------------------------
# Audio
# ---------------------------------------------------------------------------

@app.mcp_tool()
@app.mcp_tool_property(arg_name="project_id", description="Project id from create_project.", property_type=STRING)
@app.mcp_tool_property(arg_name="text", description="Narration script (plain text). For a 10 s ad keep it to ~20-24 words.", property_type=STRING, is_required=False)
@app.mcp_tool_property(arg_name="ssml", description="Full SSML document instead of text (advanced).", property_type=STRING, is_required=False)
@app.mcp_tool_property(arg_name="voice", description="Azure Speech voice, e.g. en-US-Harper:MAI-Voice-2.1 (default), en-US-Ava:DragonHDLatestNeural, en-SG-LunaNeural.", property_type=STRING, is_required=False)
@app.mcp_tool_property(arg_name="style", description="Optional speaking style, e.g. excited, cheerful, friendly (voice dependent).", property_type=STRING, is_required=False)
@app.mcp_tool_property(arg_name="rate_percent", description="Speaking rate adjustment, -30..+35.", property_type=INTEGER, is_required=False)
@app.mcp_tool_property(arg_name="target_seconds", description="If set, speeds the read up (max +35%) to fit this duration.", property_type=NUMBER, is_required=False)
@app.mcp_tool_property(arg_name="audio_format", description="mp3 (default) or wav.", property_type=STRING, is_required=False)
@app.mcp_tool_property(arg_name="label", description="Optional label, e.g. 'voice-audition-harper'.", property_type=STRING, is_required=False)
async def synthesize_speech(
    project_id: str,
    text: str = "",
    ssml: str = "",
    voice: str = "",
    style: str = "",
    rate_percent: int = 0,
    target_seconds: float = 0,
    audio_format: str = "mp3",
    label: str = "",
) -> CallToolResult:
    """Generate narration with Azure Speech text to speech in Microsoft Foundry (neural, HD and MAI-Voice voices).
    Returns the audio asset id, measured duration and speech segments used to time captions. Use it for voice
    auditions during the visualize step and for the final voice-over."""
    return await _run(
        service.synthesize_speech, project_id, text or "", ssml or "", voice or "", style or "", int(rate_percent or 0),
        float(target_seconds or 0), audio_format or "mp3", label or "",
    )


@app.mcp_tool()
@app.mcp_tool_property(arg_name="locale", description="Locale prefix filter, e.g. en-US, en-SG, en (default en-US).", property_type=STRING, is_required=False)
@app.mcp_tool_property(arg_name="contains", description="Optional substring filter, e.g. 'DragonHD', 'Multilingual', 'Ava'.", property_type=STRING, is_required=False)
@app.mcp_tool_property(arg_name="limit", description="Maximum voices to return (default 40).", property_type=INTEGER, is_required=False)
async def list_voices(locale: str = "en-US", contains: str = "", limit: int = 40) -> CallToolResult:
    """List Azure Speech voices (name, gender, type, styles) to pick narration voices for auditions."""
    return await _run(service.list_voices, locale or "", contains or "", int(limit or 40))


@app.mcp_tool()
async def get_guide() -> CallToolResult:
    """Read this first. Returns the end-to-end production workflow (brief -> visualize -> pick -> B-roll -> compose ->
    QA), the model catalog with valid durations/sizes/limits, and the full compose_video timeline schema. Same content
    as the media://guide and media://catalog resources, for clients that only support MCP tools."""
    return await _run(service.get_guide)


# ---------------------------------------------------------------------------
# Produce
# ---------------------------------------------------------------------------

@app.mcp_tool()
@app.mcp_tool_property(arg_name="project_id", description="Project id from create_project.", property_type=STRING)
@app.mcp_tool_property(arg_name="timeline", description="Timeline object: {size, fps, segments:[{asset,duration,trim_start,motion,transition,keep_audio}], overlays:[{text,style,start,end,position,align,accent_color}], narration:{asset,start,captions}, audio_tracks:[{asset,start,trim_start,duration,gain_db,duck}], sfx_gain_db, loudness_lufs}. Full schema: call get_guide (or read the media://catalog resource).", property_type=OBJECT)
@app.mcp_tool_property(arg_name="label", description="Label for the output, e.g. 'final-16x9'.", property_type=STRING, is_required=False)
async def compose_video(project_id: str, timeline: dict, label: str = "final") -> CallToolResult:
    """Edit the final video: sequence clips and stills (Ken Burns), crossfades, exact on-screen text (titles, CTA, URL),
    burned-in captions, narration over the clips' native sound effects (auto-ducked) and loudness normalization to
    -14 LUFS. Returns the MP4 and SRT."""
    return await _run(service.compose_video, project_id, timeline, label or "final")


@app.mcp_tool()
@app.mcp_tool_property(arg_name="project_id", description="Project id from create_project.", property_type=STRING)
@app.mcp_tool_property(arg_name="asset_ids", description="One or more video asset ids (vid-... or fin-...) to inspect before delivery.", property_type=STRING, as_array=True)
@app.mcp_tool_property(arg_name="vision_check", description="Optional vision-model visual artifact pass if OPENAI_API_KEY or GEMINI_API_KEY is set (default false).", property_type=BOOLEAN, is_required=False)
async def qa_check(project_id: str, asset_ids: list, vision_check: bool = False) -> CallToolResult:
    """Automated QA gate: detects frozen I2V lead-ins, mid-clip freezes, black frames, silent audio, and optional vision QC."""
    return await _run(service.qa_check, project_id, asset_ids, vision_check is True)


# ---------------------------------------------------------------------------
# Signed media downloads (storage is private; Easy Auth excludes /api/media; the HMAC signature authorizes)
# ---------------------------------------------------------------------------

@app.route(route="media/{*path}", methods=["GET", "HEAD"], auth_level=func.AuthLevel.ANONYMOUS)
async def media(req: func.HttpRequest) -> func.HttpResponse:
    from media_mcp import storage

    path = req.route_params.get("path", "")
    if not storage.verify_link(path, req.params.get("exp", ""), req.params.get("sig", "")):
        return func.HttpResponse("Link invalid or expired.", status_code=403)
    try:
        props = await asyncio.to_thread(storage.blob_properties, path)
    except Exception:  # noqa: BLE001
        return func.HttpResponse("Not found.", status_code=404)
    size = props.size
    headers = {
        "Content-Type": props.content_settings.content_type or "application/octet-stream",
        "Accept-Ranges": "bytes",
        "Cache-Control": "private, max-age=3600",
        "Content-Disposition": f'inline; filename="{path.rsplit("/", 1)[-1]}"',
    }
    if req.method == "HEAD":
        headers["Content-Length"] = str(size)
        return func.HttpResponse(status_code=200, headers=headers)
    range_header = req.headers.get("Range", "")
    match = re.match(r"bytes=(\d*)-(\d*)$", range_header.strip())
    if match and size:
        start = int(match.group(1)) if match.group(1) else max(size - int(match.group(2) or 0), 0)
        end = int(match.group(2)) if match.group(1) and match.group(2) else size - 1
        end = min(end, size - 1)
        if start > end:
            return func.HttpResponse(status_code=416, headers={"Content-Range": f"bytes */{size}"})
        body = await asyncio.to_thread(storage.download_range, path, start, end - start + 1)
        headers["Content-Range"] = f"bytes {start}-{end}/{size}"
        return func.HttpResponse(body=body, status_code=206, headers=headers)
    body, _ = await asyncio.to_thread(storage.download_bytes, path)
    return func.HttpResponse(body=body, status_code=200, headers=headers)


# ---------------------------------------------------------------------------
# Prompts
# ---------------------------------------------------------------------------

@app.mcp_prompt_trigger(
    arg_name="context",
    prompt_name="plan_ad_video",
    prompt_arguments=[
        func.PromptArgument("subject", "What the ad promotes.", required=True),
        func.PromptArgument("url", "Call-to-action URL shown on the end card.", required=False),
        func.PromptArgument("duration_seconds", "Target length (default 10).", required=False),
        func.PromptArgument("audience", "Who it is for.", required=False),
        func.PromptArgument("aspect_ratio", "16:9, 9:16 or 1:1 (default 16:9).", required=False),
    ],
    description="Plan and produce a short ad with this server: script, storyboard, visualize, picks, B-roll, narration, compose.",
)
def plan_ad_video(context: func.PromptInvocationContext) -> str:
    args = context.arguments or {}
    duration = args.get("duration_seconds") or "10"
    return (_GUIDE.replace("{{subject}}", args.get("subject", "the product"))
            .replace("{{url}}", args.get("url") or "(no URL)")
            .replace("{{duration}}", str(duration))
            .replace("{{audience}}", args.get("audience") or "developers")
            .replace("{{aspect}}", args.get("aspect_ratio") or "16:9"))


@app.mcp_prompt_trigger(
    arg_name="context",
    prompt_name="broll_shotlist",
    prompt_arguments=[
        func.PromptArgument("topic", "Topic of the B-roll.", required=True),
        func.PromptArgument("count", "Number of shots (default 4).", required=False),
        func.PromptArgument("style", "Visual style.", required=False),
    ],
    description="Draft a B-roll shot list with prompts and sound cues ready for start_video.",
)
def broll_shotlist(context: func.PromptInvocationContext) -> str:
    args = context.arguments or {}
    return (
        f"Write a B-roll shot list of {args.get('count') or 4} shots about: {args.get('topic', '')}.\n"
        f"Visual style: {args.get('style') or 'stylized 3D, clean, modern'}.\n"
        "For each shot give: id, 1-line purpose, a start_video prompt (subject, action, camera move, lighting; no real "
        "people, logos or on-screen text), duration valid for the model, and sound_design cues for native audio "
        "(e.g. 'soft whoosh, keyboard clicks, no dialogue, no music'). Recommend ltx-fast at 720p for tests and "
        "kling-v3-pro or ltx-pro for finals. Visualize the shots with visualize_storyboard before generating video."
    )


# ---------------------------------------------------------------------------
# Resources
# ---------------------------------------------------------------------------

_GUIDE = service.guide_markdown("{{subject}}", "{{url}}", "{{duration}}", "{{audience}}", "{{aspect}}")


@app.mcp_resource_trigger(
    arg_name="context",
    uri="media://catalog",
    resource_name="MediaCatalog",
    description="Models, durations, sizes, limits, content rules and the compose_video timeline schema.",
    mime_type="application/json",
)
def media_catalog(context) -> str:
    return json.dumps(service.catalog(), indent=2)


@app.mcp_resource_trigger(
    arg_name="context",
    uri="media://themes",
    resource_name="MediaThemes",
    description="Curated art-direction theme presets (medium_style, lighting progressions, transitions) and shot-type model routing.",
    mime_type="application/json",
)
def media_themes(context) -> str:
    return json.dumps({"themes": themes.list_themes(), "shot_type_routing": themes.SHOT_TYPE_ROUTING}, indent=2)


@app.mcp_resource_trigger(
    arg_name="context",
    uri="media://guide",
    resource_name="MediaStudioGuide",
    description="End-to-end workflow: brief -> visualize -> pick -> generate -> compose -> QA.",
    mime_type="text/markdown",
)
def media_guide(context) -> str:
    return _GUIDE


@app.mcp_resource_trigger(
    arg_name="context",
    uri="media://projects/{project_id}",
    resource_name="ProjectManifest",
    description="Raw project manifest (asset ids, picks, jobs, usage) without download links.",
    mime_type="application/json",
)
def project_manifest(context) -> str:
    try:
        uri = json.loads(context).get("uri", "") if isinstance(context, str) else context.get("uri", "")
        match = re.match(r"media://projects/(.+)$", uri)
        if not match:
            return json.dumps({"error": "Use media://projects/{project_id}."})
        return json.dumps(manifest.get(match.group(1)), indent=2)
    except Exception as exc:  # noqa: BLE001
        return json.dumps({"error": str(exc)[:300]})


@app.mcp_resource_trigger(
    arg_name="context",
    uri="media://diagnostics",
    resource_name="Diagnostics",
    description="Server diagnostics: bundled ffmpeg version and required filters.",
    mime_type="application/json",
)
def diagnostics(context) -> str:
    try:
        return json.dumps(media_ops.version_info(), indent=2)
    except Exception as exc:  # noqa: BLE001
        return json.dumps({"error": str(exc)[:300]})
