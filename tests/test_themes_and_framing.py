"""Tests for Section 2 visual theme & framing diversity: theme presets, medium_style vs scene_lighting split,
shot_size/camera_angle diversity validator, character turnaround sheet references, shot-type model routing,
and deterministic motion_card segments in compose_video."""

from __future__ import annotations

import asyncio
import importlib.util
import io
import json
import sys
from pathlib import Path

import pytest
from PIL import Image

from media_mcp import config, media_ops, service, storage, textcards, themes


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


def test_theme_presets_cover_all_five_curated_directions():
    all_themes = themes.list_themes()
    ids = {t["id"] for t in all_themes}
    assert {
        "photoreal_handheld_doc",
        "editorial_mixed_media",
        "clean_2d_motion",
        "architectural_tilt_shift",
        "cinematic_anamorphic",
    }.issubset(ids)
    for t in all_themes:
        assert t["medium_style"] and len(t["lighting_progression"]) >= 5


def test_framing_and_lighting_diversity_validator_flags_repetition():
    repetitive = [
        {"id": "s1", "shot_size": "WIDE", "camera_angle": "eye_level", "scene_lighting": "golden hour"},
        {"id": "s2", "shot_size": "WIDE", "camera_angle": "eye_level", "scene_lighting": "golden hour"},
        {"id": "s3", "shot_size": "WIDE", "camera_angle": "eye_level", "scene_lighting": "golden hour"},
    ]
    warnings = themes.validate_framing_diversity(repetitive)
    assert len(warnings) == 3
    assert any("shot_size" in w for w in warnings)
    assert any("camera_angle" in w for w in warnings)
    assert any("scene_lighting" in w for w in warnings)

    # Fixed lighting baked into medium_style with no per-scene lighting
    no_scene_lighting = [{"id": f"s{i}"} for i in range(1, 4)]
    fixed_warnings = themes.validate_framing_diversity(no_scene_lighting, medium_style="warm golden-hour game-render look")
    assert any("scene_lighting" in w for w in fixed_warnings)

    # Varied framing & lighting produces zero warnings
    varied = [
        {"id": "s1", "shot_size": "WIDE", "camera_angle": "low_angle", "scene_lighting": "cool morning blue"},
        {"id": "s2", "shot_size": "MCU", "camera_angle": "over_the_shoulder", "scene_lighting": "neutral office daylight"},
        {"id": "s3", "shot_size": "CU", "camera_angle": "top_down", "scene_lighting": "warm golden hour"},
    ]
    assert themes.validate_framing_diversity(varied, medium_style="35mm handheld documentary") == []


def test_shot_type_model_routing():
    assert themes.recommend_model_for_shot("character")["model"] == "kling-v3-pro"
    assert themes.recommend_model_for_shot("landscape")["model"] == "ltx-pro"
    assert themes.recommend_model_for_shot("architecture")["model"] == "ltx-pro"
    assert themes.recommend_model_for_shot("product")["model"] == "minimax-h3-max"
    assert themes.recommend_model_for_shot("title_card")["model"] == "motion_graphic"
    assert themes.recommend_model_for_shot("map")["model"] == "motion_graphic"
    assert themes.recommend_model_for_shot("callout")["model"] == "motion_graphic"


