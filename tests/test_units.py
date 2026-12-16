import pytest

from media_mcp import compose, images, video
from media_mcp.speech import build_ssml
from media_mcp.storage import _check_url


def test_segment_starts_account_for_crossfades():
    segs = [
        compose.Segment(kind="image", path="a.png", duration=4.0, transition=0.5),
        compose.Segment(kind="image", path="b.png", duration=4.0, transition=0.5),
        compose.Segment(kind="image", path="c.png", duration=3.0),
    ]
    starts, total = compose.segment_starts(segs)
    assert starts == [0.0, 3.5, 7.0]
    assert total == 10.0


def test_build_command_uses_xfade_offsets_and_ducks_bed_under_narration(tmp_path):
    spec = compose.RenderSpec(
        width=1280, height=720, fps=25,
        segments=[
            compose.Segment(kind="video", path=tmp_path / "a.mp4", duration=4.0, transition=0.5, has_audio=True),
            compose.Segment(kind="image", path=tmp_path / "b.png", duration=6.5, motion="zoom_out"),
        ],
        narration=compose.AudioTrack(path=tmp_path / "n.mp3", start=0.3),
    )
    args, total = compose.build_command(spec, tmp_path / "out.mp4")
    graph = args[args.index("-filter_complex") + 1]
    assert total == 10.0
    assert "xfade=transition=fade:duration=0.500:offset=3.500" in graph
    assert "sidechaincompress" in graph and "[narr_sc]" in graph
    assert "loudnorm=I=-14.0" in graph
    # The clip is opened twice (video-only and audio-only) so the audio mix never forces early video decoding.
    clip_inputs = [i for i, a in enumerate(args) if a == str(tmp_path / "a.mp4")]
    assert len(clip_inputs) == 2
    assert "-an" in args[clip_inputs[0] - 8:clip_inputs[0]] and "-vn" in args[clip_inputs[1] - 8:clip_inputs[1]]


def test_build_command_without_audio_uses_silence(tmp_path):
    spec = compose.RenderSpec(width=640, height=360, fps=25,
                              segments=[compose.Segment(kind="image", path=tmp_path / "a.png", duration=2.0)])
    args, _ = compose.build_command(spec, tmp_path / "out.mp4")
    assert "anullsrc" in args[args.index("-filter_complex") + 1]


def test_caption_items_map_sentences_to_speech_segments():
    items = compose.caption_items("Build agents. Ship them.", [(0.1, 1.4), (1.7, 2.6)], offset=0.3, total=10)
    assert [t for t, *_ in items] == ["Build agents.", "Ship them."]
    assert items[0][1] == pytest.approx(0.4)
    assert items[1][1] == pytest.approx(2.0)


def test_caption_items_fall_back_to_proportional_timing():
    items = compose.caption_items("One. Two two two.", [(0.0, 4.0)], offset=0.0, total=10)
    assert len(items) == 2 and items[0][2] < items[1][1]


def test_long_sentences_split_at_commas_and_snap_to_pauses_without_overlap():
    script = "Build AI agents with Microsoft Foundry, from portal to production. Twenty-seven modules. Start today."
    assert compose.caption_chunks(script) == [
        "Build AI agents with Microsoft Foundry,", "from portal to production.", "Twenty-seven modules.", "Start today."]
    # The comma pause was not detected, so 3 speech segments must carry 4 chunks.
    segments = [(0.0, 4.3), (4.6, 6.0), (6.35, 7.1)]
    items = compose.caption_items(script, segments, offset=0.3, total=10)
    assert len(items) == 4
    assert all(a[2] < b[1] for a, b in zip(items, items[1:]))
    assert items[2][1] == pytest.approx(0.3 + 4.6) and items[3][1] == pytest.approx(0.3 + 6.35)


def test_audio_track_window_trims_source(tmp_path):
    spec = compose.RenderSpec(
        width=640, height=360, fps=25,
        segments=[compose.Segment(kind="image", path=tmp_path / "a.png", duration=4.0)],
        tracks=[compose.AudioTrack(path=tmp_path / "stem.wav", start=2.0, trim_start=3.3, duration=0.7, fade_out=0.2)],
    )
    args, _ = compose.build_command(spec, tmp_path / "out.mp4")
    i = args.index(str(tmp_path / "stem.wav"))
    assert args[i - 5:i - 1] == ["-ss", "3.300", "-t", "0.800"]
    graph = args[args.index("-filter_complex") + 1]
    assert "atrim=0:0.700" in graph and "afade=t=out:st=0.500:d=0.200" in graph and "adelay=2000|2000" in graph


