"""Timeline -> ffmpeg: stills with Ken Burns motion, clips, crossfades, overlays, ducked SFX bed, loudness."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from . import media_ops

MOTIONS = {"none", "zoom_in", "zoom_out", "pan_left", "pan_right"}


@dataclass
class Segment:
    kind: str  # "video" | "image"
    path: Path
    duration: float
    trim_start: float = 0.0
    motion: str = "zoom_in"
    transition: float = 0.0  # crossfade into the next segment
    keep_audio: bool = True  # use the clip's native audio (SFX/ambience)
    audio_gain_db: float = 0.0
    has_audio: bool = False


@dataclass
class Overlay:
    path: Path
    start: float
    end: float
    fade: float = 0.25
    x: int = 0
    y: int = 0


@dataclass
class AudioTrack:
    path: Path
    start: float = 0.0
    gain_db: float = 0.0
    duck: bool = True  # duck under narration
    fade_in: float = 0.0
    fade_out: float = 0.3
    trim_start: float = 0.0  # seconds skipped at the beginning of the source
    duration: float | None = None  # seconds used from the source (None = to the end)


@dataclass
class RenderSpec:
    width: int
    height: int
    fps: int
    segments: list[Segment]
    overlays: list[Overlay] = field(default_factory=list)
    narration: AudioTrack | None = None
    tracks: list[AudioTrack] = field(default_factory=list)
    sfx_gain_db: float = -8.0
    duck: bool = True
    loudness_lufs: float = -14.0
    crf: int = 18
    preset: str = "medium"
    threads: int = 2  # caps encoder/filter buffers so 1080p renders fit a Flex Consumption instance


def segment_starts(segments: list[Segment]) -> tuple[list[float], float]:
    """Start time of each segment on the output timeline and the total duration (crossfades overlap)."""
    starts, cursor = [], 0.0
    for i, seg in enumerate(segments):
        starts.append(round(cursor, 3))
        overlap = seg.transition if i < len(segments) - 1 else 0.0
        cursor += seg.duration - overlap
    total = starts[-1] + segments[-1].duration if segments else 0.0
    return starts, round(total, 3)


def _zoompan(motion: str, frames: int, w: int, h: int, fps: int) -> str:
    n = max(frames, 1)
    center = "x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
    exprs = {
        "none": f"z='1':{center}",
        "zoom_in": f"z='1+0.12*on/{n}':{center}",
        "zoom_out": f"z='1.12-0.12*on/{n}':{center}",
        "pan_left": f"z='1.12':x='(iw-iw/zoom)*(1-on/{n})':y='ih/2-(ih/zoom/2)'",
        "pan_right": f"z='1.12':x='(iw-iw/zoom)*on/{n}':y='ih/2-(ih/zoom/2)'",
    }
    return f"zoompan={exprs.get(motion, exprs['zoom_in'])}:d={n}:s={w}x{h}:fps={fps}"


def build_command(spec: RenderSpec, out_path: Path) -> tuple[list[str], float]:
    """Return (ffmpeg args without the binary, total duration)."""
    if not spec.segments:
        raise ValueError("The timeline needs at least one segment.")
    for seg in spec.segments:
        if seg.duration <= 0:
            raise ValueError("Segment durations must be positive.")
        if seg.motion not in MOTIONS:
            raise ValueError(f"motion must be one of {sorted(MOTIONS)}.")
    w, h, fps = spec.width, spec.height, spec.fps
    starts, total = segment_starts(spec.segments)
    args: list[str] = ["-y"]
    filters: list[str] = []
    idx = 0

    # Video segments. Per-input "-threads" caps decoder frame-threading (containers often report many host CPUs).
    # Clips are opened video-only here; their audio comes from separate audio-only inputs below. Sharing one
    # demuxer would let the audio mix (which needs every clip's audio from t=0) pull video frames long before
    # the crossfade consumes them, buffering hundreds of MB of 1080p frames.
    dec = ["-threads", str(spec.threads)]
    for i, seg in enumerate(spec.segments):
        if seg.kind == "video":
            args += dec + ["-an", "-ss", f"{seg.trim_start:.3f}", "-t", f"{seg.duration + 0.5:.3f}", "-i", str(seg.path)]
            chain = (
                f"[{idx}:v]scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},setsar=1,fps={fps},"
                f"tpad=stop_mode=clone:stop_duration={seg.duration:.3f},trim=duration={seg.duration:.3f},"
                f"setpts=PTS-STARTPTS,format=yuv420p[v{i}]"
            )
        elif seg.kind == "image":
            args += dec + ["-i", str(seg.path)]
            frames = round(seg.duration * fps)
            chain = (
                f"[{idx}:v]scale={w * 2}:{h * 2}:force_original_aspect_ratio=increase,crop={w * 2}:{h * 2},"
                f"{_zoompan(seg.motion, frames, w, h, fps)},setsar=1,trim=duration={seg.duration:.3f},"
                f"setpts=PTS-STARTPTS,format=yuv420p[v{i}]"
            )
        else:
            raise ValueError("Segment kind must be 'video' or 'image'.")
        filters.append(chain)
        idx += 1

    current = "v0"
    for i in range(1, len(spec.segments)):
        t = spec.segments[i - 1].transition
        out = f"x{i}"
        if t > 0:
            filters.append(f"[{current}][v{i}]xfade=transition=fade:duration={t:.3f}:offset={starts[i]:.3f}[{out}]")
        else:
            filters.append(f"[{current}][v{i}]concat=n=2:v=1:a=0[{out}]")
        current = out

    # Overlays (titles, CTA, captions). Each input only spans its on-screen window and is shifted into place, so
    # frames are produced just when needed instead of buffering a full-length RGBA stream per overlay.
    for j, ov in enumerate(spec.overlays):
        window = max(ov.end - ov.start, 1.0 / fps)
        args += dec + ["-loop", "1", "-framerate", str(fps), "-t", f"{window:.3f}", "-i", str(ov.path)]
        f = max(0.0, min(ov.fade, window / 2))
        fades = ""
        if f > 0:
            fades = f",fade=t=in:st=0:d={f:.3f}:alpha=1,fade=t=out:st={window - f:.3f}:d={f:.3f}:alpha=1"
        filters.append(f"[{idx}:v]format=rgba{fades},setpts=PTS-STARTPTS+{ov.start:.3f}/TB[o{j}]")
        filters.append(
            f"[{current}][o{j}]overlay={ov.x}:{ov.y}:enable='between(t,{ov.start:.3f},{ov.end:.3f})'"
            f":eof_action=pass:format=auto[b{j}]"
        )
        current = f"b{j}"
        idx += 1
    filters.append(f"[{current}]format=yuv420p[vout]")

    # Audio: native clip audio (SFX/ambience bed).
    def _audio_chain(src: str, duration: float | None, gain: float, start: float, fade_in: float, fade_out: float, label: str) -> str:
        parts = [f"[{src}]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo"]
        if duration is not None:
            parts.append(f"apad,atrim=0:{duration:.3f},asetpts=PTS-STARTPTS")
        if fade_in > 0:
            parts.append(f"afade=t=in:st=0:d={fade_in:.3f}")
        if fade_out > 0 and duration is not None:
            parts.append(f"afade=t=out:st={max(duration - fade_out, 0):.3f}:d={fade_out:.3f}")
        if gain:
            parts.append(f"volume={gain:.2f}dB")
        delay = int(round(start * 1000))
        if delay:
            parts.append(f"adelay={delay}|{delay}")
        parts.append("apad")
        return ",".join(parts) + f"[{label}]"

    bed_labels, plain_labels = [], []
    for i, seg in enumerate(spec.segments):
        if seg.kind == "video" and seg.keep_audio and seg.has_audio:
            args += dec + ["-vn", "-ss", f"{seg.trim_start:.3f}", "-t", f"{seg.duration + 0.5:.3f}", "-i", str(seg.path)]
            fade_in = spec.segments[i - 1].transition if i > 0 else 0.05
            fade_out = seg.transition if i < len(spec.segments) - 1 else 0.3
            filters.append(
                _audio_chain(f"{idx}:a", seg.duration, spec.sfx_gain_db + seg.audio_gain_db,
                             starts[i], max(fade_in, 0.03), max(fade_out, 0.03), f"sfx{i}")
            )
            bed_labels.append(f"sfx{i}")
            idx += 1

    for k, track in enumerate(spec.tracks):
        window = []
        if track.trim_start > 0:
            window += ["-ss", f"{track.trim_start:.3f}"]
        if track.duration:
            window += ["-t", f"{track.duration + 0.1:.3f}"]
        args += dec + window + ["-i", str(track.path)]
        label = f"trk{k}"
        filters.append(_audio_chain(f"{idx}:a", track.duration, track.gain_db, track.start, track.fade_in,
                                    track.fade_out if track.duration else 0.0, label))
        (bed_labels if track.duck else plain_labels).append(label)
        idx += 1

    narration_label = None
    if spec.narration:
        args += dec + ["-i", str(spec.narration.path)]
        filters.append(_audio_chain(f"{idx}:a", None, spec.narration.gain_db, spec.narration.start, 0.0, 0.0, "narr"))
        narration_label = "narr"
        idx += 1

    mix_inputs: list[str] = []
    if bed_labels:
        if len(bed_labels) > 1:
            filters.append("".join(f"[{l}]" for l in bed_labels) + f"amix=inputs={len(bed_labels)}:normalize=0[bed]")
        else:
            filters.append(f"[{bed_labels[0]}]anull[bed]")
        if narration_label and spec.duck:
            filters.append("[narr]asplit=2[narr_main][narr_sc]")
            filters.append("[bed][narr_sc]sidechaincompress=threshold=0.02:ratio=8:attack=15:release=350[bedd]")
            mix_inputs += ["bedd", "narr_main"]
        else:
            mix_inputs.append("bed")
            if narration_label:
                mix_inputs.append("narr")
    elif narration_label:
        mix_inputs.append("narr")
    mix_inputs += plain_labels

    if mix_inputs:
        joined = "".join(f"[{l}]" for l in mix_inputs)
        mix = f"amix=inputs={len(mix_inputs)}:normalize=0," if len(mix_inputs) > 1 else "anull,"
        filters.append(
            f"{joined}{mix}atrim=0:{total:.3f},loudnorm=I={spec.loudness_lufs}:TP=-1.5:LRA=11,"
            f"aresample=48000,afade=t=out:st={max(total - 0.25, 0):.3f}:d=0.25[aout]"
        )
    else:
        filters.append(f"anullsrc=r=48000:cl=stereo,atrim=0:{total:.3f}[aout]")

    args += [
        "-filter_complex_threads", str(spec.threads),
        "-filter_complex", ";".join(filters),
        "-map", "[vout]", "-map", "[aout]",
        "-c:v", "libx264", "-preset", spec.preset, "-crf", str(spec.crf), "-pix_fmt", "yuv420p", "-r", str(fps),
        "-threads", str(spec.threads), "-x264-params", "rc-lookahead=20",
        "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
        "-movflags", "+faststart", "-t", f"{total:.3f}", str(out_path),
    ]
    return args, total


def render(spec: RenderSpec, out_path: Path, timeout: int = 600) -> float:
    args, total = build_command(spec, out_path)
    media_ops.run(args, timeout=timeout)
    return total


def srt_timestamp(seconds: float) -> str:
    ms = int(round(max(seconds, 0) * 1000))
    h, rem = divmod(ms, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def to_srt(items: list[tuple[str, float, float]]) -> str:
    blocks = [f"{i}\n{srt_timestamp(a)} --> {srt_timestamp(b)}\n{text}\n" for i, (text, a, b) in enumerate(items, start=1)]
    return "\n".join(blocks)


def split_sentences(script: str) -> list[str]:
    parts = re.split(r"(?<=[.!?])\s+", (script or "").strip())
    return [p.strip() for p in parts if p.strip()]


def caption_chunks(script: str, max_chars: int = 42) -> list[str]:
    """Sentences, with long ones split at commas into readable chunks (about one caption line each)."""
    chunks: list[str] = []
    for sentence in split_sentences(script):
        if len(sentence) <= max_chars:
            chunks.append(sentence)
            continue
        current = ""
        for part in (p.strip() for p in re.split(r"(?<=,)\s+", sentence) if p.strip()):
            if current and len(current) + 1 + len(part) > max_chars:
                chunks.append(current)
                current = part
            else:
                current = f"{current} {part}".strip()
        if current:
            chunks.append(current)
    return chunks


def _distribute(chunks: list[str], segments: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """Spread chunks over speaking time in proportion to their length, snapping boundaries to nearby pauses."""
    weights = [max(len(c), 1) for c in chunks]
    speech = sum(b - a for a, b in segments) or 1.0

    def at(fraction: float) -> float:
        remaining = fraction * speech
        for a, b in segments:
            if remaining <= (b - a) + 1e-9:
                return a + remaining
            remaining -= b - a
        return segments[-1][1]

    cumulative, acc = [0.0], 0
    for wgt in weights:
        acc += wgt
        cumulative.append(acc / sum(weights))
    times = [at(x) for x in cumulative]
    gaps = [(segments[k][1], segments[k + 1][0]) for k in range(len(segments) - 1)]
    used: set[int] = set()
    starts, ends = [times[0]], []
    for t in times[1:-1]:
        candidates = [(min(abs(t - g0), abs(t - g1)), k) for k, (g0, g1) in enumerate(gaps) if k not in used]
        distance, k = min(candidates, default=(None, None))
        if distance is not None and distance <= 0.35 and gaps[k][0] > starts[-1]:
            used.add(k)
            ends.append(gaps[k][0])
            starts.append(gaps[k][1])
        else:
            ends.append(t)
            starts.append(t)
    ends.append(times[-1])
    return list(zip(starts, ends))


def caption_items(
    script: str,
    segments: list[tuple[float, float]],
    offset: float,
    total: float,
    max_chars: int = 42,
    linger: float = 0.15,
    gap: float = 0.04,
) -> list[tuple[str, float, float]]:
    """Caption timing from narration speech segments: exact when chunk and segment counts match, otherwise
    length-proportional over speaking time with boundaries snapped to pauses. Captions never overlap."""
    chunks = caption_chunks(script, max_chars)
    if not chunks:
        return []
    segments = [s for s in segments if s[1] > s[0]] or [(0.0, max(total - offset, 0.5))]
    spans = list(segments) if len(segments) == len(chunks) else _distribute(chunks, segments)
    items = []
    for i, (text, (a, b)) in enumerate(zip(chunks, spans)):
        start = offset + a
        end = offset + b + linger
        if i + 1 < len(spans):
            end = min(end, offset + spans[i + 1][0] - gap)
        end = min(end, total)
        if end > start:
            items.append((text, round(start, 3), round(end, 3)))
    return items
