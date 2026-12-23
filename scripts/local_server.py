"""On-demand local MCP server for Foundry Media Studio (hybrid mode, zero background/boot services).

Supports:
  - Streamable HTTP + signed `/api/media/...` download route (foreground, stops on Ctrl+C):
      python scripts/local_server.py --transport http --host 127.0.0.1 --port 8765
  - Pure stdio MCP (spawned on-demand by coding agents, exits when the session ends):
      python scripts/local_server.py --transport stdio
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import re
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))


def load_dotenv(path: Path) -> None:
    """Load simple KEY=VALUE lines from `.env` without overriding already-set environment variables."""
    if not path.is_file():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if key.startswith("export "):
            key = key[7:].strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        if key:
            os.environ.setdefault(key, value)


# `.env.local` takes precedence over `.env`, while explicit shell env vars win over both.
load_dotenv(ROOT / ".env.local")
load_dotenv(ROOT / ".env")

import uvicorn  # noqa: E402
from mcp.server import MCPServer  # noqa: E402
from mcp.types import CallToolResult  # noqa: E402
from starlette.requests import Request  # noqa: E402
from starlette.responses import JSONResponse, Response  # noqa: E402

from media_mcp import config, foundry_http, manifest, media_ops, results, service, storage, themes  # noqa: E402

log = logging.getLogger("media_mcp.local")


async def _run(fn, *args, **kwargs) -> CallToolResult:
    try:
        return await asyncio.to_thread(fn, *args, **kwargs)
    except (ValueError, manifest.ProjectError) as exc:
        return results.error(str(exc))
    except foundry_http.FoundryError as exc:
        return results.error(str(exc))
    except Exception as exc:  # noqa: BLE001
        log.exception("Tool %s failed", getattr(fn, "__name__", fn))
        return results.error(f"{type(exc).__name__}: {str(exc)[:600]}")


def build_server() -> MCPServer:
    mcp = MCPServer(
        name="foundry-media-studio",
        instructions=(
            "Foundry Media Studio local MCP server. Call get_guide first for the visualize-first workflow, "
            "active providers, model catalog, and compose_video timeline schema."
        ),
    )

    # ------------------------------------------------------------------
    # Tools (12 tools matching src/function_app.py)
    # ------------------------------------------------------------------

    @mcp.tool()
    async def create_project(title: str, brief: str = "") -> CallToolResult:
        """Create a media project and return its project_id. Every other tool takes this project_id."""
        return await _run(service.create_project, title, brief or "")

    @mcp.tool()
    async def get_project(project_id: str, include_links: bool = True) -> CallToolResult:
        """Summarize a project: assets with ids and download links, storyboards, picks, video jobs, usage."""
        return await _run(service.get_project, project_id, include_links is not False)

    @mcp.tool()
    async def import_asset(
        project_id: str,
        source: str,
        kind: str = "",
        label: str = "",
    ) -> CallToolResult:
        """Import a local file (image, video, or audio) or HTTPS URL into the project as a reusable asset."""
        return await _run(service.import_asset, project_id, source, kind or "", label or "")

    @mcp.tool()
    async def generate_image(
        project_id: str,
        prompt: str,
        size: str = "1536x864",
        quality: str = "medium",
        model: str = "final",
        count: int = 1,
        reference_assets: list[str] | None = None,
        mask_asset: str = "",
        label: str = "",
    ) -> CallToolResult:
        """Generate or edit images using the active image provider (fal, openai, gemini, foundry, or mock)."""
        return await _run(
            service.generate_image,
            project_id,
            prompt,
            size or "1536x864",
            quality or "medium",
            model or "final",
            int(count or 1),
            reference_assets,
            mask_asset or "",
            label or "",
        )

    @mcp.tool()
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
        """Generate a locked 3-view character turnaround reference sheet (chr-...) for consistent hero framing."""
        return await _run(
            service.generate_character_sheet,
            project_id,
            character_description,
            medium_style or "",
            theme or "",
            size or "1536x864",
            quality or "high",
            label or "character-sheet",
            source_reference or "",
        )

    @mcp.tool()
    async def visualize_storyboard(
        project_id: str,
        scenes: list[dict[str, Any]],
        variants: int = 3,
        style: str = "",
        aspect_ratio: str = "16:9",
        quality: str = "low",
        medium_style: str = "",
        theme: str = "",
        character_reference: str = "",
    ) -> CallToolResult:
        """VISUALIZE STEP: render cheap draft frames with theme/lighting/framing variety and return a labeled contact sheet."""
        return await _run(
            service.visualize_storyboard,
            project_id,
            scenes,
            int(variants or 3),
            style or "",
            aspect_ratio or "16:9",
            quality or "low",
            medium_style or "",
            theme or "",
            character_reference or "",
        )

    @mcp.tool()
    async def select_references(
        project_id: str,
        storyboard_id: str,
        picks: list[str],
        final_size: str = "1920x1080",
        refine: bool = True,
        notes: str = "",
        force: bool = False,
        character_reference: str = "",
    ) -> CallToolResult:
        """Lock chosen storyboard labels as exact-size reference frames (ref-...) for video or animatic."""
        return await _run(
            service.select_references,
            project_id,
            storyboard_id,
            picks,
            final_size or "1920x1080",
            refine is not False,
            notes or "",
            force is True,
            character_reference or "",
        )

    @mcp.tool()
    async def render_animatic(
        project_id: str,
        storyboard_id: str = "",
        scene_durations: list[float] | None = None,
        narration_asset: str = "",
        script: str = "",
        captions: bool = True,
        size: str = "1280x720",
        end_card_text: str = "",
        pacing: str = "dynamic",
    ) -> CallToolResult:
        """Render a free local FFmpeg animatic preview (dynamic pacing, Ken Burns motion, narration, captions) before paid video."""
        return await _run(
            service.render_animatic,
            project_id,
            storyboard_id or "",
            scene_durations,
            narration_asset or "",
            script or "",
            captions is not False,
            size or "1280x720",
            end_card_text or "",
            pacing or "dynamic",
        )

    @mcp.tool()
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
        references: list[dict[str, str]] | None = None,
        label: str = "",
    ) -> CallToolResult:
        """Start an async video / B-roll generation job (fal, foundry, or mock) and return a job_id."""
        return await _run(
            service.start_video,
            project_id,
            prompt,
            model or "ltx-fast",
            mode or "text",
            int(duration or 6),
            image or "",
            end_image or "",
            aspect_ratio or "16:9",
            resolution or "",
            generate_audio is not False,
            sound_design or "",
            negative_prompt or "",
            camera_motion or "",
            references,
            label or "",
        )

    @mcp.tool()
    async def get_video(project_id: str, job_id: str, wait_seconds: int = 60) -> CallToolResult:
        """Poll or collect a start_video job; stores the MP4, poster, and extracted WAV audio stem."""
        return await _run(service.get_video, project_id, job_id, int(60 if wait_seconds is None else wait_seconds))

    @mcp.tool()
    async def start_video_batch(
        project_id: str,
        jobs: list[dict[str, Any]],
        max_concurrency: int = 2,
        wait_for_completion: bool = True,
        wait_seconds: int = 120,
        use_queue: bool = False,
    ) -> CallToolResult:
        """Submit 1-12 video jobs with bounded concurrency and exponential backoff on rate limits."""
        return await _run(
            service.start_video_batch,
            project_id,
            jobs,
            int(max_concurrency or 2),
            wait_for_completion is not False,
            int(120 if wait_seconds is None else wait_seconds),
            3,
            use_queue is True,
        )

    @mcp.tool()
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
        """Generate narration (free Edge-TTS, Azure Speech, OpenAI TTS, or mock) fitted to target_seconds."""
        return await _run(
            service.synthesize_speech,
            project_id,
            text or "",
            ssml or "",
            voice or "",
            style or "",
            int(rate_percent or 0),
            float(target_seconds or 0),
            audio_format or "mp3",
            label or "",
        )

    @mcp.tool()
    async def list_voices(locale: str = "en-US", contains: str = "", limit: int = 40) -> CallToolResult:
        """List available voices for the active speech provider."""
        return await _run(service.list_voices, locale or "", contains or "", int(limit or 40))

    @mcp.tool()
    async def get_guide() -> CallToolResult:
        """Read first: end-to-end workflow, active providers, model catalog, limits, and compose_video timeline schema."""
        return await _run(service.get_guide)

    @mcp.tool()
    async def compose_video(project_id: str, timeline: dict[str, Any], label: str = "final") -> CallToolResult:
        """Edit the final video with local FFmpeg: clips, stills, crossfades, overlays, captions, ducked SFX, loudness."""
        return await _run(service.compose_video, project_id, timeline, label or "final")

    @mcp.tool()
    async def qa_check(project_id: str, asset_ids: list[str], vision_check: bool = False) -> CallToolResult:
        """Automated QA gate: detects frozen I2V lead-ins, mid-clip freezes, black frames, silent audio, and optional vision QC."""
        return await _run(service.qa_check, project_id, asset_ids, vision_check is True)

    # ------------------------------------------------------------------
    # Prompts (2 prompts matching src/function_app.py)
    # ------------------------------------------------------------------

    @mcp.prompt()
    def plan_ad_video(
        subject: str,
        url: str = "(no URL)",
        duration_seconds: str = "10",
        audience: str = "developers",
        aspect_ratio: str = "16:9",
    ) -> str:
        """Plan and produce a short ad with this server: script, storyboard, visualize, picks, B-roll, narration, compose."""
        return service.guide_markdown(subject, url, str(duration_seconds), audience, aspect_ratio)

    @mcp.prompt()
    def broll_shotlist(topic: str, count: int = 4, style: str = "stylized 3D, clean, modern") -> str:
        """Draft a B-roll shot list with prompts and sound cues ready for start_video."""
        return (
            f"Write a B-roll shot list of {count} shots about: {topic}.\n"
            f"Visual style: {style}.\n"
            "For each shot give: id, 1-line purpose, a start_video prompt (subject, action, camera move, lighting; no real "
            "people, logos or on-screen text), duration valid for the model, and sound_design cues for native audio "
            "(e.g. 'soft whoosh, keyboard clicks, no dialogue, no music'). Recommend ltx-fast at 720p for tests and "
            "kling-v3-pro or ltx-pro for finals. Visualize the shots with visualize_storyboard before generating video."
        )

    # ------------------------------------------------------------------
    # Resources (4 resources matching src/function_app.py)
    # ------------------------------------------------------------------

    @mcp.resource("media://catalog", name="MediaCatalog", mime_type="application/json")
    def media_catalog() -> str:
        return json.dumps(service.catalog(), indent=2)

    @mcp.resource("media://themes", name="MediaThemes", mime_type="application/json")
    def media_themes() -> str:
        return json.dumps({"themes": themes.list_themes(), "shot_type_routing": themes.SHOT_TYPE_ROUTING}, indent=2)

    @mcp.resource("media://guide", name="MediaStudioGuide", mime_type="text/markdown")
    def media_guide() -> str:
        return service.guide_markdown()

    @mcp.resource("media://projects/{project_id}", name="ProjectManifest", mime_type="application/json")
    def project_manifest(project_id: str) -> str:
        try:
            return json.dumps(manifest.get(project_id), indent=2)
        except Exception as exc:  # noqa: BLE001
            return json.dumps({"error": str(exc)[:300]})

    @mcp.resource("media://diagnostics", name="Diagnostics", mime_type="application/json")
    def diagnostics() -> str:
        try:
            return json.dumps({**media_ops.version_info(), "providers": config.get_settings().provider_summary()}, indent=2)
        except Exception as exc:  # noqa: BLE001
            return json.dumps({"error": str(exc)[:300]})

    # ------------------------------------------------------------------
    # HTTP routes (health + signed /api/media/{path} download route)
    # ------------------------------------------------------------------

    @mcp.custom_route("/health", methods=["GET"])
    async def health(_request: Request) -> JSONResponse:
        settings = config.get_settings()
        return JSONResponse(
            {
                "status": "ok",
                "providers": settings.provider_summary(),
                "storage_dir": settings.local_storage_dir if settings.storage_backend == "local" else None,
            }
        )

    @mcp.custom_route("/api/media/{path:path}", methods=["GET", "HEAD"])
    async def media_route(request: Request) -> Response:
        path = request.path_params.get("path", "")
        if not storage.verify_link(path, request.query_params.get("exp", ""), request.query_params.get("sig", "")):
            return Response("Link invalid or expired.", status_code=403)
        try:
            props = await asyncio.to_thread(storage.blob_properties, path)
        except Exception:  # noqa: BLE001
            return Response("Not found.", status_code=404)
        size = props.size
        headers = {
            "Content-Type": props.content_settings.content_type or "application/octet-stream",
            "Accept-Ranges": "bytes",
            "Cache-Control": "private, max-age=3600",
            "Content-Disposition": f'inline; filename="{path.rsplit("/", 1)[-1]}"',
        }
        if request.method == "HEAD":
            headers["Content-Length"] = str(size)
            return Response(status_code=200, headers=headers)
        range_header = request.headers.get("Range", "")
        match = re.match(r"bytes=(\d*)-(\d*)$", range_header.strip())
        if match and size:
            start = int(match.group(1)) if match.group(1) else max(size - int(match.group(2) or 0), 0)
            end = int(match.group(2)) if match.group(1) and match.group(2) else size - 1
            end = min(end, size - 1)
            if start > end:
                return Response(status_code=416, headers={"Content-Range": f"bytes */{size}"})
            body = await asyncio.to_thread(storage.download_range, path, start, end - start + 1)
            headers["Content-Range"] = f"bytes {start}-{end}/{size}"
            return Response(content=body, status_code=206, headers=headers)
        body, _ = await asyncio.to_thread(storage.download_bytes, path)
        return Response(content=body, status_code=200, headers=headers)

    return mcp


def main() -> None:
    parser = argparse.ArgumentParser(description="Foundry Media Studio on-demand local MCP server.")
    parser.add_argument("--transport", choices=("http", "stdio"), default="http", help="Server transport (default: http).")
    parser.add_argument("--host", default="127.0.0.1", help="Bind host for HTTP mode (default: 127.0.0.1).")
    parser.add_argument("--port", type=int, default=8765, help="Bind port for HTTP mode (default: 8765).")
    parser.add_argument("--mock", action="store_true", help="Force $0 mock mode for images, video, and speech.")
    args = parser.parse_args()

    if args.mock:
        os.environ["MEDIA_PROVIDER"] = "mock"
        os.environ["IMAGE_PROVIDER"] = "mock"
        os.environ["VIDEO_PROVIDER"] = "mock"
        os.environ["SPEECH_PROVIDER"] = "mock"
    os.environ.setdefault("STORAGE_BACKEND", "local")
    os.environ.setdefault("WEBSITE_HOSTNAME", f"{args.host}:{args.port}")
    config.clear_settings_cache()

    settings = config.get_settings()
    mcp = build_server()

    if args.transport == "stdio":
        logging.basicConfig(stream=sys.stderr, level=logging.WARNING)
        mcp.run(transport="stdio")
        return

    logging.basicConfig(stream=sys.stderr, level=logging.INFO)
    print(
        f"\nFoundry Media Studio (local on-demand server)\n"
        f"  MCP endpoint : http://{args.host}:{args.port}/mcp\n"
        f"  Health check : http://{args.host}:{args.port}/health\n"
        f"  Media route  : http://{args.host}:{args.port}/api/media/...\n"
        f"  Storage      : {settings.storage_backend} ({settings.local_storage_dir})\n"
        f"  Providers    : images={settings.image_provider}, video={settings.video_provider}, speech={settings.speech_provider}\n"
        f"  Lifecycle    : foreground only (not registered on boot). Press Ctrl+C to stop.\n",
        flush=True,
    )
    app = mcp.streamable_http_app(streamable_http_path="/mcp", host=args.host)
    uvicorn.run(app, host=args.host, port=args.port, log_level="info")


if __name__ == "__main__":
    main()