def test_srt_formatting():
    srt = compose.to_srt([("Hello", 0.4, 1.25)])
    assert "00:00:00,400 --> 00:00:01,250" in srt


@pytest.mark.parametrize("size", ["1536x864", "1920x1088", "1088x1920", "3840x2160", "1280x720"])
def test_valid_image_sizes(size):
    images.parse_size(size)


@pytest.mark.parametrize("size", ["1920x1080", "512x512", "4000x1000", "big"])
def test_invalid_image_sizes(size):
    with pytest.raises(ValueError):
        images.parse_size(size)


def test_kling_payload_uses_start_image_and_string_duration():
    model = video.get_model("kling-v3-pro")
    route, payload = video.build_payload(model, "kling-v3-pro", "orbiting shot", 5, "image",
                                         image_url="https://example.com/a.png", generate_audio=True)
    assert route == "image-to-video"
    assert payload["start_image_url"] == "https://example.com/a.png"
    assert payload["duration"] == "5" and payload["generate_audio"] is True
    assert "aspect_ratio" not in payload


def test_ltx_payload_validates_duration():
    model = video.get_model("ltx-pro")
    with pytest.raises(ValueError):
        video.build_payload(model, "ltx-2-5-pro", "x", 7, "text")
    route, payload = video.build_payload(model, "ltx-2-5-pro", "x", 8, "text", resolution="720p")
    assert route == "text-to-video/pro" and payload["resolution"] == "720p" and payload["fps"] == 25


def test_reference_mode_only_for_minimax():
    with pytest.raises(ValueError):
        video.build_payload(video.get_model("ltx-fast"), "d", "x", 6, "reference", references=[{"type": "image", "url": "u"}])
    route, payload = video.build_payload(video.get_model("minimax-h3-max"), "d", "x", 5, "reference",
                                         references=[{"type": "image", "url": "https://e.com/a.png"}])
    assert route == "reference-to-video" and payload["prompt_expansion_mode"] == "disabled"


def test_ssml_escapes_text_and_sets_locale():
    ssml = build_ssml("R&D <now>", "en-SG-LunaNeural", style="cheerful", rate_percent=10)
    assert "R&amp;D &lt;now&gt;" in ssml
    assert 'xml:lang="en-SG"' in ssml and 'rate="+10%"' in ssml and 'style="cheerful"' in ssml


def test_fit_rate_lands_just_under_target_without_overshoot():
    from media_mcp.speech import fit_rate

    rate = fit_rate(0, 10.0, 8.3)
    assert 10.0 / (1 + rate / 100) <= 8.3
    assert 10.0 / (1 + rate / 100) >= 8.0
    assert fit_rate(30, 14.0, 8.0) == 35


@pytest.mark.parametrize("url", ["http://example.com/a.png", "https://127.0.0.1/a.png", "https://169.254.169.254/x", "ftp://x"])
def test_fetch_rejects_unsafe_urls(url):
    with pytest.raises(ValueError):
        _check_url(url)


def test_media_links_are_signed_expiring_and_scoped(monkeypatch):
    from urllib.parse import parse_qs, urlparse

    from media_mcp import storage

    monkeypatch.setenv("MEDIA_LINK_SECRET", "s" * 36)
    monkeypatch.setenv("WEBSITE_HOSTNAME", "func-media.example.net")
    monkeypatch.delenv("PUBLIC_BASE_URL", raising=False)
    path = "projects/p1/images/img-0a1b2c3d.png"
    link = storage.media_link(path, hours=1)
    query = parse_qs(urlparse(link).query)
    exp, sig = query["exp"][0], query["sig"][0]
    assert link.startswith("https://func-media.example.net/api/media/projects/p1/images/img-0a1b2c3d.png?")
    assert storage.verify_link(path, exp, sig)
    assert storage.own_blob_path(link) == path
    assert not storage.verify_link("projects/p1/images/img-ffffffff.png", exp, sig)
    assert not storage.verify_link(path, str(int(exp) - 7200), sig)
    assert not storage.verify_link("projects/../secrets.json", exp, sig)
    with pytest.raises(ValueError):
        tampered = ("A" if sig[0] != "A" else "B") + sig[1:]
        storage.own_blob_path(link.replace(f"sig={sig}", f"sig={tampered}"))
