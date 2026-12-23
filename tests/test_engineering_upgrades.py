"""Tests for Section 3 engineering upgrades: batch video jobs with concurrency & 429 backoff, automated QA gate,
and infra/main.bicep devMode + 4096 MB instanceMemoryMB configuration."""

from __future__ import annotations

import asyncio
import importlib.util
import json
import sys
from pathlib import Path

import pytest
from PIL import Image

from media_mcp import config, foundry_http, manifest, media_ops, service, video


@pytest.fixture
def local_mock_env(tmp_path, monkeypatch):
    for var in (
        "MEDIA_BLOB_ENDPOINT",
        "AzureWebJobsStorage__blobServiceUri",
        "FOUNDRY_ACCOUNT_NAME",
        "FOUNDRY_RESOURCE_ID",
        "FAL_KEY",
        "OPENAI_API_KEY",
        "GEMINI_API_KEY",
    ):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("STORAGE_BACKEND", "local")
    monkeypatch.setenv("LOCAL_STORAGE_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("MEDIA_PROVIDER", "mock")
    monkeypatch.setenv("WEBSITE_HOSTNAME", "127.0.0.1:8765")
    config.clear_settings_cache()
    yield tmp_path
    config.clear_settings_cache()


def test_start_video_batch_runs_concurrently_and_handles_rate_limit_backoff(local_mock_env, monkeypatch):
    pid = service.create_project("Batch Test").structured_content["project_id"]

    # Simulate one transient 429 on the first submission, then succeed with mock
    orig_submit = video.submit
    calls = {"n": 0}

    def flaky_submit(model, route, payload):
        calls["n"] += 1
        if calls["n"] == 1:
            raise foundry_http.FoundryError("Rate limited", status=429)
        return orig_submit(model, route, payload)

    monkeypatch.setattr(video, "submit", flaky_submit)
    monkeypatch.setattr("media_mcp.service.time.sleep", lambda _s: None)

    res = service.start_video_batch(
        pid,
        [
            {"prompt": "Wide dolly shot of modern studio", "model": "kling-v3-pro", "mode": "text", "duration": 3, "label": "s1"},
            {"prompt": "Close-up of hands typing code", "model": "kling-v3-pro", "mode": "text", "duration": 3, "label": "s2"},
        ],
        max_concurrency=2,
        wait_for_completion=True,
        wait_seconds=30,
    )
    assert not res.is_error
    sc = res.structured_content
    assert sc["completed"] == 2 and sc["failed"] == 0 and sc["pending"] == 0
    assert calls["n"] >= 3  # 1 failed 429 + 2 successful submissions


def test_qa_check_passes_clean_clip_and_flags_black_or_silent_clip(local_mock_env, tmp_path):
    pid = service.create_project("QA Gate Test").structured_content["project_id"]

    # Clean clip (motion + audible sine)
    good = tmp_path / "good.mp4"
    media_ops.run([
        "-y",
        "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=24:duration=2.0",
        "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=2.0",
        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", str(good),
    ])

    # Bad clip (mostly solid black + completely silent audio)
    black_img = tmp_path / "black.png"
    Image.new("RGB", (320, 180), (0, 0, 0)).save(black_img)
    bad = tmp_path / "bad.mp4"
    media_ops.run([
        "-y",
        "-loop", "1", "-t", "2.0", "-r", "24", "-i", str(black_img),
        "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo:d=2.0",
        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", "-t", "2.0", str(bad),
    ])

    a_good = manifest.save_asset(pid, good.read_bytes(), "video/mp4", kind="video", prefix="vid", folder="videos", label="good")
    a_bad = manifest.save_asset(pid, bad.read_bytes(), "video/mp4", kind="video", prefix="vid", folder="videos", label="bad")

    res = service.qa_check(pid, [a_good["id"], a_bad["id"]], vision_check=True)
    assert not res.is_error
    sc = res.structured_content
    assert sc["all_passed"] is False
    r_good, r_bad = sc["reports"]
    assert r_good["passed"] is True
    assert r_good["vision_qc"]["status"] == "skipped"
    assert r_bad["passed"] is False
    assert any("black" in i.lower() for i in r_bad["issues"])
    assert any("silent" in i.lower() for i in r_bad["issues"])


def test_infra_bicep_supports_dev_mode_and_4096_memory():
    root = Path(__file__).resolve().parents[1]
    bicep = (root / "infra" / "main.bicep").read_text(encoding="utf-8")
    params = json.loads((root / "infra" / "main.parameters.json").read_text(encoding="utf-8"))

    assert "param devMode bool = false" in bicep
    assert "param instanceMemoryMB int = 4096" in bicep
    assert "module vnet 'app/vnet.bicep' = if (!devMode)" in bicep
    assert "module storagePrivateEndpoints 'app/storage-private-endpoint.bicep' = if (!devMode)" in bicep
    assert "publicNetworkAccess: devMode ? 'Enabled' : 'Disabled'" in bicep
    assert "virtualNetworkSubnetId: devMode ? '' : vnet.outputs.appSubnetID" in bicep
    assert params["parameters"]["devMode"]["value"] == "${DEV_MODE=false}"


def test_batch_and_qa_tools_registered_on_local_server(local_mock_env):
    server_path = Path(__file__).resolve().parents[1] / "scripts" / "local_server.py"
    spec = importlib.util.spec_from_file_location("local_server_s3", server_path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["local_server_s3"] = mod
    spec.loader.exec_module(mod)
    mcp = mod.build_server()
    tools = {t.name for t in asyncio.run(mcp.list_tools())}
    assert {"start_video_batch", "qa_check"}.issubset(tools)
