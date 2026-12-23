"""Tests for Section 1 motion & editing pipeline upgrades: static lead-in detection, beat detection & alignment,
dynamic pacing, strict CFR, upgraded xfade transitions, speed ramps, J/L-cuts, transition whooshes, and camera continuity."""

from __future__ import annotations

import pytest
from PIL import Image

from media_mcp import compose, config, manifest, media_ops, service


@pytest.fixture(scope="module")
def motion_assets(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("motion")

    # 1. Clip with a 0.5s frozen lead-in followed by 2.5s of moving video (24 fps)
    frozen_img = tmp / "frozen.png"
    Image.new("RGB", (640, 360), (40, 80, 140)).save(frozen_img)
    lead_in_clip = tmp / "lead_in.mp4"
    media_ops.run([
        "-y",
        "-loop", "1", "-t", "0.5", "-r", "24", "-i", str(frozen_img),
        "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=24:duration=2.5",
        "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=3.0",
        "-filter_complex", "[0:v]format=yuv420p[a];[1:v]format=yuv420p[b];[a][b]concat=n=2:v=1:a=0[v]",
        "-map", "[v]", "-map", "2:a",
        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac",
        "-t", "3.0", str(lead_in_clip),
    ])

    # 2. Moving clip from frame 0 at a DIFFERENT frame rate (30 fps) to verify CFR normalization
    moving_30fps = tmp / "moving_30fps.mp4"
    media_ops.run([
        "-y",
        "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=30:duration=3.0",
        "-f", "lavfi", "-i", "sine=frequency=660:sample_rate=48000:duration=3.0",
        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac",
        "-t", "3.0", str(moving_30fps),
    ])

    # 3. Completely static clip (should NOT be auto-trimmed)
    still_clip = tmp / "still_clip.mp4"
    media_ops.run([
        "-y",
        "-loop", "1", "-t", "2.0", "-r", "24", "-i", str(frozen_img),
        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
        str(still_clip),
    ])

    # 4. Synthetic 120 BPM beat track (sharp 60ms pulse every 0.50s for 6.0s)
    beat_wav = tmp / "beats_120bpm.wav"
    media_ops.run([
        "-y",
        "-f", "lavfi", "-i", "aevalsrc=exprs='if(lt(mod(t,0.5),0.06),0.8*sin(2*PI*120*t),0)':s=48000:d=6.0",
        "-c:a", "pcm_s16le", str(beat_wav),
    ])

    return {
        "tmp": tmp,
        "lead_in_clip": lead_in_clip,
        "moving_30fps": moving_30fps,
        "still_clip": still_clip,
        "beat_wav": beat_wav,
        "still_img": frozen_img,
    }


def test_detect_static_lead_in_finds_ramp_up_and_preserves_motion_or_tripod(motion_assets):
    lead = media_ops.detect_static_lead_in(motion_assets["lead_in_clip"])
    assert 0.3 <= lead <= 0.7

    already_moving = media_ops.detect_static_lead_in(motion_assets["moving_30fps"])
    assert already_moving == 0.0

    fully_static = media_ops.detect_static_lead_in(motion_assets["still_clip"])
    assert fully_static == 0.0


def test_detect_beats_estimates_120_bpm_and_snaps_cuts(motion_assets):
    info = media_ops.detect_beats(motion_assets["beat_wav"])
    assert 114.0 <= info["bpm"] <= 126.0
    assert 0.46 <= info["beat_interval_s"] <= 0.54
    assert len(info["beats"]) >= 10

    snapped = compose.snap_segments_to_beats([1.7, 1.8, 1.9], [0.3, 0.3, 0.0], info["beats"])
    assert len(snapped) == 3
    assert all(d >= 0.75 for d in snapped)


def test_dynamic_durations_vary_rhythm_and_match_total():
    durs = compose.dynamic_durations(5, total_seconds=10.0, overlap=0.35)
    assert len(durs) == 5
    assert len(set(durs)) >= 3  # non-uniform shot pacing
    segs = [compose.Segment(kind="image", path="x.png", duration=d, transition=0.35 if i < 4 else 0.0) for i, d in enumerate(durs)]
    _, total = compose.segment_starts(segs)
    assert total == pytest.approx(10.0, abs=0.1)


def test_camera_motion_continuity_validator():
    warnings = service.validate_camera_continuity([
        {"id": "s1", "camera_motion": "pan_left"},
        {"id": "s2", "camera_motion": "pan_right"},
        {"id": "s3", "camera_motion": "static"},
        {"id": "s4", "camera_motion": "static"},
        {"id": "s5", "camera_motion": "static"},
    ])
    assert len(warnings) == 2
    assert "reverses camera direction" in warnings[0]
    assert "3+ consecutive static" in warnings[1]

    clean = service.validate_camera_continuity([
        {"id": "s1", "camera_motion": "dolly_in"},
        {"id": "s2", "camera_motion": "track_forward"},
        {"id": "s3", "camera_motion": "orbit"},
    ])
    assert clean == []


def test_compose_cfr_whip_transition_speed_ramp_jl_cuts_and_whoosh(motion_assets):
    out = motion_assets["tmp"] / "cinematic_out.mp4"
    spec = compose.RenderSpec(
        width=640,
        height=360,
        fps=24,
        segments=[
            compose.Segment(
                kind="video",
                path=motion_assets["lead_in_clip"],
                duration=2.0,
                trim_start=0.5,
                transition=0.35,
                transition_type="whip_left",
                has_audio=True,
                speed_ramp="ramp_in",
                audio_tail_out=0.25,
            ),
            compose.Segment(
                kind="video",
                path=motion_assets["moving_30fps"],
                duration=2.0,
                trim_start=0.4,
                transition=0.3,
                transition_type="wiperight",
                has_audio=True,
                speed=1.1,
                audio_lead_in=0.35,
            ),
            compose.Segment(
                kind="image",
                path=motion_assets["still_img"],
                duration=1.8,
                motion="zoom_out",
            ),
        ],
        j_cut_seconds=0.35,
        transition_sfx=True,
        crf=28,
        preset="ultrafast",
    )
    args, total = compose.build_command(spec, out)
    graph = args[args.index("-filter_complex") + 1]
    assert "fps=fps=24:round=near,settb=AVTB" in graph
    assert "xfade=transition=smoothleft:duration=0.350" in graph
    assert "xfade=transition=wiperight:duration=0.300" in graph
    assert "atempo=1.1000" in graph
    assert "anoisesrc" in graph
    # Segment 1 starts visually at 1.65s; with J-cut audio_lead_in=0.35s, its audio adelay is 1300ms
    assert "adelay=1300|1300" in graph

    rendered_total = compose.render(spec, out)
    info = media_ops.probe(out)
    assert rendered_total == pytest.approx(total)
    assert info["fps"] == pytest.approx(24.0, abs=0.2)
    assert info["has_video"] and info["has_audio"]
    assert info["duration"] == pytest.approx(total, abs=0.2)


def test_service_compose_video_auto_trims_and_aligns_music_beats(motion_assets, tmp_path, monkeypatch):
    for var in ("MEDIA_BLOB_ENDPOINT", "AzureWebJobsStorage__blobServiceUri", "FOUNDRY_ACCOUNT_NAME", "FAL_KEY"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("STORAGE_BACKEND", "local")
    monkeypatch.setenv("LOCAL_STORAGE_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("MEDIA_PROVIDER", "mock")
    config.clear_settings_cache()

    try:
        proj = service.create_project("Motion Pipeline Test")
        pid = proj.structured_content["project_id"]
        v1 = manifest.save_asset(pid, motion_assets["lead_in_clip"].read_bytes(), "video/mp4", kind="video", prefix="vid", folder="videos")
        v2 = manifest.save_asset(pid, motion_assets["moving_30fps"].read_bytes(), "video/mp4", kind="video", prefix="vid", folder="videos")

        res = service.compose_video(
            pid,
            {
                "size": "640x360",
                "fps": 24,
                "quality": "draft",
                "auto_trim_lead_in": True,
                "j_cut_seconds": 0.35,
                "transition_sfx": True,
                "segments": [
                    {"asset": v1["id"], "duration": 2.0, "transition": 0.3, "transition_type": "whip_right"},
                    {"asset": v2["id"], "duration": 2.2, "speed_ramp": "ease"},
                ],
                "music": {
                    "asset": str(motion_assets["beat_wav"]),
                    "gain_db": -16,
                    "duck": True,
                    "align_cuts_to_beats": True,
                },
            },
            label="beat-locked-cut",
        )
        assert not res.is_error
        sc = res.structured_content
        assert sc["fps"] == 24
        assert 0 in sc["auto_trimmed_lead_ins"] and sc["auto_trimmed_lead_ins"][0] >= 0.3
        assert sc["music_analysis"] is not None
        assert 114.0 <= sc["music_analysis"]["bpm"] <= 126.0
    finally:
        config.clear_settings_cache()
