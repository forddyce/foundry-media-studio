"""Renders a real timeline with the bundled ffmpeg to prove the filtergraph works end to end."""

import io

import pytest
from PIL import Image

from media_mcp import compose, contact_sheet, media_ops, textcards


def _png(path, color, size=(1600, 900)):
    Image.new("RGB", size, color).save(path)
    return path


@pytest.fixture(scope="module")
def assets(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("media")
    clip = tmp / "clip.mp4"
    media_ops.run(["-y", "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=25", "-f", "lavfi", "-i",
                   "sine=frequency=660:sample_rate=48000", "-t", "4", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                   "-c:a", "aac", "-shortest", str(clip)])
    narration = tmp / "narration.wav"
    media_ops.run(["-y", "-f", "lavfi", "-i", "sine=frequency=220:sample_rate=48000:duration=1.2", "-f", "lavfi", "-i",
                   "anullsrc=r=48000:cl=mono", "-f", "lavfi", "-i", "sine=frequency=330:sample_rate=48000:duration=1.5",
                   "-filter_complex", "[1]atrim=0:0.5[s];[0][s][2]concat=n=3:v=0:a=1", str(narration)])
    return {
        "tmp": tmp,
        "clip": clip,
        "still": _png(tmp / "still.png", (20, 60, 140)),
        "narration": narration,
    }


def test_probe_and_extract_audio(assets):
    info = media_ops.probe(assets["clip"])
    assert info["has_audio"] and info["width"] == 1280 and 3.9 <= info["duration"] <= 4.1
    stem = assets["tmp"] / "stem.wav"
    assert media_ops.extract_audio(assets["clip"], stem)
    assert media_ops.probe(stem)["duration"] == pytest.approx(4.0, abs=0.1)


def test_speech_segments_detect_two_phrases(assets):
    segments = media_ops.speech_segments(assets["narration"])
    assert len(segments) == 2
    assert segments[1][0] == pytest.approx(1.7, abs=0.1)


def test_full_render(assets):
    tmp = assets["tmp"]
    title = tmp / "title.png"
    title_png, tx, ty = textcards.render_overlay_cropped(1280, 720, "Build AI agents", style="title")
    title.write_bytes(title_png)
    cta = tmp / "cta.png"
    cta_png, cx, cy = textcards.render_overlay_cropped(1280, 720, "www.example.com/launch-day", style="url")
    cta.write_bytes(cta_png)
    assert Image.open(io.BytesIO(title_png)).size[0] < 1280 and ty > 0
    spec = compose.RenderSpec(
        width=1280, height=720, fps=25,
        segments=[
            compose.Segment(kind="video", path=assets["clip"], duration=3.5, transition=0.4, has_audio=True),
            compose.Segment(kind="image", path=assets["still"], duration=3.0, motion="zoom_in"),
        ],
        overlays=[compose.Overlay(path=title, start=0.2, end=2.5, x=tx, y=ty),
                  compose.Overlay(path=cta, start=4.0, end=6.1, x=cx, y=cy)],
        narration=compose.AudioTrack(path=assets["narration"], start=0.3),
        crf=28, preset="ultrafast",
    )
    out = tmp / "out.mp4"
    total = compose.render(spec, out)
    info = media_ops.probe(out)
    assert total == pytest.approx(6.1)
    assert info["width"] == 1280 and info["height"] == 720 and info["has_audio"]
    assert info["duration"] == pytest.approx(6.1, abs=0.15)


def test_contact_sheet_and_overlay_render():
    buf = io.BytesIO()
    Image.new("RGB", (1280, 720), (90, 30, 30)).save(buf, format="PNG")
    sheet = contact_sheet.build([{"title": "S1 · Hook", "cells": [{"label": "S1-A", "image": buf.getvalue()},
                                                                   {"label": "S1-B", "image": buf.getvalue()}]}])
    assert Image.open(io.BytesIO(sheet)).size[0] > 800
    overlay = Image.open(io.BytesIO(textcards.render_overlay(1920, 1080, "Start Lab 1 today", style="cta", accent_color="#0F6CBD")))
    assert overlay.mode == "RGBA" and overlay.getbbox() is not None


def test_numeric_overlay_position_centres_block_at_fraction():
    overlay = Image.open(io.BytesIO(textcards.render_overlay(1920, 1080, "Workshop", style="cta", position="0.22",
                                                             accent_color="#0F6CBD")))
    top, bottom = overlay.getbbox()[1], overlay.getbbox()[3]
    assert abs((top + bottom) / 2 - 1080 * 0.22) < 12


def test_left_aligned_label_sits_at_margin():
    png, x, y = textcards.render_overlay_cropped(1920, 1080, "Lab 1", style="label", align="left")
    assert abs(x - int(1920 * 0.04)) <= 10 and y < 1080 * 0.12
