"""Tests for hybrid local mode: local storage, pluggable providers, $0 mock end-to-end pipeline, and local MCP server."""

from __future__ import annotations

import asyncio
import importlib.util
import sys
from pathlib import Path

import pytest
from azure.core.exceptions import ResourceExistsError, ResourceModifiedError, ResourceNotFoundError
from starlette.testclient import TestClient

from media_mcp import config, media_ops, service, storage


@pytest.fixture
def local_env(tmp_path, monkeypatch):
    for var in (
        "MEDIA_BLOB_ENDPOINT",
        "AzureWebJobsStorage__blobServiceUri",
        "FOUNDRY_ACCOUNT_NAME",
        "FOUNDRY_RESOURCE_ID",
        "FAL_KEY",
        "OPENAI_API_KEY",
        "GEMINI_API_KEY",
        "IMAGE_PROVIDER",
        "VIDEO_PROVIDER",
        "SPEECH_PROVIDER",
        "MEDIA_PROVIDER",
        "MEDIA_LINK_SECRET",
        "PUBLIC_BASE_URL",
    ):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("STORAGE_BACKEND", "local")
    monkeypatch.setenv("LOCAL_STORAGE_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("MEDIA_PROVIDER", "mock")
    monkeypatch.setenv("WEBSITE_HOSTNAME", "127.0.0.1:8765")
    config.clear_settings_cache()
    yield tmp_path
    config.clear_settings_cache()


def test_local_storage_crud_etag_range_and_path_safety(local_env):
    etag1 = storage.upload_bytes("projects/p1/test.txt", b"hello world", "text/plain", overwrite=False)
    with pytest.raises(ResourceExistsError):
        storage.upload_bytes("projects/p1/test.txt", b"again", "text/plain", overwrite=False)

    data, etag2 = storage.download_bytes("projects/p1/test.txt")
    assert data == b"hello world" and etag1 == etag2

    etag3 = storage.upload_bytes("projects/p1/test.txt", b"hello updated", "text/plain", etag=etag1)
    assert etag3 != etag1

    with pytest.raises(ResourceModifiedError):
        storage.upload_bytes("projects/p1/test.txt", b"stale write", "text/plain", etag=etag1)

    assert storage.download_range("projects/p1/test.txt", 6, 7) == b"updated"
    props = storage.blob_properties("projects/p1/test.txt")
    assert props.size == 13 and props.content_settings.content_type == "text/plain"

    with pytest.raises(ResourceNotFoundError):
        storage.download_bytes("projects/p1/missing.txt")
    with pytest.raises(ValueError):
        storage.upload_bytes("projects/../escape.txt", b"x", "text/plain")


def test_provider_auto_detection(tmp_path, monkeypatch):
    for var in (
        "MEDIA_BLOB_ENDPOINT",
        "AzureWebJobsStorage__blobServiceUri",
        "FOUNDRY_ACCOUNT_NAME",
        "FOUNDRY_RESOURCE_ID",
        "FAL_KEY",
        "OPENAI_API_KEY",
        "GEMINI_API_KEY",
        "IMAGE_PROVIDER",
        "VIDEO_PROVIDER",
        "SPEECH_PROVIDER",
        "MEDIA_PROVIDER",
    ):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("LOCAL_STORAGE_DIR", str(tmp_path))

    # No keys -> local storage, mock images/video, edge (if installed) or mock speech
    config.clear_settings_cache()
    s = config.get_settings()
    assert s.storage_backend == "local"
    assert s.image_provider == "mock"
    assert s.video_provider == "mock"
    assert s.speech_provider in ("edge", "mock")

    # FAL_KEY set -> fal images + video
    monkeypatch.setenv("FAL_KEY", "fal-test-key")
    config.clear_settings_cache()
    s = config.get_settings()
    assert s.image_provider == "fal" and s.video_provider == "fal"

    # Explicit per-capability overrides win
    monkeypatch.setenv("IMAGE_PROVIDER", "gemini")
    monkeypatch.setenv("SPEECH_PROVIDER", "mock")
    config.clear_settings_cache()
    s = config.get_settings()
    assert s.image_provider == "gemini" and s.video_provider == "fal" and s.speech_provider == "mock"
    config.clear_settings_cache()


def test_end_to_end_mock_pipeline(local_env):
    # 1. Create project
    proj = service.create_project("Local Smoke Ad", "A 6s test ad")
    assert not proj.is_error
    project_id = proj.structured_content["project_id"]

    # 2. Storyboard contact sheet (2 scenes x 2 variants)
    sb = service.visualize_storyboard(
        project_id,
        [
            {"id": "s1", "title": "Opening", "prompt": "Morning city skyline in crisp blue light"},
            {"id": "s2", "title": "Finale", "prompt": "Minimal studio product desk with warm glow"},
        ],
        variants=2,
        style="clean editorial",
        aspect_ratio="16:9",
    )
    assert not sb.is_error
    sb_id = sb.structured_content["storyboard_id"]

    # 3. Lock picks as reference frames
    refs = service.select_references(project_id, sb_id, ["S1-A", "S2-B"], final_size="1280x720", refine=True)
    assert not refs.is_error
    ref_ids = [r["id"] for r in refs.structured_content["references"]]
    assert len(ref_ids) == 2

    # 4. Synthesize mock narration
    narration = service.synthesize_speech(project_id, text="Build faster locally. Zero idle cloud cost.", target_seconds=4.5, audio_format="wav")
    assert not narration.is_error
    aud_id = narration.structured_content["narration"]["id"]

    # 5. Render animatic
    animatic = service.render_animatic(project_id, sb_id, scene_durations=[2.0, 2.0], narration_asset=aud_id, script="Build faster locally. Zero idle cloud cost.", size="640x360")
    assert not animatic.is_error

    # 6. Start & collect mock I2V video job
    started = service.start_video(project_id, "Smooth dolly forward", model="kling-v3-pro", mode="image", duration=3, image=ref_ids[0])
    assert not started.is_error
    job_id = started.structured_content["job_id"]
    collected = service.get_video(project_id, job_id, wait_seconds=10)
    assert not collected.is_error
    vid_id = collected.structured_content["video"]["id"]
    assert collected.structured_content["audio_stem"] is not None

    # 7. Final compose with clip + still + overlay + narration + captions
    final = service.compose_video(
        project_id,
        {
            "size": "640x360",
            "fps": 25,
            "quality": "draft",
            "segments": [
                {"asset": vid_id, "duration": 2.5, "transition": 0.4, "keep_audio": True},
                {"asset": ref_ids[1], "duration": 2.5, "motion": "zoom_in"},
            ],
            "overlays": [{"text": "Foundry Media Studio", "style": "cta", "start": 2.6, "end": 4.6}],
            "narration": {"asset": aud_id, "start": 0.2, "captions": True},
        },
        label="smoke-final",
    )
    assert not final.is_error
    assert final.structured_content["captions"] is not None
    final_path = storage.local_file_path(f"projects/{project_id}/finals/{final.structured_content['final']['id']}.mp4")
    assert final_path is not None and final_path.is_file()
    info = media_ops.probe(final_path)
    assert info["has_video"] and info["has_audio"] and info["width"] == 640 and info["height"] == 360


def test_local_server_registers_tools_and_serves_signed_media(local_env):
    server_path = Path(__file__).resolve().parents[1] / "scripts" / "local_server.py"
    spec = importlib.util.spec_from_file_location("local_server", server_path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["local_server"] = mod
    spec.loader.exec_module(mod)

    mcp = mod.build_server()
    tools = asyncio.run(mcp.list_tools())
    tool_names = {t.name for t in tools}
    assert {
        "create_project",
        "get_project",
        "import_asset",
        "generate_image",
        "visualize_storyboard",
        "select_references",
        "render_animatic",
        "start_video",
        "get_video",
        "synthesize_speech",
        "list_voices",
        "get_guide",
        "compose_video",
    }.issubset(tool_names)

    # Create a real local asset and verify HTTP /health and /api/media/ routes
    storage.upload_bytes("projects/demo/sample.txt", b"0123456789", "text/plain")
    signed_url = storage.media_link("projects/demo/sample.txt", hours=1)
    rel_url = signed_url.split("127.0.0.1:8765", 1)[1]

    app = mcp.streamable_http_app(streamable_http_path="/mcp", host="127.0.0.1")
    with TestClient(app) as client:
        health = client.get("/health")
        assert health.status_code == 200
        assert health.json()["providers"]["storage"] == "local"

        ok_resp = client.get(rel_url)
        assert ok_resp.status_code == 200 and ok_resp.content == b"0123456789"

        range_resp = client.get(rel_url, headers={"Range": "bytes=2-5"})
        assert range_resp.status_code == 206 and range_resp.content == b"2345"

        bad_resp = client.get("/api/media/projects/demo/sample.txt?exp=9999999999&sig=invalid")
        assert bad_resp.status_code == 403


def test_import_local_image_video_and_audio(local_env, tmp_path):
    from PIL import Image

    proj = service.create_project("Import Smoke")
    project_id = proj.structured_content["project_id"]

    # 1. Import a local WebP image as character_sheet -> normalized PNG chr-...
    webp_path = tmp_path / "hero.webp"
    Image.new("RGBA", (320, 480), (40, 120, 200, 255)).save(webp_path, format="WEBP")
    img_res = service.import_asset(project_id, str(webp_path), kind="character_sheet", label="hero-ref")
    assert not img_res.is_error
    img_asset = img_res.structured_content["asset"]
    assert img_asset["id"].startswith("chr-")
    assert img_asset["content_type"] == "image/png"
    assert img_asset["width"] == 320 and img_asset["height"] == 480

    # 2. Import a local MP4 video -> vid-... + poster + extracted audio stem
    clip_path = tmp_path / "clip.mp4"
    media_ops.run([
        "-y", "-f", "lavfi", "-i", "color=c=0x1e293b:s=320x180:r=24:d=1.5",
        "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100:duration=1.5",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(clip_path),
    ])
    vid_res = service.import_asset(project_id, str(clip_path), label="ref-clip")
    assert not vid_res.is_error
    assert vid_res.structured_content["asset"]["id"].startswith("vid-")
    assert vid_res.structured_content["poster"] is not None
    assert vid_res.structured_content["audio_stem"] is not None

    # 3. Import a local WAV audio file -> aud-...
    wav_path = tmp_path / "bed.wav"
    media_ops.run([
        "-y", "-f", "lavfi", "-i", "sine=frequency=330:sample_rate=44100:duration=1.0",
        str(wav_path),
    ])
    aud_res = service.import_asset(project_id, str(wav_path), kind="music", label="bg-bed")
    assert not aud_res.is_error
    assert aud_res.structured_content["asset"]["id"].startswith("aud-")
    assert aud_res.structured_content["asset"]["duration"] >= 0.9