def test_character_sheet_storyboard_theme_lighting_and_select_references(local_mock_env):
    pid = service.create_project("Diverse Promo").structured_content["project_id"]

    # 1. Generate character turnaround sheet
    char_res = service.generate_character_sheet(
        pid,
        character_description="Friendly robot courier with teal visor and matte canvas satchel",
        theme="cinematic_anamorphic",
    )
    assert not char_res.is_error
    chr_id = char_res.structured_content["character_reference"]["id"]
    assert chr_id.startswith("chr-")

    # 2. Storyboard with theme preset, varied shot_size/camera_angle/shot_type, and character_reference
    sb_res = service.visualize_storyboard(
        pid,
        [
            {"id": "s1", "title": "Departure", "prompt": "Robot courier checks boarding gate", "shot_size": "WIDE", "camera_angle": "low-angle", "shot_type": "character", "camera_motion": "dolly_in"},
            {"id": "s2", "title": "Skyline", "prompt": "Glass towers gleaming across the bay", "shot_size": "AERIAL", "camera_angle": "high-angle", "shot_type": "architecture", "camera_motion": "orbit"},
            {"id": "s3", "title": "Detail", "prompt": "Close view of glowing satchel clasp opening", "shot_size": "ECU", "camera_angle": "pov", "shot_type": "product", "camera_motion": "focus_shift"},
        ],
        variants=2,
        theme="cinematic_anamorphic",
        character_reference=chr_id,
    )
    assert not sb_res.is_error
    sc = sb_res.structured_content
    assert sc["theme"] == "cinematic_anamorphic"
    assert sc["character_reference"] == chr_id
    assert "diversity_warnings" not in sc
    # Theme auto-populated distinct lighting per scene and routed models by shot_type
    lightings = [s["scene_lighting"] for s in sc["scenes"]]
    assert len(set(lightings)) == 3
    assert [s["recommended_model"] for s in sc["scenes"]] == ["kling-v3-pro", "ltx-pro", "minimax-h3-max"]

    # 3. select_references inherits character_reference automatically from storyboard
    ref_res = service.select_references(pid, sc["storyboard_id"], ["S1-A", "S2-B", "S3-A"], final_size="1280x720")
    assert not ref_res.is_error
    assert len(ref_res.structured_content["references"]) == 3


def test_deterministic_motion_cards_render_and_compose(local_mock_env):
    for style, items in (
        ("title_card", None),
        ("callout", ["Zero idle cloud cost", "Auto lead-in trim", "Beat-aligned cuts"]),
        ("map", ["Singapore", "Bangkok", "Jakarta", "Manila", "Tokyo"]),
    ):
        png = textcards.render_motion_card(640, 360, "Foundry Studio", "Regional Tour", items=items, card_style=style)
        img = Image.open(io.BytesIO(png))
        assert img.size == (640, 360) and img.mode == "RGB"

    # Compose a pure motion_card + map sequence with $0 AI cost
    pid = service.create_project("Motion Cards Demo").structured_content["project_id"]
    res = service.compose_video(
        pid,
        {
            "size": "640x360",
            "fps": 24,
            "quality": "draft",
            "segments": [
                {
                    "kind": "motion_card",
                    "duration": 1.6,
                    "transition": 0.3,
                    "transition_type": "slideleft",
                    "card": {"card_style": "title_card", "headline": "One Week, Six Cities", "subtitle": "Asia Tour"},
                },
                {
                    "kind": "motion_card",
                    "duration": 1.8,
                    "motion": "zoom_out",
                    "card": {"card_style": "map", "headline": "Route", "items": ["Singapore", "Bangkok", "Jakarta", "Tokyo"]},
                },
            ],
        },
        label="cards-only",
    )
    assert not res.is_error
    out_path = storage.local_file_path(f"projects/{pid}/finals/{res.structured_content['final']['id']}.mp4")
    info = media_ops.probe(out_path)
    assert info["has_video"] and info["width"] == 640 and info["height"] == 360
    assert info["duration"] == pytest.approx(3.1, abs=0.2)


def test_media_themes_resource_exposed_on_local_and_azure_servers(local_mock_env):
    import function_app

    azure_themes = json.loads(function_app.media_themes(None))
    assert len(azure_themes["themes"]) >= 5 and "shot_type_routing" in azure_themes

    server_path = Path(__file__).resolve().parents[1] / "scripts" / "local_server.py"
    spec = importlib.util.spec_from_file_location("local_server_s2", server_path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["local_server_s2"] = mod
    spec.loader.exec_module(mod)
    mcp = mod.build_server()
    resources = asyncio.run(mcp.list_resources())
    uris = {str(r.uri) for r in resources}
    assert "media://themes" in uris
    tools = {t.name for t in asyncio.run(mcp.list_tools())}
    assert "generate_character_sheet" in tools
